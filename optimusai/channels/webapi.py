"""API REST de la WebUI : état, réglages, sessions, projets, skills, tâches planifiées."""
from __future__ import annotations

import os
import re
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from aiohttp import web

from .. import __version__
from ..config import HOME
from ..providers import PROVIDERS, ProviderError, make_provider

if TYPE_CHECKING:  # pragma: no cover
    from .api import ApiChannel

APPROVAL_MODES = ("ask", "auto", "yolo")
RESERVED = {"sessions", "memory", "skills", "cron"}
ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
PROJECT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
PROJECT_PREFIX = re.compile(r"^\[Projet courant : .*?\]\n")


def _env_path() -> Path:
    candidates = (Path.cwd() / ".env", Path(__file__).resolve().parents[2] / ".env", HOME / ".env")
    for p in candidates:
        if p.is_file():
            return p
    return candidates[0]


def _set_env_key(key: str, value: str | None) -> Path:
    """Ajoute, remplace ou supprime une variable dans le .env actif."""
    path = _env_path()
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines() if path.is_file() else []
    out: list[str] = []
    done = False
    for line in lines:
        stripped = line.strip().lstrip("#").strip()
        if stripped.startswith(key + "=") or stripped.startswith(key + " ="):
            if value is not None and not done:
                out.append(f"{key}={value}")
                done = True
            continue
        out.append(line)
    if value is not None and not done:
        out.append(f"{key}={value}")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(out).rstrip() + "\n", encoding="utf-8")
    return path


def _err(msg: str, status: int = 400) -> web.Response:
    return web.json_response({"error": msg}, status=status)


def _projects(workspace: Path) -> list[str]:
    if not workspace.is_dir():
        return []
    return sorted(p.name for p in workspace.iterdir()
                  if p.is_dir() and p.name not in RESERVED and not p.name.startswith("."))


def _text(m: dict[str, Any]) -> str:
    c = m.get("content")
    return c if isinstance(c, str) else ""


