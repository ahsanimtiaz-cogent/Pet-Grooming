"""Follow-up scheduling, split across the process boundary.

The MCP server is intentionally ignorant of Discord, so a follow-up has two
halves:

  * ``IntentScheduler`` — records *that* a follow-up is due (lead, time, note).
    The ``schedule_followup`` MCP tool writes here; it is the authoritative,
    inspectable record (the eval suite asserts against ``.pending``).
  * ``DiscordFollowupRunner`` — lives in the bot process and actually fires a
    coroutine (the reminder DM) at the due time via APScheduler.

This keeps the tool deterministic/testable while the host owns the side effect.
"""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Awaitable, Callable

from apscheduler.schedulers.asyncio import AsyncIOScheduler


class IntentScheduler:
    """In-memory record of pending follow-ups (server + eval side)."""

    def __init__(self) -> None:
        self._jobs: list[dict] = []

    def add(self, lead_id: str, run_at_iso: str, note: str) -> str:
        job_id = uuid.uuid4().hex[:10]
        self._jobs.append(
            {"job_id": job_id, "lead_id": lead_id, "run_at_iso": run_at_iso, "note": note}
        )
        return job_id

    @property
    def pending(self) -> list[dict]:
        return list(self._jobs)

    def for_lead(self, lead_id: str) -> list[dict]:
        return [j for j in self._jobs if j["lead_id"] == lead_id]


class DiscordFollowupRunner:
    """Fires reminder coroutines at their due time (bot/host side)."""

    def __init__(self) -> None:
        self._scheduler = AsyncIOScheduler()

    def start(self) -> None:
        if not self._scheduler.running:
            self._scheduler.start()

    def schedule(self, run_at: datetime, coro: Callable[[], Awaitable[None]]) -> None:
        # AsyncIOScheduler runs coroutine functions on the running loop.
        self._scheduler.add_job(coro, trigger="date", run_date=run_at, misfire_grace_time=3600)
