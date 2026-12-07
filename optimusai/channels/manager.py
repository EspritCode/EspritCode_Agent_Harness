"""Gestionnaire de canaux : démarrage, routage des messages sortants, nouvelle tentative."""
from __future__ import annotations

import asyncio
import logging
from importlib import metadata
from typing import Any

from ..bus import MessageBus
from ..config import Config
from ..types import OutboundMessage
from .base import BaseChannel

log = logging.getLogger("optimusai.channels")


def builtin_channels() -> dict[str, type[BaseChannel]]:
    from .api import ApiChannel
    from .telegram import TelegramChannel
    return {"api": ApiChannel, "telegram": TelegramChannel}


def discover_channels() -> dict[str, type[BaseChannel]]:
    found = builtin_channels()
    try:
        for ep in metadata.entry_points(group="optimusai.channels"):
            try:
                found[ep.name] = ep.load()
            except Exception:
                log.exception("plugin de canal %s illisible", ep.name)
    except Exception:  # pragma: no cover
        pass
    return found


class ChannelManager:
    def __init__(self, config: Config, bus: MessageBus, extra: dict[str, BaseChannel] | None = None):
        self.config, self.bus = config, bus
        self.channels: dict[str, BaseChannel] = dict(extra or {})
        self._tasks: list[asyncio.Task] = []
        classes = discover_channels()
        for name, cfg in config.channels.items():
            if name in self.channels or not isinstance(cfg, dict) or not cfg.get("enabled"):
                continue
            cls = classes.get(name)
            if cls is None:
                log.warning("canal inconnu : %s", name)
                continue
            self.channels[name] = cls(cfg, bus)

    async def start_all(self) -> None:
        for name, ch in self.channels.items():
            self._tasks.append(asyncio.create_task(self._supervise(name, ch), name=f"channel-{name}"))
        self._tasks.append(asyncio.create_task(self._dispatch(), name="outbound-dispatch"))
        log.info("canaux actifs : %s", ", ".join(self.channels) or "aucun")

    async def _supervise(self, name: str, ch: BaseChannel) -> None:
        """Relance un canal qui plante (backoff), sans jamais arrêter les autres."""
        delay = 2.0
        while True:
            try:
                await ch.start()
                return
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("canal %s en erreur ; nouvel essai dans %.0fs", name, delay)
                await asyncio.sleep(delay)
                delay = min(delay * 2, 60)

    async def _dispatch(self) -> None:
        while True:
            msg = await self.bus.consume_outbound()
            ch = self.channels.get(msg.channel)
            if ch is None:
                continue  # canal interne (sdk, cron...) : sans destinataire
            if msg.kind == "progress" and not (ch.send_progress or "plan" in msg.metadata):
                continue
            asyncio.create_task(self._send(ch, msg))

    async def _send(self, ch: BaseChannel, msg: OutboundMessage) -> None:
        for attempt in range(3):
            try:
                await ch.send(msg)
                return
            except asyncio.CancelledError:
                raise
            except Exception as e:
                log.warning("envoi %s échoué (essai %d/3) : %s", ch.name, attempt + 1, e)
                await asyncio.sleep(1.5 * (attempt + 1))

    async def stop_all(self) -> None:
        for ch in self.channels.values():
            try:
                await ch.stop()
            except Exception:
                log.exception("arrêt du canal %s", ch.name)
        for t in self._tasks:
            t.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks.clear()
