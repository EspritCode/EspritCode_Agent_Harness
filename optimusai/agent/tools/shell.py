"""Exécution de commandes shell et installation d'applications."""
from __future__ import annotations

import asyncio
import os
import platform
import shutil
import signal

from ..approvals import DANGEROUS
from .base import Tool, ToolContext, truncate

SECRET_SUFFIXES = ("_API_KEY", "_TOKEN", "_SECRET", "_PASSWORD")


def clean_env() -> dict[str, str]:
    """Environnement du sous-processus, sans les clés API : un script lancé par le modèle ne les voit pas."""
    return {k: v for k, v in os.environ.items() if not k.upper().endswith(SECRET_SUFFIXES)}


async def run_shell(command: str, cwd: str, timeout: float) -> str:
    kwargs: dict = {}
    if os.name == "posix":
        kwargs["start_new_session"] = True
    proc = await asyncio.create_subprocess_shell(
        command, cwd=cwd, env=clean_env(), stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT, **kwargs)
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout)
    except asyncio.TimeoutError:
        _kill(proc)
        await proc.wait()
        return f"Timeout après {int(timeout)} s : commande interrompue."
    except asyncio.CancelledError:
        _kill(proc)
        raise
    text = out.decode("utf-8", errors="replace")
    head = "" if proc.returncode == 0 else f"Échec (code {proc.returncode})\n"
    return head + (truncate(text) or "(aucune sortie)")


def _kill(proc: asyncio.subprocess.Process) -> None:
    try:
        if os.name == "posix":
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        else:
            proc.kill()
    except ProcessLookupError:
        pass


class Exec(Tool):
    name = "exec"
    description = ("Exécute une commande shell dans le workspace (ou cwd) et retourne sa sortie. "
                   "Soumis à la politique d'approbation.")
    parameters = {"type": "object", "properties": {
        "command": {"type": "string"},
        "cwd": {"type": "string", "description": "dossier de travail (défaut : workspace)"},
        "timeout": {"type": "integer", "description": "secondes (défaut : config tools.exec_timeout)"}},
        "required": ["command"]}

    async def run(self, ctx: ToolContext, command: str, cwd: str = ".", timeout: int | None = None) -> str:
        workdir = ctx.resolve_path(cwd)
        dangerous = bool(DANGEROUS.search(command))
        ok, why = await ctx.approvals.request(
            ctx, "commande", f"{command}\n[dans {workdir}]", dangerous=dangerous)
        if not ok:
            return why
        t = float(timeout or ctx.config.tools.get("exec_timeout", 120))
        return await run_shell(command, str(workdir), t)


class InstallApp(Tool):
    name = "install_app"
    description = "Installe une application via le gestionnaire de paquets du système (confirmation requise)."
    parameters = {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]}

    async def run(self, ctx: ToolContext, name: str) -> str:
        if not name.replace("-", "").replace("_", "").replace(".", "").replace("+", "").isalnum():
            raise PermissionError("nom de paquet invalide.")
        system = platform.system()
        if system == "Windows":
            cmd = f"winget install --silent {name}"
        elif system == "Darwin":
            cmd = f"brew install {name}"
        elif shutil.which("apt-get"):
            cmd = f"sudo apt-get install -y {name}"
        elif shutil.which("dnf"):
            cmd = f"sudo dnf install -y {name}"
        elif shutil.which("pacman"):
            cmd = f"sudo pacman -S --noconfirm {name}"
        else:
            return "Aucun gestionnaire de paquets reconnu."
        ok, why = await ctx.approvals.request(ctx, "installation", cmd)
        if not ok:
            return why
        return await run_shell(cmd, str(ctx.workspace), 900)
