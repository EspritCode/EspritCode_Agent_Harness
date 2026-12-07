"""Registre d'outils par défaut + découverte de plugins (entry points `optimusai.tools`)."""
from __future__ import annotations

from importlib import metadata

from .agent_tools import AnalyzeRepo, CronTool, Remember, SendMessage, Spawn, UpdatePlan, UseSkill
from .base import Tool, ToolContext, ToolRegistry
from .filesystem import CreateDir, DeletePath, EditFile, ListDir, ReadFile, WriteFile
from .shell import Exec, InstallApp
from .web import WebFetch, WebSearch

__all__ = ["Tool", "ToolContext", "ToolRegistry", "default_registry"]


def default_registry(config) -> ToolRegistry:
    reg = ToolRegistry()
    tools: list[Tool] = [
        ReadFile(), ListDir(), WriteFile(), EditFile(), CreateDir(), DeletePath(),
        Exec(), InstallApp(), UseSkill(), UpdatePlan(), Remember(), SendMessage(),
        CronTool(), Spawn(), AnalyzeRepo(),
    ]
    if config.tools.get("web", True):
        tools += [WebFetch(), WebSearch()]
    for t in tools:
        reg.register(t)
    # Plugins tiers : pip install optimusai-monplugin -> entry point "optimusai.tools"
    try:
        for ep in metadata.entry_points(group="optimusai.tools"):
            obj = ep.load()
            reg.register(obj() if isinstance(obj, type) else obj)
    except Exception:  # un plugin cassé ne doit pas empêcher le démarrage
        pass
    for name in config.tools.get("disabled", []):
        reg.unregister(name)
    return reg
