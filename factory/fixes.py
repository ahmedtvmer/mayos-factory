"""Fixes the owner approved: an issue, a run, a pull request. Merging stays with the owner."""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Callable
from datetime import datetime, timedelta

from factory import messages
from factory.deploys import Reply
from factory.github import Unavailable
from factory.github_app import GitHubApp
from factory.messages import Message
from factory.rules import verdict
from factory.run_queue import Entry, RunQueue
from factory.state import State

logger = logging.getLogger("factory")

WORKFLOW = "factory-fix.yml"
MAX_A_DAY = 3
# Two rounds of writing, testing and reviewing, each with its own limit on GitHub.
RUN_WITHIN = timedelta(hours=4)
TESTS_WITHIN = timedelta(hours=2)

# The step in fix.yml that ends a run in which Claude changed nothing.
NOTHING_CHANGED = "Claude changed nothing and said why on the issue"

_BUSY = ("waiting", "running", "testing")


def issue_text(signal: str, draft: str, link: str | None) -> tuple[str, str]:
    """The public issue: the draft's own words, which hold nothing private."""
    # An @ would call a stranger on GitHub, and # would point at another issue.
    clean = re.sub(r"\\?([@#])", " ", draft).strip()
    title, _, rest = clean.partition("\n")
    title = title.replace("**", "").replace("\\", "").removeprefix("Draft:").strip()[:150]
    lines = [rest.strip().replace("\n", "\n\n")]
    if link:
        lines.append(f"Private details, for the owner only: {link}")
    lines.append("Found by the software factory and approved by the owner.")
    lines.append(f"<!-- factory-signal: {signal} -->")
    return title or "A problem found by the factory", "\n\n".join(lines)


class Fixes:
    def __init__(
        self,
        app: GitHubApp,
        link: Callable[[str], str],
        state: State,
        now: Callable[[], datetime],
    ) -> None:
        self._queue = RunQueue("fix", WORKFLOW, MAX_A_DAY, RUN_WITHIN, app, state, now)
        self._app = app
        self._link = link
        self._state = state
        self._now = now
        self._lock = asyncio.Lock()

    @property
    def waiting(self) -> int:
        return len(self._queue.with_status("waiting"))

    def busy_with(self, signal: str) -> bool:
        found = self._queue.read(signal)
        return found is not None and found.status in _BUSY

    async def add(self, signal: str, draft: str) -> Reply:
        async with self._lock:
            if self.busy_with(signal):
                return Reply("I'm already working on this one.")
            kind, _, number = signal.partition("-")
            link = self._link(number) if kind == "error" else None
            title, body = issue_text(signal, draft, link)
            # A problem that comes back keeps its issue.
            known = self._state.get(f"issue:{signal}")
            if known is None:
                issue = await self._app.create_issue(title, body, "factory")
                self._state.set(f"issue:{signal}", str(issue))
            else:
                issue = int(known)
                await self._app.reopen_issue(issue, "It happened again. The owner approved a fix.")
            self._queue.write(signal, "waiting", issue=issue)
        used = self._queue.used_today()
        when = "It starts within 5 minutes."
        if self._queue.paused:
            when = "I'm paused, so it waits until /resume."
        elif used >= MAX_A_DAY:
            when = f"Today's {MAX_A_DAY} fixes are used, so it starts tomorrow."
        return Reply(f"Approved: {self._app.link(f'issues/{issue}')}. {when}")

    async def poll(self) -> list[Message]:
        try:
            for entry in self._queue.with_status("testing"):
                if found := await self._tests(entry):
                    return [found]
            ended = await self._queue.finished()
            if ended is not None:
                return [await self._ended(*ended)]
            await self._queue.start_next(
                lambda entry: {"signal": entry.signal, "issue": str(entry.more["issue"])}
            )
        except Unavailable as error:
            logger.warning("Fixes: %s", error)
        return []

    def said(self, message: Message) -> None:
        """Fixes change their state before posting, so there is nothing to add."""

    async def _ended(self, entry: Entry, good: bool) -> Message:
        issue, run = entry.more["issue"], entry.more["run"]
        pull = await self._app.pull_request(f"factory/{issue}-{run}") if good else None
        if pull is not None:
            number, sha = pull
            self._queue.write(entry.signal, "testing", issue=issue, run=run, pull=number, sha=sha)
            return messages.fix_opened(self._app.link(f"pull/{number}"))
        step = "GitHub did not say which run it started"
        if run is not None:
            step = await self._app.failed_step(run)
        return await self._blocked(entry, step, self._app.run_link(run))

    async def _tests(self, entry: Entry) -> Message | None:
        """The whole test suite runs on the pull request, as on every other one."""
        link = self._app.link(f"pull/{entry.more['pull']}")
        state = verdict(await self._app.checks(entry.more["sha"])).state
        if state == "green":
            self._queue.write(entry.signal, "ready", **entry.more)
            return messages.fix_ready(link)
        if state == "red":
            return await self._blocked(entry, "The full tests failed", link)
        if self._now() - entry.at > TESTS_WITHIN:
            return await self._blocked(entry, "The full tests did not finish", link)
        return None

    async def _blocked(self, entry: Entry, reason: str, link: str) -> Message:
        issue = entry.more["issue"]
        await self._app.block_issue(issue, f"The factory stopped: {reason}. {link}")
        self._queue.write(entry.signal, "blocked", **entry.more)
        if reason == NOTHING_CHANGED:
            return messages.fix_not_needed(self._app.link(f"issues/{issue}"))
        return messages.fix_blocked(reason, self._app.link(f"issues/{issue}"), link)
