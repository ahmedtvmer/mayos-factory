"""Drafts: one for each problem, and what the owner answered."""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import date, datetime, timedelta

from factory import messages
from factory.deploys import Reply
from factory.fixes import Fixes
from factory.github import Unavailable
from factory.github_app import GitHubApp
from factory.messages import Message
from factory.record import Record, kind_of
from factory.run_queue import Entry, RunQueue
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
    "approved": "You already approved this draft.",
    "rejected": "You already rejected this draft.",
    "muted": "You already muted this error.",
    "failed": "This draft did not finish.",
}


class Drafts:
    """A signal is ``error-<Sentry issue>`` or ``test-<GitHub check>``."""

    def __init__(
        self,
        app: GitHubApp,
        fixes: Fixes,
        muter: Muter | None,
        state: State,
        now: Callable[[], datetime],
        key_ends: date | None = None,
    ) -> None:
        self._queue = RunQueue("draft", WORKFLOW, MAX_A_DAY, RUN_WITHIN, app, state, now)
        self._app = app
        self._fixes = fixes
        self._muter = muter
        self._state = state
        self._now = now
        self._record = Record(state, now, key_ends)

    def add(self, signal: str) -> None:
        """Ask for a draft. A problem that has one open, or a fix on its way, gets no second."""
        self._record.count("found")
        found = self._queue.read(signal)
        if self._fixes.busy_with(signal):
            return
        self._fixes.came_back(signal)
        if found is None or found.status not in _OPEN or self._too_old(found):
            self._queue.write(signal, "waiting")

    async def poll(self) -> list[Message]:
        """Follow the running draft, or start the next one."""
        try:
            ended = await self._queue.finished()
            if ended is None:
                await self._queue.start_next(lambda entry: {"signal": entry.signal})
                return []
        except Unavailable as error:
            logger.warning("Drafts: %s", error)
            return []
        entry, good = ended
        # A good run posted the draft itself, with its buttons.
        self._queue.write(entry.signal, "ready" if good else "failed", **entry.more)
        if good:
            self._record.count("drafted")
            return await self._approve_alone(entry.signal)
        return [messages.draft_failed(entry.signal, self._app.run_link(entry.more["run"]))]

    async def _approve_alone(self, signal: str) -> list[Message]:
        """Only for a kind the owner switched to auto. The fix still needs their merge."""
        if not self._record.auto(signal):
            return []
        kind = "A server error" if kind_of(signal) == "error" else "A failed test"
        # The bot can't read the posted draft. The run reads the same facts itself.
        reply = await self.approve(signal, f"{kind} found by the factory\nThe draft is in Discord.")
        return [messages.approved_alone(reply.text)]

    def summary(self) -> list[Message]:
        found = self._record.due(self._queue.left_today, self._fixes.left_today)
        return [] if found is None else [found]

    def status(self) -> Reply:
        return Reply(self._record.text(self._queue.left_today, self._fixes.left_today))

    def auto(self, kind: str, on: bool) -> Reply:
        return self._record.switch(kind, on)

    def said(self, message: Message) -> None:
        """Drafts change their state before posting. Only the summary has something to add."""
        self._record.said(message)

    def pause(self) -> Reply:
        self._state.set("paused", self._now().isoformat())
        return Reply("Paused. I won't start anything new. New problems wait in order.")

    def resume(self) -> Reply:
        self._state.clear("paused")
        count = len(self._queue.with_status("waiting")) + self._fixes.waiting
        return Reply(f"Working again. {messages.count(count, 'problem')} waiting.")

    async def approve(self, signal: str, text: str) -> Reply:
        """``text`` is the draft as posted. It becomes the public issue."""
        refusal = self._refusal(signal)
        if refusal:
            return Reply(refusal)
        try:
            reply = await self._fixes.add(signal, text)
        except Unavailable as error:
            return Reply(f"{error} Nothing was started. Please press Approve again.")
        self._queue.write(signal, "approved")
        self._record.count("approved")
        return reply

    def reject(self, signal: str, reason: str) -> Reply:
        refusal = self._refusal(signal)
        if refusal:
            return Reply(refusal)
        self._queue.write(signal, "rejected", reason=" ".join(reason.split())[:500])
        self._record.count("rejected")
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
        self._queue.write(signal, "muted")
        return Reply("Muted, in Sentry too.")

    def _refusal(self, signal: str) -> str | None:
        found = self._queue.read(signal)
        if found is None or found.status == "waiting":
            return "I don't know this draft."
        if found.status in _CLOSED:
            return _CLOSED[found.status]
        if self._too_old(found):
            return "This draft is more than 7 days old, so it has ended."
        return None

    def _too_old(self, found: Entry) -> bool:
        return found.status == "ready" and self._now() - found.at > ANSWER_WITHIN
