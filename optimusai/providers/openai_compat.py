"""Provider pour toute API compatible OpenAI /chat/completions
(OpenAI, Gemini, Mistral, Ollama, llama.cpp, DeepSeek, Groq, OpenRouter...)."""
from __future__ import annotations

import json
import uuid
from typing import Any

from ..types import LLMResponse, ToolCall
from .base import LLMProvider, ProviderError


def _parse_args(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if not raw:
        return {}
    try:
        val = json.loads(raw)
        return val if isinstance(val, dict) else {}
    except json.JSONDecodeError:
        return {}


class OpenAICompatProvider(LLMProvider):
    name = "openai"
    models_url: str | None = None  # certains services (OpenCode) listent leurs modèles hors de base_url

    def _headers(self) -> dict[str, str]:
        h = {"Content-Type": "application/json"}
        if self.api_key:
            h["Authorization"] = f"Bearer {self.api_key}"
        return h

    async def _request(self, messages, tools, model, temperature, max_tokens) -> LLMResponse:
        body: dict[str, Any] = {
            "model": model, "messages": messages,
            "temperature": temperature, "max_tokens": max_tokens,
        }
        if tools:
            body["tools"] = [{"type": "function", "function": t} for t in tools]
        r = await self.client.post(f"{self.base_url}/chat/completions", headers=self._headers(), json=body)
        r.raise_for_status()
        data = r.json()
        try:
            choice = data["choices"][0]
            msg = choice["message"]
        except (KeyError, IndexError):
            raise ProviderError(f"{self.name}: réponse inattendue: {str(data)[:300]}")
        calls = []
        for tc in msg.get("tool_calls") or []:
            fn = tc.get("function", {})
            calls.append(ToolCall(tc.get("id") or f"call_{uuid.uuid4().hex[:8]}",
                                  fn.get("name", ""), _parse_args(fn.get("arguments"))))
        u = data.get("usage") or {}
        return LLMResponse(
            content=msg.get("content") or "",
            tool_calls=calls,
            finish_reason=choice.get("finish_reason") or "stop",
            usage={"prompt": u.get("prompt_tokens") or 0, "completion": u.get("completion_tokens") or 0},
        )

    async def list_models(self) -> list[str]:
        r = await self.client.get(self.models_url or f"{self.base_url}/models", headers=self._headers())
        r.raise_for_status()
        data = r.json()
        items = (data.get("data") or data.get("models") or []) if isinstance(data, dict) else data
        ids = []
        for m in items:
            mid = (m.get("id") or m.get("name")) if isinstance(m, dict) else m
            if isinstance(mid, str):
                ids.append(mid.removeprefix("models/"))
        return sorted(ids)
