"""Outils « méta » : skills, plan, mémoire, message, cron, sous-agents, analyse de dépôt."""
from __future__ import annotations

import asyncio
import os
import tempfile
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from ...types import OutboundMessage
from ..approvals import DANGEROUS  # noqa: F401  (réexport utile aux plugins)
from .base import Tool, ToolContext, truncate


def _schema(props: dict, required: list[str]) -> dict:
    return {"type": "object", "properties": props, "required": required}


# --------------------------------------------------------------------------
class UseSkill(Tool):
    name = "use_skill"
    description = "Charge les instructions d'une skill par son nom."
    parameters = _schema({"name": {"type": "string"}}, ["name"])
    read_only = True

    async def run(self, ctx: ToolContext, name: str) -> str:
        skills = ctx.services.get("skills", {})
        s = skills.get(name)
        if not s:
            return f"Skill inconnue. Disponibles : {', '.join(skills) or 'aucune'}"
        return s["body"]


# --------------------------------------------------------------------------
_DONE = {"done", "completed", "complete", "finished", "x", "termine", "terminé", "fini", "fait", "ok"}
_DOING = {"doing", "in_progress", "in-progress", "running", "active", "current", "started", "~", "en cours"}


def _state(word: str) -> str:
    w = word.strip().lower()
    return "done" if w in _DONE else "doing" if w in _DOING else "todo"


def parse_plan(plan: Any) -> list[tuple[str, str]]:
    """Accepte '[ ] / [~] / [x] texte' (une étape par ligne) ou une liste d'objets {step,status}."""
    steps: list[tuple[str, str]] = []
    if isinstance(plan, list):
        for it in plan:
            if isinstance(it, dict):
                text = str(it.get("step") or it.get("text") or it.get("content") or "")
                if text:
                    steps.append((_state(str(it.get("status", "todo"))), text))
            elif it:
                steps.append(("todo", str(it)))
        return steps
    for line in str(plan or "").splitlines():
        line = line.strip().lstrip("-*• ").strip()
        if not line:
            continue
        state = "todo"
        if line.startswith("[") and "]" in line:
            mark, line = line[1:].split("]", 1)
            state = _state(mark) if mark.strip() else "todo"
        steps.append((state, line.strip()))
    return steps


class UpdatePlan(Tool):
    name = "update_plan"
    description = ("Publie la liste des étapes de la tâche pour l'utilisateur. Une étape par ligne : "
                   "'[ ] à faire', '[~] en cours', '[x] terminée'. Envoyer toujours la liste complète.")
    parameters = _schema({"plan": {"type": "string"}}, ["plan"])
    read_only = True

    async def run(self, ctx: ToolContext, plan: Any = None, **kw: Any) -> str:
        if plan is None:  # tolère les noms alternatifs inventés par certains modèles
            plan = next((kw[k] for k in ("steps", "tasks", "todos", "items") if k in kw), None)
        steps = parse_plan(plan)
        if not steps:
            return "Plan vide ou illisible : une étape par ligne, au format '[ ] à faire', '[~] en cours', '[x] terminée'."
        icons = {"done": "✔", "doing": "▶", "todo": "○"}
        text = "\n".join(f"{icons[s]} {t}" for s, t in steps)
        done = sum(1 for s, _ in steps if s == "done")
        await ctx.bus.publish_outbound(OutboundMessage(
            ctx.channel, ctx.chat_id, f"Plan ({done}/{len(steps)})\n{text}", kind="progress",
            metadata={"plan": [{"status": s, "step": t} for s, t in steps]}))
        return f"Plan enregistré ({done}/{len(steps)} terminées)."


# --------------------------------------------------------------------------
class Remember(Tool):
    name = "remember"
    description = ("Enregistre un fait durable (préférence, décision, info projet) dans la mémoire à long terme "
                   "(memory/MEMORY.md), rechargée à chaque conversation. Ne pas y mettre de secrets.")
    parameters = _schema({"note": {"type": "string"}}, ["note"])

    async def run(self, ctx: ToolContext, note: str) -> str:
        f = ctx.workspace / "memory" / "MEMORY.md"
        f.parent.mkdir(parents=True, exist_ok=True)
        with f.open("a", encoding="utf-8") as fh:
            fh.write(f"- [{datetime.now():%Y-%m-%d}] {note.strip()}\n")
        return "Mémorisé."


class SendMessage(Tool):
    name = "message"
    description = "Envoie un message intermédiaire à l'utilisateur (ou à un autre chat) sans terminer la tâche."
    parameters = _schema({"content": {"type": "string"}, "channel": {"type": "string"},
                          "chat_id": {"type": "string"}}, ["content"])

    async def run(self, ctx: ToolContext, content: str, channel: str | None = None,
                  chat_id: str | None = None) -> str:
        if (channel or chat_id) and (channel, chat_id) != (ctx.channel, ctx.chat_id):
            if not ctx.config.tools.get("allow_cross_chat_messages", False):
                raise PermissionError("envoi vers un autre chat désactivé (tools.allow_cross_chat_messages).")
        await ctx.bus.publish_outbound(OutboundMessage(
            channel or ctx.channel, chat_id or ctx.chat_id, content, kind="notice"))
        return "Message envoyé."


