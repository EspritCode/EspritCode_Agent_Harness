from __future__ import annotations

import asyncio
import json

import httpx
import pytest
from aiohttp import ClientSession

from optimusai.agent import AgentLoop
from optimusai.bus import MessageBus
from optimusai.channels import ChannelManager
from optimusai.channels.api import ApiChannel
from optimusai.channels.telegram import split_text
from optimusai.cron import CronService
from optimusai.types import LLMResponse

from conftest import FakeProvider, call


async def boot(config, script, token=""):
    config.channels["api"].update({"enabled": True, "token": token, "port": 0})
    bus = MessageBus()
    agent = AgentLoop(config, bus, FakeProvider(script))
    mgr = ChannelManager(config, bus)
    await mgr.start_all()
    atask = asyncio.create_task(agent.run())
    api = mgr.channels["api"]
    for _ in range(100):  # attendre que le serveur écoute
        if api.port:
            break
        await asyncio.sleep(0.02)
    return bus, agent, mgr, atask, f"http://127.0.0.1:{api.port}"


async def shutdown(agent, mgr, atask):
    await mgr.stop_all()
    await agent.stop()
    atask.cancel()


async def test_openai_compatible_endpoint(config):
    bus, agent, mgr, atask, url = await boot(config, [LLMResponse(content="salut humain")])
    async with httpx.AsyncClient() as c:
        r = await c.post(f"{url}/v1/chat/completions", json={"messages": [{"role": "user", "content": "hello"}]},
                         timeout=10)
    assert r.status_code == 200
    assert r.json()["choices"][0]["message"]["content"] == "salut humain"
    await shutdown(agent, mgr, atask)


async def test_streaming_endpoint(config):
    bus, agent, mgr, atask, url = await boot(config, [LLMResponse(content="flux")])
    async with httpx.AsyncClient() as c:
        r = await c.post(f"{url}/v1/chat/completions", timeout=10,
                         json={"stream": True, "messages": [{"role": "user", "content": "hello"}]})
    assert "flux" in r.text and r.text.strip().endswith("[DONE]")
    await shutdown(agent, mgr, atask)


async def test_token_required(config):
    bus, agent, mgr, atask, url = await boot(config, [LLMResponse(content="ok")], token="s3cret")
    async with httpx.AsyncClient() as c:
        body = {"messages": [{"role": "user", "content": "x"}]}
        assert (await c.post(f"{url}/v1/chat/completions", json=body)).status_code == 401
        ok = await c.post(f"{url}/v1/chat/completions", json=body, headers={"Authorization": "Bearer s3cret"})
        assert ok.status_code == 200
        assert (await c.get(f"{url}/health")).status_code == 200
    await shutdown(agent, mgr, atask)


async def test_refuses_public_bind_without_token(config):
    ch = ApiChannel({"host": "0.0.0.0", "port": 0, "token": ""}, MessageBus())
    with pytest.raises(RuntimeError, match="jeton"):
        await ch.start()


async def test_websocket_approval_roundtrip(config):
    bus, agent, mgr, atask, url = await boot(
        config, [call("exec", command="echo via-ws"), LLMResponse(content="fini")])
    async with ClientSession() as s, s.ws_connect(f"{url}/ws") as ws:
        assert (await ws.receive_json())["type"] == "ready"
        await ws.send_str(json.dumps({"content": "lance"}))
        while True:
            m = await asyncio.wait_for(ws.receive_json(), 5)
            if m["type"] == "approval":
                break
        assert "via-ws" in m["content"]
        await ws.send_str(json.dumps({"content": "oui"}))
        while True:
            m = await asyncio.wait_for(ws.receive_json(), 5)
            if m["type"] == "final":
                break
        assert m["content"] == "fini"
    await shutdown(agent, mgr, atask)


async def test_webui_served(config):
    bus, agent, mgr, atask, url = await boot(config, [])
    async with httpx.AsyncClient() as c:
        r = await c.get(url + "/")
    assert "EspritCode Agent" in r.text and "WebSocket" in r.text
    await shutdown(agent, mgr, atask)


def test_telegram_allowlist_and_split():
    from optimusai.channels.telegram import TelegramChannel
    ch = TelegramChannel({"token": "x", "allow_from": ["123", "@Alice"]}, MessageBus())
    assert ch.is_allowed("123") and ch.is_allowed("alice") and not ch.is_allowed("999")
    assert not TelegramChannel({"token": "x"}, MessageBus()).is_allowed("123")  # refus par défaut
    chunks = split_text("a" * 9000)
    assert len(chunks) == 3 and all(len(c) <= 4000 for c in chunks)


