"""Drafts: one for each problem, in order, a few a day, and what the owner answered."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from datetime import datetime, timedelta

from factory import messages
from factory.deploys import Reply
from factory.github import Unavailable
from factory.github_app import GitHubApp
from factory.messages import Message
from factory.sentry import Muter
from factory.state import State

logger = logging.getLogger("factory")

WORKFLOW = "factory-draft.yml"
MAX_A_DAY = 5
RUN_WITHIN = timedelta(minutes=30)
ANSWER_WITHIN = timedelta(days=7)

# A problem in one of these states already has a draft, or will get one.
_OPEN = ("waiting", "running", "ready")
_CLOSED = {
    "rejected": "You already rejected this draft.",
    "muted": "You already muted this error.",
    "failed": "This draft did not finish.",
}


class Drafts:
    """Remembers under ``draft:<signal>`` how far each problem is.

    A signal is ``error-<Sentry issue>`` or ``test-<GitHub check>``.
    """

    def __init__(
        self, app: GitHubApp, muter: Muter | None, state: State, now: Callable[[], datetime]
    ) -> None:
        self._app = app
        self._muter = muter
        self._state = state
        self._now = now

    def add(self, signal: str) -> None:
        """Ask for a draft. A problem that has one open gets no second one."""
        found = self._read(signal)
        if found is None or found["status"] not in _OPEN or self._too_old(found):
            self._write(signal, "waiting")

    async def poll(self) -> list[Message]:
        """Follow the running draft, or start the next one."""
        try:
            running = self._with("running")
            if running:
                return await self._follow(*running[0])
            waiting = self._with("waiting")
            if waiting and not self.paused and self._used_today() < MAX_A_DAY:
                await self._start(waiting[0][0])
        except Unavailable as error:
            logger.warning("Drafts: %s", error)
        return []

    def said(self, message: Message) -> None:
        """Drafts change their state before posting, so there is nothing to add."""

    @property
    def paused(self) -> bool:
        return self._state.get("paused") is not None

    def pause(self) -> Reply:
        self._state.set("paused", self._now().isoformat())
        return Reply("Paused. I won't start anything new. New problems wait in order.")

    def resume(self) -> Reply:
        self._state.clear("paused")
        count = len(self._with("waiting"))
        return Reply(f"Working again. {messages.count(count, 'problem')} waiting.")

    def reject(self, signal: str, reason: str) -> Reply:
        refusal = self._refusal(signal)
        if refusal:
            return Reply(refusal)
        self._write(signal, "rejected", reason=" ".join(reason.split())[:500])
        return Reply("Rejected. I'll only bring it up again if it comes back after a fix.")

    async def mute(self, signal: str) -> Reply:
        refusal = self._refusal(signal)
        if refusal:
            return Reply(refusal)
        kind, _, number = signal.partition("-")
        if kind != "error" or self._muter is None:
            return Reply("I can't mute this one. Use Reject instead.")
        try:
            await self._muter.mute(number)
        except Unavailable:
            return Reply("Sentry did not accept that. Nothing changed. Please try again.")
        self._write(signal, "muted")
        return Reply("Muted, in Sentry too.")

    def _refusal(self, signal: str) -> str | None:
        found = self._read(signal)
        if found is None or found["status"] == "waiting":
            return "I don't know this draft."
        if found["status"] in _CLOSED:
            return _CLOSED[found["status"]]
        if self._too_old(found):
            return "This draft is more than 7 days old, so it has ended."
        return None

    async def _start(self, signal: str) -> None:
        run = await self._app.start(WORKFLOW, {"signal": signal})
        today = self._now().date().isoformat()
        self._state.set("drafts today", f"{today} {self._used_today() + 1}")
        self._write(signal, "running", run=run)

    async def _follow(self, signal: str, found: dict) -> list[Message]:
        outcome = await self._app.outcome(found["run"])
        late = self._now() - datetime.fromisoformat(found["at"]) > RUN_WITHIN
        if outcome == "running" and not late:
            return []
        if outcome == "done":
            # The run posted the draft itself, with its buttons.
            self._write(signal, "ready", run=found["run"])
            return []
        self._write(signal, "failed", run=found["run"])
        return [messages.draft_failed(signal, found["run"])]

    def _used_today(self) -> int:
        day, _, used = (self._state.get("drafts today") or "").partition(" ")
        return int(used) if day == self._now().date().isoformat() else 0

    def _too_old(self, found: dict) -> bool:
        age = self._now() - datetime.fromisoformat(found["at"])
        return found["status"] == "ready" and age > ANSWER_WITHIN

    def _with(self, status: str) -> list[tuple[str, dict]]:
        """Oldest first."""
        entries = [
            (key.removeprefix("draft:"), json.loads(value))
            for key, value in self._state.starting_with("draft:")
        ]
        chosen = [entry for entry in entries if entry[1]["status"] == status]
        return sorted(chosen, key=lambda entry: entry[1]["at"])

    def _read(self, signal: str) -> dict | None:
        value = self._state.get(f"draft:{signal}")
        return json.loads(value) if value else None

    def _write(self, signal: str, status: str, **more: object) -> None:
        entry = {"status": status, "at": self._now().isoformat(), **more}
        self._state.set(f"draft:{signal}", json.dumps(entry))