# --------------------------------------------------------------------------
class CronTool(Tool):
    name = "cron"
    description = ("Planifie des tâches : action=add (message + every_seconds | cron_expr | at ISO), "
                   "action=list, action=remove (id). Au déclenchement, le message est exécuté comme une demande de l'utilisateur.")
    parameters = _schema({"action": {"type": "string", "enum": ["add", "list", "remove"]},
                          "message": {"type": "string"}, "every_seconds": {"type": "integer"},
                          "cron_expr": {"type": "string", "description": "ex. '0 9 * * 1-5'"},
                          "at": {"type": "string", "description": "date ISO 8601, exécution unique"},
                          "id": {"type": "string"}}, ["action"])

    async def run(self, ctx: ToolContext, action: str, message: str = "", every_seconds: int | None = None,
                  cron_expr: str | None = None, at: str | None = None, id: str | None = None) -> str:
        svc = ctx.services.get("cron")
        if svc is None:
            return "Service cron désactivé."
        if action == "list":
            jobs = svc.list_jobs()
            return "\n".join(f"{j['id']}  {j['schedule']}  → {j['message'][:80]}" for j in jobs) or "Aucune tâche."
        if action == "remove":
            return "Supprimée." if id and svc.remove(id) else "Introuvable."
        if not message:
            return "message requis."
        job = svc.add(message, ctx.channel, ctx.chat_id, every_seconds=every_seconds, cron_expr=cron_expr, at=at,
                      interactive=False)
        return f"Tâche {job['id']} planifiée ({job['schedule']}). Prochaine exécution : {job['next_run_iso']}"


# --------------------------------------------------------------------------
class Spawn(Tool):
    name = "spawn"
    description = ("Lance un sous-agent en arrière-plan pour une tâche autonome (recherche, analyse...). "
                   "Son résultat revient dans la conversation quand il est terminé.")
    parameters = _schema({"task": {"type": "string"}, "label": {"type": "string"}}, ["task"])

    async def run(self, ctx: ToolContext, task: str, label: str = "") -> str:
        spawn = ctx.services.get("spawn")
        if spawn is None:
            return "Sous-agents indisponibles dans ce contexte."
        return await spawn(ctx, task, label or task[:40])


# --------------------------------------------------------------------------
class AnalyzeRepo(Tool):
    name = "analyze_repo"
    description = ("Reverse engineering : analyse un dépôt GitHub (URL) ou un dossier local et produit une carte "
                   "du projet (extensions, manifestes, points d'entrée, arborescence, README).")
    parameters = _schema({"target": {"type": "string"}}, ["target"])
    read_only = False  # le clone d'une URL passe par une approbation

    async def run(self, ctx: ToolContext, target: str) -> str:
        tmp = None
        if target.startswith(("http://", "https://", "git@")):
            ok, why = await ctx.approvals.request(ctx, "git clone", target)
            if not ok:
                return why
            tmp = tempfile.mkdtemp(prefix="rea_")
            env = {k: v for k, v in os.environ.items() if not k.endswith(("_API_KEY", "_TOKEN"))}
            env["GIT_TERMINAL_PROMPT"] = "0"
            proc = await asyncio.create_subprocess_exec(
                "git", "clone", "--depth", "1", "--", target, tmp, env=env,
                stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
            try:
                _, err = await asyncio.wait_for(proc.communicate(), 300)
            except asyncio.TimeoutError:
                proc.kill()
                return "Échec du clone : timeout."
            if proc.returncode != 0:
                return f"Échec du clone : {err.decode(errors='replace')[:500]}"
            root = Path(tmp)
        else:
            root = ctx.resolve_path(target)
            if not root.exists():
                return "Cible introuvable."
        report = await asyncio.to_thread(_map_repo, root, target)
        if tmp:
            report += f"\n\n(Clone temporaire : {tmp})"
        return truncate(report, 14000)


def _map_repo(root: Path, target: str) -> str:
    skip = {".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build", "target"}
    files: list[Path] = []
    exts: dict[str, int] = {}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in skip]
        for fn in filenames:
            f = Path(dirpath) / fn
            files.append(f)
            k = f.suffix or f.name
            exts[k] = exts.get(k, 0) + 1
    manifests = [f for f in files if f.name in {
        "package.json", "pyproject.toml", "requirements.txt", "Cargo.toml", "go.mod", "pom.xml",
        "build.gradle", "Makefile", "Dockerfile", "docker-compose.yml", "CMakeLists.txt", "composer.json", "Gemfile"}]
    entries = [f for f in files if f.name in {
        "main.py", "app.py", "cli.py", "__main__.py", "index.js", "main.js", "main.ts", "index.ts", "main.go",
        "main.rs", "lib.rs", "Main.java", "manage.py", "server.js"}]
    readme = next((f for f in files if f.name.lower().startswith("readme")), None)
    rel = lambda f: str(f.relative_to(root))  # noqa: E731
    report = [
        f"# Rapport REA : {target}", f"Fichiers : {len(files)}",
        "Extensions : " + ", ".join(f"{k}={v}" for k, v in sorted(exts.items(), key=lambda x: -x[1])[:12]),
        "Manifestes : " + ", ".join(rel(m) for m in manifests),
        "Points d'entrée : " + ", ".join(rel(e) for e in entries),
        "\n## Arborescence (150 premiers)\n" + "\n".join(rel(f) for f in sorted(files)[:150]),
    ]
    for m in manifests[:3]:
        report.append(f"\n## {m.name}\n" + truncate(m.read_text(errors="replace"), 1500))
    if readme:
        report.append("\n## README\n" + truncate(readme.read_text(errors="replace"), 2500))
    return "\n".join(report)