def register(ch: "ApiChannel", app: web.Application) -> None:
    """Ajoute les routes /api/* ; chaque handler vérifie le jeton."""

    def guarded(handler):
        async def wrapper(request: web.Request) -> web.StreamResponse:
            if not ch._authorized(request):
                return _err("unauthorized", 401)
            if ch.agent is None:
                return _err("agent indisponible", 503)
            return await handler(request)
        return wrapper

    # --- état et réglages -------------------------------------------------------
    async def state(request: web.Request) -> web.Response:
        a = ch.agent
        return web.json_response({
            "version": __version__, "provider": a.provider.name,
            "model": a.runner.model or a.provider.model, "approval": a.approvals.mode,
            "key_env": PROVIDERS.get(a.provider.name, {}).get("key_env", ""),
            "has_key": bool(getattr(a.provider, "api_key", None)),
            "restrict": a.approvals.mode != "yolo" and bool(a.config.tools.get("restrict_to_workspace", True)),
            "approval_modes": list(APPROVAL_MODES), "workspace": str(a.workspace),
            "providers": [n for n, s in PROVIDERS.items()],
            "tools": a.tools.names, "channels": list(a.config.channels),
            "projects": _projects(a.workspace)})

    async def settings(request: web.Request) -> web.Response:
        try:
            body = await request.json()
        except Exception:
            return _err("JSON invalide")
        a = ch.agent
        if "approval" in body:
            if body["approval"] not in APPROVAL_MODES:
                return _err(f"approval doit �tre l'un de {APPROVAL_MODES}")
            a.approvals.mode = body["approval"]
            a.config.tools["approval"] = body["approval"]
            a.config.tools["restrict_to_workspace"] = body["approval"] != "yolo"
            try:
                a.config.save()
            except Exception:
                pass
        target = str(body.get("provider") or a.provider.name)
        if target not in PROVIDERS:
            return _err(f"provider inconnu : {target}")
        spec = PROVIDERS[target]
        key_env = spec["key_env"]
        action = None
        if body.get("api_key"):
            value = str(body["api_key"]).strip()
            if not value:
                return _err("clé API vide")
            try:
                _set_env_key(key_env, value)
            except Exception as e:
                return _err(f"écriture du .env impossible : {e}", 500)
            os.environ[key_env] = value
            over = a.config.providers.get(target)
            if over:
                over.pop("api_key", None)
            action = "set"
        elif body.get("delete_api_key"):
            try:
                _set_env_key(key_env, None)
                for alias in spec.get("key_env_aliases", []):
                    _set_env_key(alias, None)
            except Exception as e:
                return _err(f"écriture du .env impossible : {e}", 500)
            os.environ.pop(key_env, None)
            for alias in spec.get("key_env_aliases", []):
                os.environ.pop(alias, None)
            over = a.config.providers.get(target)
            if over:
                over.pop("api_key", None)
            action = "delete"
        if body.get("base_url"):
            over = a.config.providers.setdefault(target, {})
            over["base_url"] = str(body["base_url"]).strip()
        if action or body.get("base_url"):
            try:
                a.config.save()
            except Exception as e:  # disque en lecture seule, etc.
                return _err(f"enregistrement de la configuration impossible : {e}", 500)
        if action == "delete" and target == a.provider.name:
            fallback = next((n for n, s in PROVIDERS.items()
                             if s.get("key_required") is False and n != target), None)
            if fallback:
                target = fallback
        if target != a.provider.name or action == "set" or body.get("base_url"):
            try:
                new = make_provider(a.config, target, model=body.get("model"))
            except ProviderError as e:
                return _err(str(e))
            old, a.provider, a.runner.provider = a.provider, new, new
            a.runner.model = new.model
            a.config.agent["provider"] = target
            a.config.agent["model"] = new.model
            try:
                a.config.save()
            except Exception:
                pass
            await old.aclose()
        elif body.get("model"):
            a.runner.model = str(body["model"])
        return await state(request)

    async def models(request: web.Request) -> web.Response:
        try:
            ids = await ch.agent.provider.list_models()
        except Exception as e:  # serveur injoignable, clé invalide...
            return web.json_response({"models": [], "error": f"{type(e).__name__}: {e}"[:200]})
        return web.json_response({"models": ids})

    # --- sessions -------------------------------------------------------------------
    async def sessions(request: web.Request) -> web.Response:
        mgr, out = ch.agent.sessions, []
        for key in mgr.list_keys():
            if not key.startswith("ws:"):
                continue
            s = mgr.get(key)
            first = next((_text(m) for m in s.messages if m["role"] == "user"), "")
            title = PROJECT_PREFIX.sub("", first).strip().replace("\n", " ")[:60] or "Nouvelle conversation"
            p = mgr._path(key)
            out.append({"id": key[3:], "title": title,
                        "updated": p.stat().st_mtime if p.exists() else s.created})
        out.sort(key=lambda s: -s["updated"])
        return web.json_response({"sessions": out})

    async def session_get(request: web.Request) -> web.Response:
        sid = request.match_info["sid"]
        if not ID_RE.match(sid):
            return _err("identifiant invalide")
        s = ch.agent.sessions.get(f"ws:{sid}")
        msgs = [{"role": m["role"], "content": PROJECT_PREFIX.sub("", _text(m))}
                for m in s.messages if m["role"] in ("user", "assistant") and _text(m)]
        return web.json_response({"id": sid, "messages": msgs})

    async def session_delete(request: web.Request) -> web.Response:
        sid = request.match_info["sid"]
        if not ID_RE.match(sid):
            return _err("identifiant invalide")
        ch.agent.sessions.delete(f"ws:{sid}")
        return web.json_response({"ok": True})

    # --- projets ----------------------------------------------------------------------
    async def projects(request: web.Request) -> web.Response:
        return web.json_response({"projects": _projects(ch.agent.workspace)})

    async def project_create(request: web.Request) -> web.Response:
        try:
            name = str((await request.json()).get("name", "")).strip()
        except Exception:
            return _err("JSON invalide")
        if not PROJECT_RE.match(name) or name in RESERVED:
            return _err("nom invalide : lettres, chiffres, . _ - (64 max)")
        (ch.agent.workspace / name).mkdir(parents=True, exist_ok=True)
        return web.json_response({"projects": _projects(ch.agent.workspace), "created": name})

    # --- skills, outils, cron -------------------------------------------------------------
    async def skills(request: web.Request) -> web.Response:
        return web.json_response({"skills": [
            {"name": s["name"], "description": s["description"]} for s in ch.agent.skills.values()]})

    async def cron_list(request: web.Request) -> web.Response:
        svc = ch.agent.cron
        jobs = [{"id": j["id"], "message": j["message"], "schedule": j["schedule"],
                 "next_run": j["next_run_iso"]} for j in (svc.list_jobs() if svc else [])]
        return web.json_response({"jobs": jobs, "enabled": svc is not None})

    async def cron_delete(request: web.Request) -> web.Response:
        svc = ch.agent.cron
        ok = bool(svc and svc.remove(request.match_info["jid"]))
        return web.json_response({"ok": ok}, status=200 if ok else 404)

    app.add_routes([
        web.get("/api/state", guarded(state)),
        web.post("/api/settings", guarded(settings)),
        web.get("/api/models", guarded(models)),
        web.get("/api/sessions", guarded(sessions)),
        web.get("/api/sessions/{sid}", guarded(session_get)),
        web.delete("/api/sessions/{sid}", guarded(session_delete)),
        web.get("/api/projects", guarded(projects)),
        web.post("/api/projects", guarded(project_create)),
        web.get("/api/skills", guarded(skills)),
        web.get("/api/cron", guarded(cron_list)),
        web.delete("/api/cron/{jid}", guarded(cron_delete)),
    ])
