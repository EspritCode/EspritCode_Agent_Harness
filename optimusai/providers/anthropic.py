"""Provider natif Anthropic (API Messages)."""
from __future__ import annotations

import json
from typing import Any

from ..types import LLMResponse, ToolCall
from .base import LLMProvider


def to_anthropic_messages(messages: list[dict[str, Any]]) -> tuple[str, list[dict[str, Any]]]:
    """Convertit l'historique interne (format OpenAI) vers le format Anthropic."""
    system_parts: list[str] = []
    out: list[dict[str, Any]] = []
    for m in messages:
        role = m["role"]
        if role == "system":
            system_parts.append(m["content"])
        elif role == "tool":
            block = {"type": "tool_result", "tool_use_id": m["tool_call_id"], "content": str(m["content"])}
            if out and out[-1]["role"] == "user" and isinstance(out[-1]["content"], list):
                out[-1]["content"].append(block)
            else:
                out.append({"role": "user", "content": [block]})
        elif role == "assistant" and m.get("tool_calls"):
            content: list[dict[str, Any]] = []
            if m.get("content"):
                content.append({"type": "text", "text": m["content"]})
            for tc in m["tool_calls"]:
                fn = tc["function"]
                args = fn["arguments"]
                if isinstance(args, str):
                    try:
                        args = json.loads(args or "{}")
                    except json.JSONDecodeError:
                        args = {}
                content.append({"type": "tool_use", "id": tc["id"], "name": fn["name"], "input": args})
            out.append({"role": "assistant", "content": content})
        else:
            text = m.get("content") or ""
            if out and out[-1]["role"] == role and isinstance(out[-1]["content"], str):
                out[-1]["content"] += "\n\n" + text  # Anthropic exige l'alternance des rôles
            else:
                out.append({"role": role, "content": text})
    return "\n\n".join(system_parts), out


class AnthropicProvider(LLMProvider):
    name = "claude"

    def _headers(self) -> dict[str, str]:
        return {"x-api-key": self.api_key or "", "anthropic-version": "2023-06-01",
                "content-type": "application/json"}

    async def _request(self, messages, tools, model, temperature, max_tokens) -> LLMResponse:
        system, amsgs = to_anthropic_messages(messages)
        body: dict[str, Any] = {"model": model, "max_tokens": max_tokens, "temperature": temperature,
                                "system": system, "messages": amsgs}
        if tools:
            body["tools"] = [{"name": t["name"], "description": t["description"],
                              "input_schema": t["parameters"]} for t in tools]
        r = await self.client.post(f"{self.base_url}/messages", headers=self._headers(), json=body)
        r.raise_for_status()
        data = r.json()
        text, calls = "", []
        for b in data.get("content", []):
            if b["type"] == "text":
                text += b["text"]
            elif b["type"] == "tool_use":
                calls.append(ToolCall(b["id"], b["name"], b.get("input") or {}))
        u = data.get("usage") or {}
        return LLMResponse(
            content=text, tool_calls=calls,
            finish_reason="tool_calls" if calls else (data.get("stop_reason") or "stop"),
            usage={"prompt": (u.get("input_tokens") or 0) + (u.get("cache_read_input_tokens") or 0),
                   "completion": u.get("output_tokens") or 0},
        )

    async def list_models(self) -> list[str]:
        r = await self.client.get(f"{self.base_url}/models", headers=self._headers(), params={"limit": 1000})
        r.raise_for_status()
        return sorted(m["id"] for m in r.json().get("data", []) if "id" in m)
