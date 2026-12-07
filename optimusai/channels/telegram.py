"""Canal Telegram (Bot API, long polling) — sans dépendance supplémentaire."""
from __future__ import annotations

import asyncio
from typing import Any

import httpx

from ..bus import MessageBus
from ..types import OutboundMessage
from .base import BaseChannel

LIMIT = 4000  # la limite Telegram est 4096 caractères


def split_text(text: str, limit: int = LIMIT) -> list[str]:
    chunks: list[str] = []
    while len(text) > limit:
        cut = text.rfind("\n", 0, limit)
        cut = cut if cut > limit // 2 else limit
        chunks.append(text[:cut])
        text = text[cut:].lstrip("\n")
    if text:
        chunks.append(text)
    return chunks or [""]


class TelegramChannel(BaseChannel):
    name = "telegram"

    def __init__(self, config: dict[str, Any], bus: MessageBus):
        super().__init__(config, bus)
        token = config.get("token", "")
        self.api = f"{config.get('api_base', 'https://api.telegram.org')}/bot{token}"
        self._token = token
        self._client: httpx.AsyncClient | None = None
        self._running = False

    def is_allowed(self, sender_id: str) -> bool:
        # allow_from accepte des identifiants numériques ou des @pseudos
        allow = {str(a).lstrip("@").lower() for a in self.config.get("allow_from", [])}
        return "*" in allow or str(sender_id).lstrip("@").lower() in allow

    async def start(self) -> None:
        if not self._token:
            raise RuntimeError("channels.telegram.token manquant (ou variable TELEGRAM_BOT_TOKEN).")
        if not self.config.get("allow_from"):
            self.log.warning("allow_from est vide : personne ne pourra parler au bot. "
                             "Ajoutez votre identifiant Telegram numérique ou votre @pseudo.")
        self._running = True
        self._client = httpx.AsyncClient(timeout=httpx.Timeout(65, connect=15))
        offset = 0
        while self._running:
            try:
                r = await self._client.get(f"{self.api}/getUpdates", params={
                    "timeout": 50, "offset": offset, "allowed_updates": '["message"]'})
                r.raise_for_status()
                for upd in r.json().get("result", []):
                    offset = upd["update_id"] + 1
                    await self._on_update(upd)
            except asyncio.CancelledError:
                raise
            except httpx.HTTPStatusError as e:
                if e.response.status_code in (401, 404):
                    raise RuntimeError("jeton Telegram invalide") from e
                await asyncio.sleep(3)
            except Exception as e:
                self.log.warning("polling Telegram : %s", e)
                await asyncio.sleep(3)

    async def _on_update(self, upd: dict[str, Any]) -> None:
        m = upd.get("message") or {}
        text = (m.get("text") or "").strip()
        if not text:
            return
        user = m.get("from", {})
        sender = str(user.get("id", ""))
        ids = {sender, str(user.get("username", ""))}
        allowed = any(self.is_allowed(i) for i in ids if i)
        if not allowed:
            self.log.warning("message refusé de %s (@%s)", sender, user.get("username"))
            return
        await self.handle_message(sender, str(m["chat"]["id"]), text, {"interactive": True})

    async def send(self, msg: OutboundMessage) -> None:
        assert self._client is not None
        for part in split_text(msg.content):
            r = await self._client.post(f"{self.api}/sendMessage", json={"chat_id": msg.chat_id, "text": part})
            r.raise_for_status()

    async def stop(self) -> None:
        self._running = False
        if self._client:
            await self._client.aclose()
