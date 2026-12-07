from __future__ import annotations

import asyncio

import pytest

from optimusai.agent import AgentLoop
from optimusai.bus import MessageBus
from optimusai.providers.anthropic import to_anthropic_messages
from optimusai.session import Session
from optimusai.types import InboundMessage, LLMResponse

from conftest import FakeProvider, call


def make(config, script):
    bus = MessageBus()
    prov = FakeProvider(script)
    return AgentLoop(config, bus, prov), bus, prov


async def test_simple_reply(config):
    loop, _, prov = make(config, [LLMResponse(content="Bonjour !")])
    assert await loop.process_direct("salut") == "Bonjour !"
    assert prov.calls[0][0]["role"] == "system" and "EspritCode Agent" in prov.calls[0][0]["content"]


async def test_tool_call_writes_file_and_history_persists(config):
    loop, _, prov = make(config, [call("write_file", path="a/b.txt", content="hello"),
                                  LLMResponse(content="Fichier créé.")])
    assert await loop.process_direct("crée un fichier") == "Fichier créé."
    assert (config.workspace / "a" / "b.txt").read_text() == "hello"
    # le résultat d'outil est renvoyé au modèle au 2e appel
    assert any(m["role"] == "tool" and "Fichier écrit" in m["content"] for m in prov.calls[1])
    # l'historique est sauvegardé et rechargé
    prov.script = [LLMResponse(content="ok")]
    await loop.process_direct("et ensuite ?")
    assert sum(1 for m in prov.calls[-1] if m["role"] == "user") == 2


async def test_workspace_restriction(config):
    loop, _, prov = make(config, [call("read_file", path="/etc/passwd"), LLMResponse(content="x")])
    await loop.process_direct("lis")
    tool_msg = next(m for m in prov.calls[1] if m["role"] == "tool")
    assert tool_msg["content"].startswith("Refusé")


async def test_env_file_never_read(config):
    (config.workspace).mkdir(parents=True, exist_ok=True)
    (config.workspace / ".env").write_text("SECRET=1")
    loop, _, prov = make(config, [call("read_file", path=".env"), LLMResponse(content="x")])
    await loop.process_direct("lis")
    tool_msg = next(m for m in prov.calls[1] if m["role"] == "tool")
    assert "SECRET" not in tool_msg["content"] and tool_msg["content"].startswith("Refusé")


async def test_exec_refused_when_not_interactive(config):
    loop, _, prov = make(config, [call("exec", command="echo hi"), LLMResponse(content="x")])
    await loop.process_direct("lance")
    tool_msg = next(m for m in prov.calls[1] if m["role"] == "tool")
    assert "Refusé" in tool_msg["content"]


async def test_exec_runs_in_auto_mode_and_hides_secrets(config, monkeypatch):
    config.tools["approval"] = "auto"
    monkeypatch.setenv("FAKE_API_KEY", "topsecret")
    loop, _, prov = make(config, [call("exec", command="echo ok-$FAKE_API_KEY"), LLMResponse(content="x")])
    await loop.process_direct("lance")
    out = next(m for m in prov.calls[1] if m["role"] == "tool")["content"]
    assert "ok-" in out and "topsecret" not in out


async def test_dangerous_command_asks_even_in_yolo(config):
    config.tools["approval"] = "yolo"
    loop, _, prov = make(config, [call("exec", command="rm -rf /"), LLMResponse(content="x")])
    await loop.process_direct("lance")  # non interactif -> refusé
    out = next(m for m in prov.calls[1] if m["role"] == "tool")["content"]
    assert "Refusé" in out


async def test_approval_flow_through_bus(config):
    loop, bus, prov = make(config, [call("exec", command="echo approved"), LLMResponse(content="terminé")])
    runner = asyncio.create_task(loop.run())
    await bus.publish_inbound(InboundMessage("test", "u", "chat1", "lance echo"))
    req = await asyncio.wait_for(bus.consume_outbound(), 5)
    while req.kind != "approval":
        req = await asyncio.wait_for(bus.consume_outbound(), 5)
    assert "echo approved" in req.content
    await bus.publish_inbound(InboundMessage("test", "u", "chat1", "oui"))
    final = await asyncio.wait_for(bus.consume_outbound(), 5)
    while final.kind != "final":
        final = await asyncio.wait_for(bus.consume_outbound(), 5)
    assert final.content == "terminé"
    assert any("approved" in m.get("content", "") for m in prov.calls[1] if m["role"] == "tool")
    await loop.stop()
    runner.cancel()


