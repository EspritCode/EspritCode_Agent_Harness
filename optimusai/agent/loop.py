"""Boucle d'agent : consomme le bus, exécute un tour par message, publie la réponse."""
from __future__ import annotations

import asyncio
import contextlib
import logging
import uuid
from dataclasses import replace
from typing import Any

from ..bus import MessageBus
from ..config import Config
from ..cron import CronService
from ..providers import PROVIDERS, ProviderError, make_provider
from ..providers.base import LLMProvider
from ..session import Session, SessionManager
from ..types import InboundMessage, OutboundMessage
from .approvals import ApprovalManager
from .context import ContextBuilder
from .runner import AgentRunner, RunResult
from .skills import discover_skills
from .tools import ToolRegistry, default_registry
from .tools.base import ToolContext

log = logging.getLogger("optimusai.loop")

HELP = """Commandes :
  /new      nouvelle conversation (efface l'historique de ce chat)
  /stop     interrompt la tâche en cours
  /status   modèle, workspace, outils, tâches planifiées
  /model    modèle actuel ; /model NOM change de modèle (sauvegardé)
  /model provider/NOM  change aussi de provider
  /models   liste les modèles disponibles du provider courant
  /help     cette aide
Confirmations : répondez « oui », « non » ou « toujours » quand l'agent demande une autorisation."""

SUBAGENT_TOOLS_EXCLUDED = {"spawn", "message", "cron", "update_plan"}
MAX_SUBAGENTS = 3

SUMMARY_PROMPT = ("Résume cette conversation en quelques points : demandes de l'utilisateur, décisions, fichiers "
                  "créés ou modifiés, état d'avancement, points en suspens. Pas de secrets. 200 mots maximum.")


