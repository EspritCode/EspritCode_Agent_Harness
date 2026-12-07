"""Planificateur de tâches : intervalles, expressions cron, exécution unique.

Au déclenchement, le message est republié sur le bus comme une demande utilisateur
(canal/chat d'origine), non interactive : les approbations y sont refusées sauf
tools.approval = "auto" / "yolo".
"""
from __future__ import annotations

import asyncio
import json
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..bus import MessageBus
from ..types import InboundMessage

try:  # croniter est optionnel : sans lui, seuls every_seconds et at sont disponibles
    from croniter import croniter
except ImportError:  # pragma: no cover
    croniter = None


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat(timespec="seconds")


class CronService:
    def __init__(self, workspace: Path, bus: MessageBus):
        self.file = workspace / "cron" / "jobs.json"
        self.bus = bus
        self.jobs: dict[str, dict[str, Any]] = {}
        self._task: asyncio.Task | None = None
        self._wake = asyncio.Event()
        self._load()

    # --- persistance -----------------------------------------------------
    def _load(self) -> None:
        if self.file.is_file():
            try:
                self.jobs = {j["id"]: j for j in json.loads(self.file.read_text(encoding="utf-8"))}
            except Exception:
                self.jobs = {}

    def _save(self) -> None:
        self.file.parent.mkdir(parents=True, exist_ok=True)
        self.file.write_text(json.dumps(list(self.jobs.values()), indent=2, ensure_ascii=False), encoding="utf-8")

    # --- API -------------------------------------------------------------
    def add(self, message: str, channel: str, chat_id: str, *, every_seconds: int | None = None,
            cron_expr: str | None = None, at: str | None = None, interactive: bool = False) -> dict[str, Any]:
        now = time.time()
        if every_seconds:
            if every_seconds < 10:
                raise ValueError("every_seconds doit être >= 10")
            schedule, nxt = f"toutes les {every_seconds}s", now + every_seconds
        elif cron_expr:
            if croniter is None:
                raise ValueError("expressions cron indisponibles : pip install croniter")
            if not croniter.is_valid(cron_expr):
                raise ValueError(f"expression cron invalide : {cron_expr}")
            schedule, nxt = f"cron {cron_expr}", croniter(cron_expr, now).get_next(float)
        elif at:
            dt = datetime.fromisoformat(at)
            if dt.tzinfo is None:
                dt = dt.astimezone()
            schedule, nxt = f"une fois à {dt.isoformat(timespec='minutes')}", dt.timestamp()
        else:
            raise ValueError("précisez every_seconds, cron_expr ou at")
        job = {"id": uuid.uuid4().hex[:8], "message": message, "channel": channel, "chat_id": chat_id,
               "every_seconds": every_seconds, "cron_expr": cron_expr, "at": at, "schedule": schedule,
               "next_run": nxt, "next_run_iso": _iso(nxt), "interactive": interactive}
        self.jobs[job["id"]] = job
        self._save()
        self._wake.set()
        return job

    def remove(self, job_id: str) -> bool:
        ok = self.jobs.pop(job_id, None) is not None
        if ok:
            self._save()
        return ok

    def list_jobs(self) -> list[dict[str, Any]]:
        return sorted(self.jobs.values(), key=lambda j: j["next_run"])

    # --- boucle ----------------------------------------------------------
    def _advance(self, job: dict[str, Any], now: float) -> bool:
        """Calcule la prochaine échéance ; False si la tâche est terminée (exécution unique)."""
        if job.get("every_seconds"):
            job["next_run"] = now + job["every_seconds"]
        elif job.get("cron_expr") and croniter is not None:
            job["next_run"] = croniter(job["cron_expr"], now).get_next(float)
        else:
            return False
        job["next_run_iso"] = _iso(job["next_run"])
        return True

    async def fire_due(self) -> int:
        now, fired = time.time(), 0
        for job in list(self.jobs.values()):
            if job["next_run"] <= now:
                await self.bus.publish_inbound(InboundMessage(
                    channel=job["channel"], sender_id="cron", chat_id=job["chat_id"],
                    content=f"[Tâche planifiée {job['id']}] {job['message']}",
                    metadata={"interactive": job.get("interactive", False), "cron_job": job["id"]}))
                fired += 1
                if not self._advance(job, now):
                    self.jobs.pop(job["id"], None)
        if fired:
            self._save()
        return fired

    async def _run(self) -> None:
        while True:
            await self.fire_due()
            nxt = min((j["next_run"] for j in self.jobs.values()), default=None)
            delay = 30.0 if nxt is None else max(0.5, min(30.0, nxt - time.time()))
            self._wake.clear()
            try:
                await asyncio.wait_for(self._wake.wait(), delay)
            except asyncio.TimeoutError:
                pass

    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._run(), name="cron")

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
