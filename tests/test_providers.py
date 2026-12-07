from __future__ import annotations

import httpx
import pytest

from optimusai.config import Config
from optimusai.providers import PROVIDERS, ProviderError, make_provider


def test_new_providers_registered():
    assert {"opencode", "freellmapi"} <= set(PROVIDERS)


def test_freellmapi_defaults(monkeypatch):
    monkeypatch.setenv("FREELLMAPI_API_KEY", "freellmapi-test")
    p = make_provider(Config(), "freellmapi")
    assert p.base_url == "http://localhost:3001/v1" and p.model == "auto" and p.api_key == "freellmapi-test"


def test_freellmapi_requires_key(monkeypatch):
    monkeypatch.delenv("FREELLMAPI_API_KEY", raising=False)
    with pytest.raises(ProviderError, match="FREELLMAPI_API_KEY"):
        make_provider(Config(), "freellmapi")


def test_freellmapi_custom_port(monkeypatch):
    monkeypatch.setenv("FREELLMAPI_API_KEY", "k")
    monkeypatch.setenv("FREELLMAPI_BASE_URL", "http://127.0.0.1:31415/v1")
    assert make_provider(Config(), "freellmapi").base_url == "http://127.0.0.1:31415/v1"


def test_opencode_urls_and_override(monkeypatch):
    monkeypatch.setenv("OPENCODE_API_KEY", "oc-key")
    p = make_provider(Config(), "opencode")
    assert p.base_url == "https://opencode.ai/inference/openai/v1"
    assert p.models_url == "https://opencode.ai/inference/v1/models"
    monkeypatch.setenv("OPENCODE_BASE_URL", "https://opencode.ai/zen/v1")
    assert make_provider(Config(), "opencode").base_url == "https://opencode.ai/zen/v1"


async def test_openai_compat_request_and_models_url(monkeypatch):
    monkeypatch.setenv("OPENCODE_API_KEY", "oc-key")
    seen = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append((req.method, str(req.url), req.headers.get("authorization")))
        if req.url.path.endswith("/chat/completions"):
            return httpx.Response(200, json={"choices": [{"message": {"content": "salut", "tool_calls": [
                {"id": "t1", "function": {"name": "exec", "arguments": "{\"command\": \"ls\"}"}}]},
                "finish_reason": "tool_calls"}], "usage": {"prompt_tokens": 3, "completion_tokens": 2}})
        return httpx.Response(200, json={"data": [{"id": "glm-5.3"}, {"id": "kimi-k3"}]})

    p = make_provider(Config(), "opencode")
    p._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    r = await p.chat([{"role": "user", "content": "x"}], [{"name": "exec", "description": "", "parameters": {}}])
    assert r.content == "salut" and r.tool_calls[0].arguments == {"command": "ls"}
    assert await p.list_models() == ["glm-5.3", "kimi-k3"]
    assert seen[0][1] == "https://opencode.ai/inference/openai/v1/chat/completions" and seen[0][2] == "Bearer oc-key"
    assert seen[1][1] == "https://opencode.ai/inference/v1/models"
