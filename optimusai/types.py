"""Types partagés : messages du bus, appels d'outils, réponses LLM."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any


@dataclass
class InboundMessage:
    """Message reçu d'un canal (Telegram, API, WebSocket, cron...)."""

    channel: str
    sender_id: str
    chat_id: str
    content: str
    timestamp: datetime = field(default_factory=datetime.now)
    metadata: dict[str, Any] = field(default_factory=dict)
    session_key_override: str | None = None

    @property
    def session_key(self) -> str:
        return self.session_key_override or f"{self.channel}:{self.chat_id}"

    @property
    def interactive(self) -> bool:
        """Un humain peut-il répondre à une demande d'approbation ?"""
        return bool(self.metadata.get("interactive", True))


@dataclass
class OutboundMessage:
    """Message à envoyer vers un canal.

    kind : "final" (réponse), "progress" (activité d'outil), "approval" (demande
    de confirmation), "notice" (information système).
    """

    channel: str
    chat_id: str
    content: str
    kind: str = "final"
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass
class LLMResponse:
    content: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    finish_reason: str = "stop"
    usage: dict[str, int] = field(default_factory=dict)

    @property
    def has_tool_calls(self) -> bool:
        return bool(self.tool_calls)