async def test_approval_denied(config):
    loop, bus, prov = make(config, [call("exec", command="echo no"), LLMResponse(content="ok")])
    runner = asyncio.create_task(loop.run())
    await bus.publish_inbound(InboundMessage("test", "u", "c", "go"))
    while (await asyncio.wait_for(bus.consume_outbound(), 5)).kind != "approval":
        pass
    await bus.publish_inbound(InboundMessage("test", "u", "c", "non"))
    while (await asyncio.wait_for(bus.consume_outbound(), 5)).kind != "final":
        pass
    assert any("Refusé par l'utilisateur" in m.get("content", "") for m in prov.calls[1] if m["role"] == "tool")
    await loop.stop()
    runner.cancel()


async def test_provider_error_not_saved_in_history(config):
    loop, _, prov = make(config, [LLMResponse(content="HTTP 500", finish_reason="error")])
    out = await loop.process_direct("salut")
    assert "HTTP 500" in out
    assert loop.sessions.get("sdk:direct").messages == []


async def test_max_iterations(config):
    config.agent["max_iterations"] = 3
    loop, _, _ = make(config, [call("list_dir", path=".") for _ in range(10)])
    out = await loop.process_direct("boucle")
    assert "limite" in out


async def test_commands(config):
    loop, bus, _ = make(config, [LLMResponse(content="x")])
    runner = asyncio.create_task(loop.run())
    await bus.publish_inbound(InboundMessage("t", "u", "c", "/help"))
    out = await asyncio.wait_for(bus.consume_outbound(), 5)
    assert "/new" in out.content
    await loop.stop()
    runner.cancel()


async def test_plan_tool_and_skills(config):
    loop, bus, prov = make(config, [call("update_plan", plan="[x] a\n[~] b\n[ ] c"),
                                    call("use_skill", name="spec-kit"), LLMResponse(content="ok")])
    await loop.process_direct("planifie")
    prog = await asyncio.wait_for(bus.consume_outbound(), 1)
    assert prog.kind == "progress" and "1/3" in prog.content
    assert any("constitution" in m.get("content", "") for m in prov.calls[2] if m["role"] == "tool")


async def test_subagent(config):
    from optimusai.agent.loop import AgentLoop  # noqa: F401
    loop, bus, prov = make(config, [call("spawn", task="cherche", label="rech"),
                                    LLMResponse(content="lancé"),          # tour principal
                                    LLMResponse(content="résultat sous-agent")])
    await loop.process_direct("délègue")
    msg = await asyncio.wait_for(bus.consume_inbound(), 5)
    assert msg.sender_id == "subagent" and "résultat sous-agent" in msg.content


def test_history_drops_orphan_tool_messages():
    s = Session("k")
    s.add({"role": "tool", "tool_call_id": "x", "content": "orphan"},
          {"role": "user", "content": "q"},
          {"role": "assistant", "content": None, "tool_calls": [
              {"id": "1", "type": "function", "function": {"name": "n", "arguments": "{}"}}]},
          {"role": "user", "content": "q2"})
    h = s.history()
    assert [m["role"] for m in h] == ["user", "user"]  # appel sans résultat écarté


def test_anthropic_conversion_roundtrip():
    msgs = [{"role": "system", "content": "sys"}, {"role": "user", "content": "hi"},
            {"role": "assistant", "content": "ok", "tool_calls": [
                {"id": "t1", "type": "function", "function": {"name": "f", "arguments": '{"a": 1}'}}]},
            {"role": "tool", "tool_call_id": "t1", "content": "res"}]
    system, out = to_anthropic_messages(msgs)
    assert system == "sys"
    assert out[1]["content"][1] == {"type": "tool_use", "id": "t1", "name": "f", "input": {"a": 1}}
    assert out[2]["content"][0]["type"] == "tool_result"


async def test_compaction(config):
    config.agent["history_messages"] = 4
    loop, _, prov = make(config, [LLMResponse(content=f"r{i}") for i in range(12)] + [LLMResponse(content="RÉSUMÉ")])
    for i in range(5):
        await loop.process_direct(f"m{i}")
    s = loop.sessions.get("sdk:direct")
    assert len(s.messages) <= 8 and s.summary
