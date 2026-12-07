"""Base des outils, contexte d'exécution et registre."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # pragma: no cover
    from ...bus import MessageBus
    from ...config import Config
    from ..approvals import ApprovalManager

MAX_RESULT = 16000


@dataclass
class ToolContext:
    """Tout ce dont un outil a besoin, sans dépendre de la boucle d'agent."""

    workspace: Path
    config: "Config"
    bus: "MessageBus"
    approvals: "ApprovalManager"
    channel: str = "cli"
    chat_id: str = "direct"
    session_key: str = "direct"
    interactive: bool = True
    services: dict[str, Any] = field(default_factory=dict)  # cron, skills, spawn, session...

    @property
    def restrict(self) -> bool:
        if self.approvals.mode == "yolo":
            return False
        return bool(self.config.tools.get("restrict_to_workspace", True))

    def resolve_path(self, path: str) -> Path:
        """Chemin absolu ; refuse de sortir du workspace si restrict_to_workspace."""
        p = Path(path).expanduser()
        p = (self.workspace / p) if not p.is_absolute() else p
        p = p.resolve()
        if self.restrict:
            root = self.workspace.resolve()
            if p != root and root not in p.parents:
                raise PermissionError(f"Chemin hors du workspace ({root}) : {p}")
        return p


class Tool:
    name: str = ""
    description: str = ""
    parameters: dict[str, Any] = {"type": "object", "properties": {}, "required": []}
    read_only: bool = False  # utilisable par les sous-agents en lecture seule / mode plan

    async def run(self, ctx: ToolContext, **kwargs: Any) -> str:  # pragma: no cover
        raise NotImplementedError

    def definition(self) -> dict[str, Any]:
        return {"name": self.name, "description": self.description, "parameters": self.parameters}


def truncate(s: str, n: int = MAX_RESULT) -> str:
    return s if len(s) <= n else s[:n] + f"\n...[tronqué, {len(s) - n} caractères]"


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}

    def register(self, tool: Tool) -> None:
        self._tools[tool.name] = tool

    def unregister(self, name: str) -> None:
        self._tools.pop(name, None)

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)

    @property
    def names(self) -> list[str]:
        return list(self._tools)

    def definitions(self, only: set[str] | None = None) -> list[dict[str, Any]]:
        return [t.definition() for n, t in self._tools.items() if only is None or n in only]

    def subset(self, names: set[str]) -> "ToolRegistry":
        r = ToolRegistry()
        for n in names:
            if n in self._tools:
                r.register(self._tools[n])
        return r

    async def execute(self, ctx: ToolContext, name: str, args: dict[str, Any]) -> str:
        tool = self._tools.get(name)
        if tool is None:
            return f"Outil inconnu : {name}. Disponibles : {', '.join(self._tools)}"
        required = tool.parameters.get("required", [])
        missing = [k for k in required if k not in args]
        if missing:
            return f"Arguments invalides : paramètre(s) manquant(s) {', '.join(missing)}"
        try:
            return truncate(str(await tool.run(ctx, **args)))
        except PermissionError as e:
            return f"Refusé : {e}"
        except TypeError as e:
            return f"Arguments invalides : {e}"
        except Exception as e:  # l'erreur est renvoyée au modèle, elle ne doit pas arrêter l'agent
            return f"Erreur : {type(e).__name__}: {e}"
