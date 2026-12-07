"""Canal API : HTTP compatible OpenAI (/v1/chat/completions), WebSocket (/ws) et WebUI (/)."""
from __future__ import annotations

import asyncio
import hmac
import json
import re
import time
import uuid
from pathlib import Path
from typing import Any

from aiohttp import WSMsgType, web

from ..bus import MessageBus
from ..types import OutboundMessage
from .base import BaseChannel

LOOPBACK = {"127.0.0.1", "localhost", "::1"}
WEBUI = Path(__file__).with_name("webui.html")
REQUEST_TIMEOUT = 900


class ApiChannel(BaseChannel):
    name = "api"

    def __init__(self, config: dict[str, Any], bus: MessageBus):
        config.setdefault("allow_from", ["*"])  # l'accès est contrôlé par le jeton, pas par l'identité
        super().__init__(config, bus)
        self.host = config.get("host", "127.0.0.1")
        self.port = int(config.get("port", 8765))
        self.token = config.get("token", "") or ""
        self._waiters: dict[str, asyncio.Queue[OutboundMessage]] = {}
        self._sockets: dict[str, web.WebSocketResponse] = {}
        self._runner: web.AppRunner | None = None
        self._stop = asyncio.Event()

    # --- sécurité ----------------------------------------------------------------
    def _authorized(self, request: web.Request) -> bool:
        if not self.token:
            return True
        supplied = request.headers.get("Authorization", "").removeprefix("Bearer ").strip() \
            or request.query.get("token", "")
        return hmac.compare_digest(supplied, self.token)

    # --- cycle de vie --------------------------------------------------------------
    def build_app(self) -> web.Application:
        app = web.Application(client_max_size=2 * 1024 * 1024)
        app.add_routes([
            web.get("/health", self.health),
            web.get("/", self.index),
            web.get("/ws", self.websocket),
            web.get("/v1/models", self.models),
            web.post("/v1/chat/completions", self.chat_completions),
        ])
        from . import webapi
        webapi.register(self, app)
        return app

    async def start(self) -> None:
        if self.host not in LOOPBACK and not self.token:
            raise RuntimeError(
                f"Refus de démarrer l'API sur {self.host} sans jeton : définissez OPTIMUSAI_API_TOKEN "
                "(channels.api.token) ou écoutez sur 127.0.0.1.")
        self._runner = web.AppRunner(self.build_app())
        await self._runner.setup()
        site = web.TCPSite(self._runner, self.host, self.port)
        await site.start()
        if self.port == 0:  # port éphémère (tests)
            self.port = site._server.sockets[0].getsockname()[1]  # type: ignore[union-attr]
        self.log.info("API sur http://%s:%s (WebUI : /, OpenAI : /v1, WebSocket : /ws)", self.host, self.port)
        await self._stop.wait()

    async def stop(self) -> None:
        self._stop.set()
        for ws in list(self._sockets.values()):
            await ws.close()
        if self._runner:
            await self._runner.cleanup()

    # --- routes ---------------------------------------------------------------------
    async def health(self, request: web.Request) -> web.Response:
        return web.json_response({"status": "ok"})

    async def index(self, request: web.Request) -> web.Response:
        if not self._authorized(request):
            return web.Response(status=401, text="Jeton requis : ouvrez /?token=VOTRE_JETON")
        return web.Response(text=WEBUI.read_text(encoding="utf-8"), content_type="text/html")

    async def models(self, request: web.Request) -> web.Response:
        if not self._authorized(request):
            return web.json_response({"error": "unauthorized"}, status=401)
        return web.json_response({"object": "list", "data": [{"id": "optimusai", "object": "model"}]})

    async def chat_completions(self, request: web.Request) -> web.StreamResponse:
        if not self._authorized(request):
            return web.json_response({"error": {"message": "unauthorized"}}, status=401)
        try:
            body = await request.json()
        except json.JSONDecodeError:
            return web.json_response({"error": {"message": "JSON invalide"}}, status=400)
        user_msgs = [m for m in body.get("messages", []) if m.get("role") == "user"]
        if not user_msgs:
            return web.json_response({"error": {"message": "aucun message utilisateur"}}, status=400)
        content = user_msgs[-1].get("content", "")
        if isinstance(content, list):  # format multipart OpenAI : on garde le texte
            content = "\n".join(p.get("text", "") for p in content if isinstance(p, dict))
        chat_id = request.headers.get("X-Session-Id") or str(body.get("user") or "default")
        rid = uuid.uuid4().hex
        q: asyncio.Queue[OutboundMessage] = asyncio.Queue()
        self._waiters[rid] = q
        stream = bool(body.get("stream"))
        cid, created = f"chatcmpl-{rid[:12]}", int(time.time())
        try:
            await self.handle_message("api", chat_id, content, {"request_id": rid, "interactive": False})
            resp: web.StreamResponse | None = None
            if stream:
                resp = web.StreamResponse(headers={"Content-Type": "text/event-stream", "Cache-Control": "no-cache"})
                await resp.prepare(request)
                await self._sse(resp, cid, created, {"role": "assistant"})
            deadline = time.monotonic() + REQUEST_TIMEOUT
            while True:
                try:
                    out = await asyncio.wait_for(q.get(), max(1.0, deadline - time.monotonic()))
                except asyncio.TimeoutError:
                    out = OutboundMessage("api", chat_id, "Délai dépassé.", "final")
                if out.kind in ("final", "notice"):
                    break
                if resp is not None:  # progress : garde la connexion vivante
                    await resp.write(b": progress\n\n")
            if resp is not None:
                await self._sse(resp, cid, created, {"content": out.content})
                await self._sse(resp, cid, created, {}, finish="stop")
                await resp.write(b"data: [DONE]\n\n")
                return resp
            return web.json_response({
                "id": cid, "object": "chat.completion", "created": created, "model": body.get("model", "optimusai"),
                "choices": [{"index": 0, "message": {"role": "assistant", "content": out.content},
                             "finish_reason": "stop"}]})
        finally:
            self._waiters.pop(rid, None)

    @staticmethod
    async def _sse(resp: web.StreamResponse, cid: str, created: int, delta: dict, finish: str | None = None) -> None:
        chunk = {"id": cid, "object": "chat.completion.chunk", "created": created, "model": "optimusai",
                 "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}
        await resp.write(f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n".encode())

    async def websocket(self, request: web.Request) -> web.StreamResponse:
        if not self._authorized(request):
            return web.Response(status=401, text="unauthorized")
        ws = web.WebSocketResponse(heartbeat=30)
        await ws.prepare(request)
        chat_id = request.query.get("chat_id") or uuid.uuid4().hex[:12]
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", chat_id):
            return web.Response(status=400, text="chat_id invalide")
        self._sockets[chat_id] = ws
        await ws.send_json({"type": "ready", "chat_id": chat_id})
        try:
            async for m in ws:
                if m.type != WSMsgType.TEXT:
                    continue
                try:
                    data = json.loads(m.data)
                except json.JSONDecodeError:
                    data = {"content": m.data}
                text = str(data.get("content", "")).strip()
                if text:
                    meta: dict[str, Any] = {"interactive": True}
                    if data.get("project"):
                        meta["project"] = str(data["project"])[:64]
                    await self.handle_message("webui", chat_id, text, meta, session_key=f"ws:{chat_id}")
        finally:
            if self._sockets.get(chat_id) is ws:
                del self._sockets[chat_id]
        return ws

    # --- sortie -----------------------------------------------------------------------
    async def send(self, msg: OutboundMessage) -> None:
        rid = msg.metadata.get("request_id")
        if rid and rid in self._waiters:
            await self._waiters[rid].put(msg)
            return
        ws = self._sockets.get(msg.chat_id)
        if ws is not None and not ws.closed:
            await ws.send_json({"type": msg.kind, "content": msg.content, "metadata": {
                k: v for k, v in msg.metadata.items() if k in ("approval_id", "plan", "dangerous", "kind", "progress")}})
