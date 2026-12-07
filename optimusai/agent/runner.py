"""Exécuteur : la boucle LLM ↔ outils, indépendante des canaux."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from ..providers.base import LLMProvider
from .tools.base import ToolContext, ToolRegistry

Progress = Callable[[str], Awaitable[None]]

TOOL_LABELS = {"exec": "Commande", "read_file": "Lecture", "list_dir": "Dossier", "write_file": "Écriture",
               "edit_file": "Édition", "delete_path": "Suppression", "web_fetch": "Web", "web_search": "Recherche",
               "analyze_repo": "Analyse", "spawn": "Sous-agent", "cron": "Planification"}


def describe_call(name: str, args: dict[str, Any]) -> str:
    key = next((k for k in ("command", "path", "url", "query", "target", "task", "name") if k in args), None)
    label = TOOL_LABELS.get(name, name)
    return f"▸ {label}" + (f"  {str(args[key])[:100]}" if key else "")


@dataclass
class RunResult:
    content: str
    new_messages: list[dict[str, Any]] = field(default_factory=list)  # à persister dans la session
    tools_used: list[str] = field(default_factory=list)
    usage: dict[str, int] = field(default_factory=lambda: {"prompt": 0, "completion": 0})
    error: bool = False
    hit_limit: bool = False


class AgentRunner:
    def __init__(self, provider: LLMProvider, *, model: str | None = None, temperature: float = 0.2,
                 max_tokens: int = 4096):
        self.provider = provider
        self.model = model
        self.temperature = temperature
        self.max_tokens = max_tokens

    async def run(self, messages: list[dict[str, Any]], tools: ToolRegistry, ctx: ToolContext, *,
                  max_iterations: int = 25, on_progress: Progress | None = None) -> RunResult:
        """`messages` = système + historique + message utilisateur. N'est pas modifié."""
        work = list(messages)
        start = len(work)
        result = RunResult(content="")
        defs = tools.definitions()
        step = 0
        for _ in range(max_iterations):
            step += 1
            if on_progress:
                await on_progress(f"▸ Étape {step} — réflexion en cours…")
            resp = await self.provider.chat(work, defs or None, model=self.model,
                                            temperature=self.temperature, max_tokens=self.max_tokens)
            for k in ("prompt", "completion"):
                result.usage[k] += resp.usage.get(k, 0)
            if resp.finish_reason == "error":
                result.content, result.error = resp.content, True
                return result
            if not resp.has_tool_calls:
                work.append({"role": "assistant", "content": resp.content})
                result.content = resp.content
                result.new_messages = work[start:]
                return result
            if resp.content:
                if on_progress:
                    await on_progress(resp.content[:200])
            work.append({
                "role": "assistant", "content": resp.content or None,
                "tool_calls": [{"id": c.id, "type": "function",
                                "function": {"name": c.name, "arguments": json.dumps(c.arguments, ensure_ascii=False)}}
                               for c in resp.tool_calls]})
            for c in resp.tool_calls:
                if on_progress:
                    await on_progress(describe_call(c.name, c.arguments))
                out = await tools.execute(ctx, c.name, c.arguments)
                result.tools_used.append(c.name)
                work.append({"role": "tool", "tool_call_id": c.id, "name": c.name, "content": out})
        result.hit_limit = True
        result.content = (f"J'ai atteint la limite de {max_iterations} étapes sans terminer. "
                          "Dites « continue » pour poursuivre.")
        work.append({"role": "assistant", "content": result.content})
        result.new_messages = work[start:]
        return result
