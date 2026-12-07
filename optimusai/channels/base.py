"""Interface d'un canal de discussion."""
from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from typing import Any

from ..bus import MessageBus
from ..types import InboundMessage, OutboundMessage


class BaseChannel(ABC):
    """Un canal relie une plateforme (Telegram, WebSocket...) au bus de messages.

    Pour créer un canal : sous-classer, définir `name`, implémenter start/stop/send, puis l'exposer
    via l'entry point `optimusai.channels` (voir docs/channels.md).
    """

    name: str = "base"
    send_progress: bool = False  # relayer l'activité des outils (▸ Lecture ...)

    def __init__(self, config: dict[str, Any], bus: MessageBus):
        self.config = config
        self.bus = bus
        self.log = logging.getLogger(f"optimusai.channel.{self.name}")
        self.send_progress = bool(config.get("send_progress", self.send_progress))
        self.agent: Any = None  # AgentLoop, renseigné par la passerelle (attach)

    def attach(self, agent: Any) -> None:
        """Donne au canal un accès à l'agent (réglages, sessions) — utile aux interfaces riches comme la WebUI."""
        self.agent = agent

    def is_allowed(self, sender_id: str) -> bool:
        """allow_from : ["*"] = tout le monde ; liste vide = personne (refus par défaut)."""
        allow = [str(a) for a in self.config.get("allow_from", [])]
        return "*" in allow or str(sender_id) in allow

    async def handle_message(self, sender_id: str, chat_id: str, content: str,
                             metadata: dict[str, Any] | None = None, session_key: str | None = None) -> bool:
        if not self.is_allowed(sender_id):
            self.log.warning("message refusé : expéditeur %s absent de allow_from", sender_id)
            return False
        await self.bus.publish_inbound(InboundMessage(
            channel=self.name, sender_id=str(sender_id), chat_id=str(chat_id), content=content,
            metadata=metadata or {}, session_key_override=session_key))
        return True

    @abstractmethod
    async def start(self) -> None:
        """Tâche de longue durée : se connecte et écoute. Doit retourner à l'arrêt."""

    @abstractmethod
    async def stop(self) -> None: ...

    @abstractmethod
    async def send(self, msg: OutboundMessage) -> None:
        """Envoie un message ; lever une exception en cas d'échec (le manager réessaie)."""
