from __future__ import annotations

import pytest

from optimusai.config import Config
from optimusai.providers.base import LLMProvider
from optimusai.types import LLMResponse, ToolCall


class FakeProvider(LLMProvider):
    """Provider scripté : renvoie les réponses fournies, dans l'ordre."""

    name = "fake"

    def __init__(self, script):
        super().__init__(api_key=None, base_url="http://fake", model="fake-model")
        self.script = list(script)
        self.calls: list[list[dict]] = []

    async def _request(self, messages, tools, model, temperature, max_tokens):
        self.calls.append([dict(m) for m in messages])
        return self.script.pop(0) if self.script else LLMResponse(content="(fin du script)")

    async def list_models(self):
        return ["fake-model"]


def call(tool, /, **args):
    return LLMResponse(tool_calls=[ToolCall(f"c_{tool}", tool, args)], finish_reason="tool_calls")


@pytest.fixture
def config(tmp_path):
    cfg = Config()
    cfg.agent["workspace"] = str(tmp_path / "ws")
    cfg.agent["provider"] = "ollama"
    cfg.channels["api"].update({"port": 0})
    cfg.data["cron"]["enabled"] = False
    return cfg