async def test_cron_fires_job(tmp_path):
    bus = MessageBus()
    svc = CronService(tmp_path, bus)
    job = svc.add("rappel", "api", "c1", every_seconds=10)
    svc.jobs[job["id"]]["next_run"] = 0
    assert await svc.fire_due() == 1
    msg = await bus.consume_inbound()
    assert "rappel" in msg.content and msg.interactive is False
    assert CronService(tmp_path, bus).list_jobs()  # persisté
    once = svc.add("une fois", "api", "c1", at="2000-01-01T00:00:00+00:00")
    await svc.fire_due()
    assert once["id"] not in svc.jobs


async def test_ssrf_guard():
    from optimusai.agent.tools.web import assert_public_url
    for bad in ("http://127.0.0.1/", "http://localhost:8080", "http://169.254.169.254/latest", "file:///etc/passwd"):
        with pytest.raises(PermissionError):
            await assert_public_url(bad)


# ---------------------------------------------------------------- API de la WebUI
async def boot_ui(config, script, token=""):
    bus, agent, mgr, atask, url = await boot(config, script, token)
    for ch in mgr.channels.values():
        ch.attach(agent)
    return bus, agent, mgr, atask, url


async def test_webui_state_and_settings(config):
    bus, agent, mgr, atask, url = await boot_ui(config, [])
    async with httpx.AsyncClient() as c:
        st = (await c.get(f"{url}/api/state")).json()
        assert st["approval"] == "ask" and "claude" in st["providers"] and "exec" in st["tools"]
        r = await c.post(f"{url}/api/settings", json={"approval": "yolo", "model": "autre-modele"})
        assert r.json()["approval"] == "yolo" and r.json()["model"] == "autre-modele"
        assert agent.approvals.mode == "yolo"
        assert (await c.post(f"{url}/api/settings", json={"approval": "nimporte"})).status_code == 400
        # provider sans clé : erreur claire, état inchangé
        bad = await c.post(f"{url}/api/settings", json={"provider": "openai"})
        assert bad.status_code == 400 and "OPENAI_API_KEY" in bad.json()["error"]
        assert agent.provider.name == "fake"
    await shutdown(agent, mgr, atask)


async def test_webui_sessions_and_projects(config):
    bus, agent, mgr, atask, url = await boot_ui(config, [LLMResponse(content="réponse")])
    async with ClientSession() as s, s.ws_connect(f"{url}/ws?chat_id=abc123") as ws:
        await ws.receive_json()
        await ws.send_str(json.dumps({"content": "bonjour agent", "project": "mon-api"}))
        while (await asyncio.wait_for(ws.receive_json(), 5))["type"] != "final":
            pass
    async with httpx.AsyncClient() as c:
        lst = (await c.get(f"{url}/api/sessions")).json()["sessions"]
        assert [x["id"] for x in lst] == ["abc123"] and lst[0]["title"] == "bonjour agent"  # préfixe projet masqué
        hist = (await c.get(f"{url}/api/sessions/abc123")).json()["messages"]
        assert [m["role"] for m in hist] == ["user", "assistant"] and hist[1]["content"] == "réponse"
        assert (await c.get(f"{url}/api/sessions/../etc")).status_code in (400, 404)
        assert (await c.delete(f"{url}/api/sessions/abc123")).json()["ok"]
        assert (await c.get(f"{url}/api/sessions")).json()["sessions"] == []
        # projets
        made = await c.post(f"{url}/api/projects", json={"name": "mon-api"})
        assert made.json()["projects"] == ["mon-api"] and (config.workspace / "mon-api").is_dir()
        assert (await c.post(f"{url}/api/projects", json={"name": "../evil"})).status_code == 400
        assert (await c.post(f"{url}/api/projects", json={"name": "sessions"})).status_code == 400
        assert [s["name"] for s in (await c.get(f"{url}/api/skills")).json()["skills"]] == ["repo-analysis", "spec-kit"]
    await shutdown(agent, mgr, atask)


async def test_webui_api_requires_token(config):
    bus, agent, mgr, atask, url = await boot_ui(config, [], token="tok")
    async with httpx.AsyncClient() as c:
        for path in ("/api/state", "/api/sessions", "/api/skills", "/api/cron"):
            assert (await c.get(url + path)).status_code == 401
        assert (await c.get(url + "/api/state", headers={"Authorization": "Bearer tok"})).status_code == 200
    await shutdown(agent, mgr, atask)


async def test_ws_rejects_bad_chat_id(config):
    bus, agent, mgr, atask, url = await boot_ui(config, [])
    async with httpx.AsyncClient() as c:
        assert (await c.get(f"{url}/ws?chat_id=../../x")).status_code == 400
    await shutdown(agent, mgr, atask)
