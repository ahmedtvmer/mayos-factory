"""Runs of one kind on GitHub: one at a time, in order, a few a day."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from factory.github_app import GitHubApp
from factory.state import State


@dataclass(frozen=True)
class Entry:
    signal: str
    status: str
    at: datetime
    # The run's number, the issue, the pull request: whatever this status needs.
    more: dict


class RunQueue:
    """Remembers under ``<kind>:<signal>`` how far each problem is."""

    def __init__(
        self,
        kind: str,
        workflow: str,
        max_a_day: int,
        run_within: timedelta,
        app: GitHubApp,
        state: State,
        now: Callable[[], datetime],
    ) -> None:
        self._kind = kind
        self._workflow = workflow
        self._max_a_day = max_a_day
        self._run_within = run_within
        self._app = app
        self._state = state
        self._now = now

    def read(self, signal: str) -> Entry | None:
        value = self._state.get(f"{self._kind}:{signal}")
        return _entry(signal, value) if value else None

    def write(self, signal: str, status: str, **more: object) -> None:
        entry = {"status": status, "at": self._now().isoformat(), **more}
        self._state.set(f"{self._kind}:{signal}", json.dumps(entry))

    def with_status(self, status: str) -> list[Entry]:
        """Oldest first."""
        prefix = f"{self._kind}:"
        entries = [
            _entry(key.removeprefix(prefix), value)
            for key, value in self._state.starting_with(prefix)
        ]
        return sorted((e for e in entries if e.status == status), key=lambda e: e.at)

    def used_today(self) -> int:
        day, _, used = (self._state.get(f"{self._kind}s today") or "").partition(" ")
        return int(used) if day == self._now().date().isoformat() else 0

    @property
    def left_today(self) -> int:
        return max(self._max_a_day - self.used_today(), 0)

    @property
    def paused(self) -> bool:
        return self._state.get("paused") is not None

    async def start_next(self, inputs: Callable[[Entry], dict[str, str]]) -> None:
        """Start the oldest waiting one, unless paused, busy or out of runs for today."""
        waiting = self.with_status("waiting")
        if not waiting or self.paused or self.with_status("running"):
            return
        if self.used_today() >= self._max_a_day:
            return
        entry = waiting[0]
        run = await self._app.start(self._workflow, inputs(entry))
        today = self._now().date().isoformat()
        self._state.set(f"{self._kind}s today", f"{today} {self.used_today() + 1}")
        self.write(entry.signal, "running", **{**entry.more, "run": run})

    async def finished(self) -> tuple[Entry, bool] | None:
        """The running one once it has ended, and whether it did what it should."""
        running = self.with_status("running")
        if not running:
            return None
        if running[0].more["run"] is None:
            return running[0], False
        outcome = await self._app.outcome(running[0].more["run"])
        if outcome == "running" and self._now() - running[0].at <= self._run_within:
            return None
        return running[0], outcome == "done"


def _entry(signal: str, value: str) -> Entry:
    more = json.loads(value)
    return Entry(signal, more.pop("status"), datetime.fromisoformat(more.pop("at")), more)
