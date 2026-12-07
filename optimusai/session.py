"""Sessions : historique de conversation persistant (JSONL, un fichier par session)."""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


def safe_key(key: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", key)[:120]


@dataclass
class Session:
    key: str
    messages: list[dict[str, Any]] = field(default_factory=list)
    summary: str = ""          # résumé des messages plus anciens (compaction)
    meta: dict[str, Any] = field(default_factory=dict)
    created: float = field(default_factory=time.time)

    def add(self, *msgs: dict[str, Any]) -> None:
        self.messages.extend(msgs)

    def history(self, max_messages: int = 60) -> list[dict[str, Any]]:
        """Derniers messages, alignés sur un message utilisateur et sans paire d'outil orpheline."""
        msgs = self.messages[-max_messages:] if max_messages else list(self.messages)
        for i, m in enumerate(msgs):  # commencer sur un tour utilisateur
            if m["role"] == "user":
                msgs = msgs[i:]
                break
        else:
            return []
        return _drop_orphans(msgs)

    def clear(self) -> None:
        self.messages.clear()
        self.summary = ""


def _drop_orphans(msgs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Retire les résultats d'outils sans appel correspondant et les appels sans résultat."""
    declared: set[str] = set()
    answered = {m.get("tool_call_id") for m in msgs if m["role"] == "tool"}
    out: list[dict[str, Any]] = []
    for m in msgs:
        if m["role"] == "assistant" and m.get("tool_calls"):
            if all(tc["id"] in answered for tc in m["tool_calls"]):
                declared.update(tc["id"] for tc in m["tool_calls"])
                out.append(m)
            continue  # appel incomplet : on l'écarte
        if m["role"] == "tool" and m.get("tool_call_id") not in declared:
            continue
        out.append(m)
    return out


class SessionManager:
    def __init__(self, workspace: Path):
        self.dir = workspace / "sessions"
        self.dir.mkdir(parents=True, exist_ok=True)
        self._cache: dict[str, Session] = {}

    def _path(self, key: str) -> Path:
        return self.dir / f"{safe_key(key)}.jsonl"

    def get(self, key: str) -> Session:
        if key in self._cache:
            return self._cache[key]
        s = Session(key=key)
        p = self._path(key)
        if p.is_file():
            for i, line in enumerate(p.read_text(encoding="utf-8").splitlines()):
                if not line.strip():
                    continue
                try:
                    obj = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if i == 0 and obj.get("_meta"):
                    s.summary = obj.get("summary", "")
                    s.meta = obj.get("meta", {})
                    s.created = obj.get("created", s.created)
                else:
                    s.messages.append(obj)
        self._cache[key] = s
        return s

    def save(self, s: Session) -> None:
        lines = [json.dumps({"_meta": True, "key": s.key, "summary": s.summary,
                             "meta": s.meta, "created": s.created}, ensure_ascii=False)]
        lines += [json.dumps(m, ensure_ascii=False) for m in s.messages]
        tmp = self._path(s.key).with_suffix(".tmp")
        tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
        tmp.replace(self._path(s.key))

    def list_keys(self) -> list[str]:
        keys = []
        for p in sorted(self.dir.glob("*.jsonl")):
            try:
                first = json.loads(p.read_text(encoding="utf-8").splitlines()[0])
                keys.append(first.get("key", p.stem))
            except Exception:
                keys.append(p.stem)
        return keys

    def delete(self, key: str) -> None:
        self._cache.pop(key, None)
        self._path(key).unlink(missing_ok=True)
