"""SDK Python : embarquer l'agent dans votre propre application.

    from optimusai import Optimus

    bot = Optimus.from_config()                 # ~/.optimusai/config.json + .env
    print(await bot.run("crée un serveur Flask dans ./demo", session="projet-a"))
"""
from __future__ import annotations

from pathlib import Path

from .agent import AgentLoop
from .bus import MessageBus
from .config import Config, load_config
from .providers import LLMProvider, make_provider


class Optimus:
    def __init__(self, config: Config, provider: LLMProvider | None = None):
        self.config = config
        self.bus = MessageBus()
        self.provider = provider or make_provider(config)
        self.agent = AgentLoop(config, self.bus, self.provider)

    @classmethod
    def from_config(cls, path: Path | str | None = None, **overrides: str) -> "Optimus":
        """overrides : provider=..., model=..., workspace=..., approval=..."""
        cfg = load_config(path)
        for key in ("provider", "model", "workspace"):
            if key in overrides:
                cfg.agent[key] = overrides[key]
        if "approval" in overrides:
            cfg.tools["approval"] = overrides["approval"]
        return cls(cfg)

    async def run(self, message: str, *, session: str = "default", interactive: bool = False) -> str:
        """Un tour d'agent. interactive=False : les actions nécessitant confirmation sont refusées
        (sauf tools.approval = "auto" / "yolo")."""
        return await self.agent.process_direct(message, session_key=f"sdk:{session}", interactive=interactive)

    async def aclose(self) -> None:
        await self.agent.stop()
