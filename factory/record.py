"""What the factory did, and whether its fixes held. It decides when a kind may skip Approve."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import date, datetime

from factory import messages
from factory.deploys import Reply
from factory.messages import Message
from factory.state import State

# A kind is the first word of a signal.
KINDS = {"error": "server and app errors", "test": "failed tests"}
NEEDED = 10
# 9:00 in Cairo in winter, 10:00 in summer.
SUMMARY_HOUR = 7
COUNTED = {
    "found": "problems found",
    "drafted": "drafts",
    "approved": "approved",
    "rejected": "rejected",
    "opened": "pull requests",
    "merged": "merged",
    "blocked": "stopped",
}


def kind_of(signal: str) -> str:
    return signal.partition("-")[0]


class Record:
    """Keeps only what is in ``State``, so every part of the bot can make its own."""

    def __init__(
        self, state: State, now: Callable[[], datetime], key_ends: date | None = None
    ) -> None:
        self._state = state
        self._now = now
        self._key_ends = key_ends
        self._shown: dict[str, int] = {}

    def count(self, what: str) -> None:
        self._state.set(f"count:{what}", str(self._count(what) + 1))

    def _count(self, what: str) -> int:
        return int(self._state.get(f"count:{what}") or 0)

    def _results(self, kind: str) -> dict[str, bool]:
        return json.loads(self._state.get(f"track:{kind}") or "{}")

    def result(self, signal: str, run: object, good: bool) -> bool:
        """Remember how one approved fix ended. True when this switched the kind's auto off.

        A rollback comes later than the merge and replaces that fix's good result.
        """
        kind = kind_of(signal)
        results = self._results(kind)
        results[str(run)] = good
        self._state.set(f"track:{kind}", json.dumps(results))
        was_on = self._state.get(f"auto:{kind}") is not None
        if not good:
            self._state.clear(f"auto:{kind}")
        return was_on and not good

    def in_a_row(self, kind: str) -> int:
        """Good fixes since the last one that was changed, closed, stopped or rolled back."""
        good = 0
        for held in reversed(self._results(kind).values()):
            if not held:
                break
            good += 1
        return good

    def auto(self, signal: str) -> bool:
        kind = kind_of(signal)
        return self._state.get(f"auto:{kind}") is not None and self.in_a_row(kind) >= NEEDED

    def switch(self, kind: str, on: bool) -> Reply:
        name = KINDS[kind]
        if not on:
            self._state.clear(f"auto:{kind}")
            return Reply(f"Off. I ask you before every fix for {name}.")
        good = self.in_a_row(kind)
        if good < NEEDED:
            return Reply(f"Not yet: {good} of {NEEDED} good fixes in a row for {name}.")
        self._state.set(f"auto:{kind}", self._now().isoformat())
        return Reply(
            f"On. Fixes for {name} start without Approve. Merging and deploying stay with you."
        )

    def text(self, drafts_left: int, fixes_left: int) -> str:
        counts = [(words, self._count(what)) for what, words in COUNTED.items()]
        done = ", ".join(f"{words} {number}" for words, number in counts if number)
        lines = [
            f"Since the last summary: {done or 'nothing happened'}.",
            f"Left today: {messages.count(drafts_left, 'draft')}, "
            f"{messages.count(fixes_left, 'fix', 'fixes')}.",
        ]
        for kind, name in KINDS.items():
            state = "on" if self.auto(kind) else "off"
            good = min(self.in_a_row(kind), NEEDED)
            lines.append(f"Good fixes in a row for {name}: {good} of {NEEDED}. Auto is {state}.")
        if self._state.get("paused") is not None:
            lines.append("I'm paused. /resume starts me again.")
        if self._key_ends and (days := (self._key_ends - self._now().date()).days) <= 14:
            when = f"in {messages.count(days, 'day')}" if days > 0 else "now"
            lines.append(f"Claude's key on GitHub ends {when}. Without a new one I can't work.")
        return "\n".join(lines)

    def due(self, drafts_left: int, fixes_left: int) -> Message | None:
        """The daily summary, once a day."""
        now = self._now()
        today = now.date().isoformat()
        if now.hour < SUMMARY_HOUR or self._state.get("summary") == today:
            return None
        self._shown = {what: self._count(what) for what in COUNTED}
        text = f"**Daily summary**\n{self.text(drafts_left, fixes_left)}"
        return Message("factory", text, remember=("summary", today))

    def said(self, message: Message) -> None:
        if message.remember is None:
            return
        self._state.set(*message.remember)
        # What happened while it was being posted belongs to the next one.
        for what, shown in self._shown.items():
            self._state.set(f"count:{what}", str(self._count(what) - shown))
        self._state.backup()