class AgentLoop:
    def __init__(self, config: Config, bus: MessageBus, provider: LLMProvider, *,
                 tools: ToolRegistry | None = None, cron: CronService | None = None):
        self.config = config
        self.bus = bus
        self.provider = provider
        self.workspace = config.workspace
        self.context = ContextBuilder(self.workspace)
        self.context.bootstrap_workspace()
        self.sessions = SessionManager(self.workspace)
        self.approvals = ApprovalManager(bus, config.tools.get("approval", "ask"),
                                         float(config.tools.get("approval_timeout", 300)))
        self.tools = tools or default_registry(config)
        self.cron = cron if cron is not None else (
            CronService(self.workspace, bus) if config.data["cron"].get("enabled", True) else None)
        self.skills = discover_skills(self.workspace)
        a = config.agent
        self.runner = AgentRunner(provider, model=a.get("model") or None, temperature=a["temperature"],
                                  max_tokens=a["max_tokens"])
        self._locks: dict[str, asyncio.Lock] = {}
        self._turns: dict[str, set[asyncio.Task]] = {}
        self._background: set[asyncio.Task] = set()
        self._running = False

    # --- contexte d'outils ------------------------------------------------
    def make_ctx(self, channel: str, chat_id: str, session_key: str, interactive: bool = True) -> ToolContext:
        return ToolContext(
            workspace=self.workspace, config=self.config, bus=self.bus, approvals=self.approvals,
            channel=channel, chat_id=chat_id, session_key=session_key, interactive=interactive,
            services={"skills": self.skills, "cron": self.cron, "spawn": self._spawn})

    # --- boucle principale ------------------------------------------------
    async def run(self) -> None:
        self._running = True
        if self.cron:
            self.cron.start()
        log.info("Agent démarré (provider=%s, modèle=%s, workspace=%s)",
                 self.provider.name, self.runner.model or self.provider.model, self.workspace)
        while self._running:
            try:
                msg = await asyncio.wait_for(self.bus.consume_inbound(), 1.0)
            except asyncio.TimeoutError:
                continue
            task = asyncio.create_task(self._dispatch(msg))
            self._turns.setdefault(msg.session_key, set()).add(task)
            task.add_done_callback(lambda t, k=msg.session_key: self._turns.get(k, set()).discard(t))

    async def stop(self) -> None:
        self._running = False
        for tasks in list(self._turns.values()):
            for t in list(tasks):
                t.cancel()
        for t in list(self._background):
            t.cancel()
        if self.cron:
            await self.cron.stop()
        await self.provider.aclose()

    async def _reply(self, msg: InboundMessage, text: str, kind: str = "final") -> None:
        await self.bus.publish_outbound(OutboundMessage(msg.channel, msg.chat_id, text, kind, dict(msg.metadata)))

    async def _dispatch(self, msg: InboundMessage) -> None:
        key, text = msg.session_key, msg.content.strip()
        try:
            # 1. réponse à une demande d'approbation en attente (le tour est bloqué dessus)
            if self.approvals.has_pending(key) and self.approvals.resolve(key, text):
                return
            # 2. commandes
            if text.startswith("/"):
                if await self._command(msg, text):
                    return
            # 3. tour d'agent, sérialisé par session
            async with self._locks.setdefault(key, asyncio.Lock()):
                await self._turn(msg)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # ne jamais laisser une erreur tuer la boucle
            log.exception("erreur pendant le tour de %s", key)
            await self._reply(msg, f"Erreur interne : {type(e).__name__}: {e}")

    async def _command(self, msg: InboundMessage, text: str) -> bool:
        cmd = text.split()[0].lower().split("@")[0]
        key = msg.session_key
        if cmd == "/help":
            await self._reply(msg, HELP, "notice")
        elif cmd == "/new":
            self.sessions.delete(key)
            await self._reply(msg, "Nouvelle conversation.", "notice")
        elif cmd == "/stop":
            self.approvals.cancel(key)
            n = 0
            for t in list(self._turns.get(key, set())):
                if t is not asyncio.current_task():
                    t.cancel()
                    n += 1
            await self._reply(msg, "Tâche interrompue." if n else "Rien à interrompre.", "notice")
        elif cmd == "/status":
            jobs = len(self.cron.jobs) if self.cron else 0
            await self._reply(msg, (
                f"Provider : {self.provider.name}\nModèle : {self.runner.model or self.provider.model}\n"
                f"Workspace : {self.workspace}\nApprobation : {self.approvals.mode}\n"
                f"Outils : {', '.join(self.tools.names)}\nSkills : {', '.join(self.skills) or 'aucune'}\n"
                f"Tâches planifiées : {jobs}"), "notice")
        elif cmd in ("/model", "/models"):
            await self._model_command(msg, text, cmd)
        else:
            return False  # commande inconnue : traitée comme du texte
        return True

    async def _model_command(self, msg: InboundMessage, text: str, cmd: str) -> None:
        """Gère /model et /models depuis n'importe quel canal (WebUI, Telegram, API)."""
        if cmd == "/models":
            try:
                ids, err = await self.provider.list_models(), None
            except Exception as e:  # réseau, clé invalide, endpoint absent...
                ids, err = [], f"{type(e).__name__}: {e}"
            cur = self.runner.model or self.provider.model
            lines = [f"Provider : {self.provider.name}", f"Modèle actuel : {cur}"]
            if err:
                lines.append(f"Liste indisponible : {err[:300]}")
            elif not ids:
                lines.append("L'API n'a renvoyé aucun modèle.")
            else:
                lines.append(f"{len(ids)} modèle(s) :")
                lines += [f"  {'→ ' if m == cur else '  '}{m}" for m in ids]
            lines += ["", "Changer : /model NOM   (ou /model provider/NOM)"]
            await self._reply(msg, "\n".join(lines), "notice")
            return
        parts = text.split(maxsplit=1)
        arg = parts[1].strip() if len(parts) > 1 else ""
        if not arg:
            cur = self.runner.model or self.provider.model
            await self._reply(msg, f"Modèle actuel : {self.provider.name}/{cur}\n"
                                  "Lister : /models — changer : /model NOM (ou /model provider/NOM)", "notice")
            return
        provider_name, sep, model = arg.partition("/")
        if not (sep and provider_name in PROVIDERS):
            provider_name, model = self.provider.name, arg
        await self._switch_model(msg, provider_name, model.strip())

    async def _switch_model(self, msg: InboundMessage, provider_name: str, model: str) -> None:
        if not model:
            await self._reply(msg, "Nom de modèle vide.", "notice")
            return
        try:
            if provider_name != self.provider.name:
                new = make_provider(self.config, provider_name, model=model)
                old = self.provider
                self.provider, self.runner.provider = new, new
                self.runner.model = new.model
                await old.aclose()
            else:
                self.runner.model = model
        except ProviderError as e:
            await self._reply(msg, f"Impossible de changer de modèle : {e}", "notice")
            return
        self.config.agent["provider"] = self.provider.name
        self.config.agent["model"] = self.runner.model
        note = " (enregistré)"
        try:
            self.config.save()
        except OSError as e:
            note = f" (non enregistré : {e})"
        await self._reply(msg, f"Modèle : {self.provider.name}/{self.runner.model}{note}", "notice")

    # --- un tour ------------------------------------------------------------
    async def _turn(self, msg: InboundMessage) -> None:
        key = msg.session_key
        session = self.sessions.get(key)
        ctx = self.make_ctx(msg.channel, msg.chat_id, key, msg.interactive)

        async def progress(text: str) -> None:
            await self.bus.publish_outbound(OutboundMessage(msg.channel, msg.chat_id, text, "progress",
                                                            dict(msg.metadata)))

        content = msg.content
        project = str(msg.metadata.get("project") or "").strip()
        if project:  # projet choisi dans la WebUI : sous-dossier du workspace
            content = f"[Projet courant : {project} — travaille dans ce dossier du workspace]\n{content}"
        try:
            result = await self._run(session, content, ctx, progress)
        except asyncio.CancelledError:
            session.add({"role": "user", "content": msg.content},
                        {"role": "assistant", "content": "[interrompu par l'utilisateur]"})
            self.sessions.save(session)
            raise
        await self._reply(msg, result.content or "(réponse vide)")

    async def _run(self, session: Session, content: str, ctx: ToolContext, progress=None) -> RunResult:
        system = self.context.system_prompt(channel=ctx.channel, skills=self.skills, summary=session.summary,
                                            full_access=ctx.approvals.mode == "yolo")
        history = session.history(self.config.agent["history_messages"])
        user = {"role": "user", "content": content}
        messages = [{"role": "system", "content": system}, *history, user]
        result = await self.runner.run(messages, self.tools, ctx,
                                       max_iterations=self.config.agent["max_iterations"], on_progress=progress)
        if not result.error:  # une erreur de provider n'est pas mémorisée dans l'historique
            session.add(user, *result.new_messages)
            await self._compact(session)
            self.sessions.save(session)
        return result

    async def _compact(self, session: Session) -> None:
        """Quand l'historique dépasse 2× la fenêtre, résume la première moitié dans session.summary."""
        window = self.config.agent["history_messages"]
        if len(session.messages) <= window * 2:
            return
        cut = len(session.messages) - window
        while cut < len(session.messages) and session.messages[cut]["role"] != "user":
            cut += 1  # couper sur un tour utilisateur pour ne pas séparer un appel d'outil de son résultat
        old, session.messages = session.messages[:cut], session.messages[cut:]
        transcript = "\n".join(f"{m['role']}: {str(m.get('content') or '')[:600]}" for m in old
                               if m["role"] in ("user", "assistant") and m.get("content"))
        prompt = [{"role": "system", "content": SUMMARY_PROMPT},
                  {"role": "user", "content": (f"Résumé précédent :\n{session.summary}\n\n" if session.summary else "")
                   + f"Nouveaux échanges :\n{transcript[-12000:]}"}]
        resp = await self.provider.chat(prompt, None, model=self.runner.model, temperature=0.1, max_tokens=600)
        if resp.finish_reason != "error" and resp.content:
            session.summary = resp.content.strip()

    # --- API directe (SDK, tests) ---------------------------------------------
    async def process_direct(self, content: str, *, session_key: str = "sdk:direct", channel: str = "sdk",
                             chat_id: str = "direct", interactive: bool = False) -> str:
        """Exécute un tour sans passer par le bus d'entrée et retourne la réponse."""
        async with self._locks.setdefault(session_key, asyncio.Lock()):
            session = self.sessions.get(session_key)
            ctx = self.make_ctx(channel, chat_id, session_key, interactive)
            return (await self._run(session, content, ctx)).content

    # --- sous-agents ----------------------------------------------------------
    async def _spawn(self, ctx: ToolContext, task: str, label: str) -> str:
        if len(self._background) >= MAX_SUBAGENTS:
            return f"Trop de sous-agents actifs (max {MAX_SUBAGENTS})."
        sid = uuid.uuid4().hex[:6]
        sub_ctx = replace(ctx, services={**ctx.services, "spawn": None})
        registry = self.tools.subset({n for n in self.tools.names if n not in SUBAGENT_TOOLS_EXCLUDED})

        async def work() -> None:
            system = ("Tu es un sous-agent d'EspritCode Agent. Accomplis la tâche demandée de façon autonome avec tes outils, "
                      "puis réponds par un compte rendu factuel et concis (résultats, fichiers créés, problèmes). "
                      f"Workspace : {self.workspace}")
            msgs = [{"role": "system", "content": system}, {"role": "user", "content": task}]
            try:
                res = await self.runner.run(msgs, registry, sub_ctx, max_iterations=self.config.agent["max_iterations"])
                body = res.content
            except asyncio.CancelledError:
                body = "interrompu."
                raise
            except Exception as e:
                body = f"échec : {type(e).__name__}: {e}"
            finally:
                await self.bus.publish_inbound(InboundMessage(
                    channel=ctx.channel, sender_id="subagent", chat_id=ctx.chat_id,
                    content=f"[Sous-agent « {label} » ({sid}) terminé]\n{body}\n\n"
                            "Résume ce résultat pour l'utilisateur.",
                    metadata={"interactive": ctx.interactive, "subagent": sid}))

        t = asyncio.create_task(work(), name=f"subagent-{sid}")
        self._background.add(t)
        t.add_done_callback(self._background.discard)
        return f"Sous-agent {sid} lancé (« {label} »). Son compte rendu arrivera dans cette conversation."
