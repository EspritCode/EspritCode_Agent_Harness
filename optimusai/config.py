"""Configuration : ~/.optimusai/config.json + variables d'environnement + .env."""
from __future__ import annotations

import copy
import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

HOME = Path(os.environ.get("OPTIMUSAI_HOME", Path.home() / ".optimusai")).expanduser()
CONFIG_FILE = HOME / "config.json"


def load_dotenv(extra: list[Path] | None = None) -> list[Path]:
    """Charge les fichiers .env (les variables déjà définies restent prioritaires)."""
    loaded: list[Path] = []
    candidates = [Path.cwd() / ".env", HOME / ".env", *(extra or [])]
    for path in candidates:
        if not path.is_file():
            continue
        for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip().removeprefix("export ").strip()
            value = value.strip().strip('"').strip("'")
            os.environ.setdefault(key, value)
        loaded.append(path)
    return loaded


DEFAULTS: dict[str, Any] = {
    "agent": {
        "provider": "ollama",
        "model": None,
        "workspace": str(HOME / "workspace"),
        "max_iterations": 25,
        "temperature": 0.2,
        "max_tokens": 4096,
        "history_messages": 60,
        "timezone": "UTC",
    },
    # Surcharges par provider : {"openai": {"api_key": "...", "base_url": "...", "model": "..."}}
    "providers": {},
    "tools": {
        # ask  : confirmation pour exec / suppression / installation
        # auto : confirmation uniquement pour les actions dangereuses
        # yolo : aucune confirmation sauf actions dangereuses
        "approval": "ask",
        "approval_timeout": 300,
        "restrict_to_workspace": True,
        "exec_timeout": 120,
        "web": True,
        "disabled": [],
    },
    "channels": {
        "api": {"enabled": True, "host": "127.0.0.1", "port": 8765, "token": "", "allow_from": ["*"]},
        "telegram": {"enabled": False, "token": "", "allow_from": []},
    },
    "cron": {"enabled": True},
}


def _merge(base: dict[str, Any], over: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


@dataclass
class Config:
    data: dict[str, Any] = field(default_factory=lambda: copy.deepcopy(DEFAULTS))

    # --- accès pratiques -------------------------------------------------
    @property
    def agent(self) -> dict[str, Any]:
        return self.data["agent"]

    @property
    def tools(self) -> dict[str, Any]:
        return self.data["tools"]

    @property
    def channels(self) -> dict[str, Any]:
        return self.data["channels"]

    @property
    def providers(self) -> dict[str, Any]:
        return self.data["providers"]

    @property
    def workspace(self) -> Path:
        return Path(self.agent["workspace"]).expanduser()

    # --- (dé)sérialisation -----------------------------------------------
    @classmethod
    def from_dict(cls, d: dict[str, Any] | None) -> "Config":
        return cls(_merge(DEFAULTS, d or {}))

    def to_dict(self) -> dict[str, Any]:
        return copy.deepcopy(self.data)

    def save(self, path: Path | None = None) -> Path:
        path = path or CONFIG_FILE
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.data, indent=2, ensure_ascii=False), encoding="utf-8")
        return path


def load_config(path: Path | str | None = None) -> Config:
    """Charge la config, puis applique les variables d'environnement OPTIMUSAI_*."""
    load_dotenv()
    p = Path(path).expanduser() if path else CONFIG_FILE
    data: dict[str, Any] = {}
    if p.is_file():
        data = json.loads(p.read_text(encoding="utf-8"))
    cfg = Config.from_dict(data)
    # Rétrocompatibilité : l'ancienne CLI stockait provider/model à la racine du fichier.
    raw_agent = data.get("agent") or {}
    if data.get("provider") and not raw_agent.get("provider"):
        cfg.agent["provider"] = data["provider"]
    if data.get("model") and not raw_agent.get("model"):
        cfg.agent["model"] = data["model"]
    env = os.environ
    if env.get("OPTIMUSAI_PROVIDER"):
        cfg.agent["provider"] = env["OPTIMUSAI_PROVIDER"]
    if env.get("OPTIMUSAI_MODEL"):
        cfg.agent["model"] = env["OPTIMUSAI_MODEL"]
    if env.get("OPTIMUSAI_WORKSPACE"):
        cfg.agent["workspace"] = env["OPTIMUSAI_WORKSPACE"]
    if env.get("OPTIMUSAI_API_TOKEN"):
        cfg.channels["api"]["token"] = env["OPTIMUSAI_API_TOKEN"]
    if env.get("OPTIMUSAI_API_PORT"):
        cfg.channels["api"]["port"] = int(env["OPTIMUSAI_API_PORT"])
    if env.get("OPTIMUSAI_API_HOST"):
        cfg.channels["api"]["host"] = env["OPTIMUSAI_API_HOST"]
    if env.get("OPTIMUSAI_APPROVAL"):
        cfg.tools["approval"] = env["OPTIMUSAI_APPROVAL"]
    if env.get("TELEGRAM_BOT_TOKEN"):
        cfg.channels["telegram"]["token"] = env["TELEGRAM_BOT_TOKEN"]
        cfg.channels["telegram"]["enabled"] = True
    return cfg
