"""Which errors are worth a message: those that repeat, and those that come back."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta

from factory import messages
from factory.github import Unavailable
from factory.messages import Message
from factory.sentry import Event, Issue, Sentry
from factory.state import State

WINDOW = timedelta(hours=1)
ENOUGH_EVENTS = 3
ENOUGH_PLAYERS = 2
# An error that comes back is still found after the bot was off for a while.
LOOK_BACK = timedelta(hours=24)
BLIND_AFTER = timedelta(hours=1)
# A bad release can break many things at once. The rest follow in the next polls.
MAX_AT_ONCE = 5


def repeats(events: list[Event]) -> bool:
    return len(events) >= ENOUGH_EVENTS or players(events) >= ENOUGH_PLAYERS


def players(events: list[Event]) -> int:
    return len({event.player for event in events if event.player})


class Errors:
    """Remembers under ``error:<id>`` when an error was last said, so it is said once."""

    def __init__(
        self,
        sentries: tuple[Sentry, ...],
        state: State,
        now: Callable[[], datetime],
        newest_build: Callable[[], Awaitable[int]],
    ) -> None:
        self._sentries = sentries
        self._newest_build = newest_build
        self._state = state
        self._now = now

    async def poll(self) -> list[Message]:
        """What to say now. Call ``said`` after posting each one, or it comes again."""
        now = self._now()
        if self._state.get("errors since") is None:
            self._state.set("errors since", now.isoformat())
        try:
            found = await self._find(now)
        except Unavailable:
            return self._no_answer(now)
        self._state.clear("sentry silent since")
        if self._state.get("sentry") == "blind":
            found.insert(0, messages.sentry_back())
        return found

    def said(self, message: Message) -> None:
        if message.remember:
            self._state.set(*message.remember)

    async def _find(self, now: datetime) -> list[Message]:
        found: list[Message] = []
        for sentry in self._sentries:
            for issue in await sentry.issues(now - LOOK_BACK):
                message = await self._judge(sentry, issue, now)
                if message is not None:
                    found.append(message)
                if len(found) == MAX_AT_ONCE:
                    return found
        return found

    async def _events(
        self, sentry: Sentry, issue: Issue, since: datetime, now: datetime
    ) -> list[Event]:
        """Without old app versions: what only those report may be fixed already."""
        events = await sentry.events(issue.id, since, now)
        if not (issue.app and events):
            return events
        try:
            newest = await self._newest_build()
        except Unavailable:
            return events
        return [event for event in events if event.build is None or event.build >= newest]

    async def _judge(self, sentry: Sentry, issue: Issue, now: datetime) -> Message | None:
        said = self._state.get(f"error:{issue.id}")
        link = sentry.link(issue.id)
        if issue.regressed:
            returned = (await sentry.details(issue.id)).regressed_at
            known = datetime.fromisoformat(said or self._state.get("errors since"))
            if returned is not None and returned > known:
                # An old app version can report here too, and that is not a server error.
                if not await self._events(sentry, issue, now - LOOK_BACK, now):
                    return None
                return messages.error_returned(issue, link, now)
        if said is not None or issue.last_seen < now - WINDOW:
            return None
        events = await self._events(sentry, issue, now - WINDOW, now)
        if not repeats(events):
            return None
        release = (await sentry.details(issue.id)).first_release
        return messages.error_repeats(issue, len(events), players(events), release, link, now)

    def _no_answer(self, now: datetime) -> list[Message]:
        """Silence must not look like "no errors"."""
        since = self._state.get("sentry silent since")
        if since is None:
            self._state.set("sentry silent since", now.isoformat())
        elif (
            now - datetime.fromisoformat(since) >= BLIND_AFTER
            and self._state.get("sentry") != "blind"
        ):
            return [messages.sentry_silent()]
        return []
