"""Passerelle : assemble bus + provider + agent + canaux + cron et tourne en continu."""
from __future__ import annotations

import asyncio
import logging
import signal

from .agent import AgentLoop
from .bus import MessageBus
from .channels import ChannelManager
from .channels.base import BaseChannel
from .config import Config
from .providers import make_provider

log = logging.getLogger("optimusai.gateway")


class Gateway:
    def __init__(self, config: Config, *, extra_channels: dict[str, BaseChannel] | None = None):
        self.config = config
        self.bus = MessageBus()
        self.provider = make_provider(config)
        self.agent = AgentLoop(config, self.bus, self.provider)
        self.channels = ChannelManager(config, self.bus, extra_channels)
        for ch in self.channels.channels.values():
            ch.attach(self.agent)
        self._agent_task: asyncio.Task | None = None

    async def start(self) -> None:
        await self.channels.start_all()
        self._agent_task = asyncio.create_task(self.agent.run(), name="agent")

    async def stop(self) -> None:
        await self.channels.stop_all()
        await self.agent.stop()
        if self._agent_task:
            self._agent_task.cancel()
            await asyncio.gather(self._agent_task, return_exceptions=True)

    async def run_forever(self) -> None:
        await self.start()
        stop = asyncio.Event()
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, stop.set)
            except NotImplementedError:  # Windows
                signal.signal(sig, lambda *_: loop.call_soon_threadsafe(stop.set))
        log.info("EspritCode Agent prêt. Ctrl+C pour arrêter.")
        await stop.wait()
        log.info("arrêt en cours…")
        await self.stop()
