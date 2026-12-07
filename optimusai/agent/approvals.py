"""Approbations : remplace la confirmation interactive du CLI par un échange via le canal.

Quand un outil sensible s'exécute, l'agent envoie une demande dans le chat d'origine
(kind="approval") et attend la réponse de l'utilisateur ("oui" / "non" / "toujours").
"""
from __future__ import annotations

import asyncio
import itertools
import re

from ..bus import MessageBus
from ..types import OutboundMessage

YES = {"o", "oui", "y", "yes", "ok", "/approve", "/oui"}
NO = {"n", "non", "no", "/deny", "/non"}
ALWAYS = {"t", "toujours", "a", "always", "/always"}

DANGEROUS = re.compile(
    r"(\brm\s+-[a-z]*r[a-z]*f?\s+(/|~|\*)|\bmkfs\b|\bdd\s+if=|:\(\)\s*\{|\bformat\s+[a-z]:|"
    r"\bdel\s+/s|\brmdir\s+/s|\bshutdown\b|\breboot\b|\bchmod\s+-R\s+777\s+/|>\s*/dev/sd)",
    re.I,
)


class ApprovalManager:
    def __init__(self, bus: MessageBus, mode: str = "ask", timeout: float = 300.0):
        self.bus = bus
        self.mode = mode
        self.timeout = timeout
        self._pending: dict[str, tuple[int, asyncio.Future[str]]] = {}
        self._always: dict[str, set[str]] = {}
        self._ids = itertools.count(1)

    def has_pending(self, session_key: str) -> bool:
        return session_key in self._pending

    def resolve(self, session_key: str, text: str) -> bool:
        """Appelé par la boucle sur chaque message entrant ; True si le message répondait à une demande."""
        entry = self._pending.get(session_key)
        if not entry:
            return False
        word = text.strip().lower().split()[0] if text.strip() else ""
        if word in YES:
            answer = "yes"
        elif word in NO:
            answer = "no"
        elif word in ALWAYS:
            answer = "always"
        else:
            return False  # message sans rapport : traité normalement
        _, fut = entry
        if not fut.done():
            fut.set_result(answer)
        return True

    def cancel(self, session_key: str) -> None:
        entry = self._pending.get(session_key)
        if entry and not entry[1].done():
            entry[1].set_result("no")

    async def request(self, ctx, kind: str, detail: str, *, dangerous: bool = False) -> tuple[bool, str]:
        """Retourne (autorisé, raison)."""
        mode = self.mode
        if mode == "yolo" and not dangerous:
            return True, ""
        if mode == "auto" and not dangerous:
            return True, ""
        if not dangerous and kind in self._always.get(ctx.session_key, set()):
            return True, ""
        if not ctx.interactive:
            return False, ("Refusé : aucune personne disponible pour confirmer cette action "
                           "(session non interactive). Utilisez tools.approval=\"yolo\" ou \"auto\" "
                           "pour les automatisations de confiance.")
        n = next(self._ids)
        fut: asyncio.Future[str] = asyncio.get_running_loop().create_future()
        self._pending[ctx.session_key] = (n, fut)
        label = "ACTION DANGEREUSE" if dangerous else "Confirmation requise"
        opts = "oui / non" if dangerous else "oui / non / toujours (pour ce type d'action)"
        await self.bus.publish_outbound(OutboundMessage(
            channel=ctx.channel, chat_id=ctx.chat_id, kind="approval",
            content=f"⚠ {label} [{n}] — {kind}\n{detail}\n\nRépondez : {opts}",
            metadata={"approval_id": n, "kind": kind, "dangerous": dangerous},
        ))
        try:
            answer = await asyncio.wait_for(fut, self.timeout)
        except asyncio.TimeoutError:
            return False, "Refusé : délai de confirmation dépassé."
        finally:
            self._pending.pop(ctx.session_key, None)
        if answer == "always" and not dangerous:
            self._always.setdefault(ctx.session_key, set()).add(kind)
            return True, ""
        if answer in ("yes", "always"):
            return True, ""
        return False, "Refusé par l'utilisateur."
