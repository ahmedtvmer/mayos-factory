"""One poll: read the facts, return what to say. Posting is someone else's job."""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from factory import messages
from factory.github import Check, Commit, GitHub, Unavailable
from factory.messages import Message
from factory.rules import LEDGER_UPDATES, Verdict, needs_pc, verdict
from factory.state import State

# With the commit list and the changed files, a poll stays within 4 GitHub requests.
MAX_CHECKED = 2
# Asked once for each failed check, on top of those.
MAX_FAILURES_READ = 4


class Watch:
    def __init__(
        self, github: GitHub, health: Callable[[], Awaitable[str]], state: State
    ) -> None:
        self._github = github
        self._health = health
        self._state = state
        self._first_failures: dict[int, str | None] = {}

    async def poll(self) -> list[Message]:
        """What to say now. Call ``said`` after posting each one, or it comes again."""
        try:
            production = await self._health()
            commits = await self._github.master_commits()
            verdicts = await self._verdicts(commits, production)
            found = [await self._master(verdicts), await self._offer(commits, verdicts, production)]
        except Unavailable:
            return []
        return [message for message in found if message is not None]

    def said(self, message: Message) -> None:
        if message.remember:
            self._state.set(*message.remember)

    async def refusal(self, sha: str) -> str | None:
        """Why this version can't go out right now, read fresh. None when it can."""
        production = await self._health()
        if sha.startswith(production):
            return "Production already runs this version."
        shas = [commit.sha for commit in await self._github.master_commits()]
        if sha not in shas:
            return "This version is not one of master's latest."
        for newer in shas[: shas.index(sha)][:MAX_CHECKED]:
            if verdict(await self._github.checks(newer)).state == "green":
                return "A newer tested version is ready. Use its Deploy button."
        if verdict(await self._github.checks(sha)).state != "green":
            return "This version's tests no longer pass, or are running again."
        reason = await self._needs_pc(production, sha)
        return f"It must be deployed from the PC, because {reason}." if reason else None

    async def production_runs(self, sha: str) -> bool:
        return sha.startswith(await self._health())

    async def _verdicts(
        self, commits: list[Commit], production: str
    ) -> list[tuple[Commit, Verdict]]:
        """The newest commits down to a green one, production's, or the request limit."""
        found = []
        for commit in commits[:MAX_CHECKED]:
            result = verdict(await self._github.checks(commit.sha))
            found.append((commit, result))
            if result.state == "green" or commit.sha.startswith(production):
                break
        return found

    async def _master(self, verdicts: list[tuple[Commit, Verdict]]) -> Message | None:
        """The newest finished version decides whether master is broken.

        While it is, only a problem not said yet is said: another first failing test.
        """
        finished = next(((c, v) for c, v in verdicts if v.state != "pending"), None)
        if finished is None:
            return None
        commit, result = finished
        word, *rest = (self._state.get("master") or "ok").split("\n")
        if result.state == "green":
            return messages.fixed(commit) if word == "broken" else None
        said_at, known = (rest[0], set(rest[1:])) if rest else ("", set())
        names = [check.name for check in result.failed]
        tests = await self._failing_tests(result.failed)
        problems = set(tests or names)
        if problems <= known:
            return None
        remember = "\n".join(["broken", commit.sha, *sorted(known | problems)])
        if said_at == commit.sha:
            # The same version's slower tests failed too. One message is enough.
            self._state.set("master", remember)
            return None
        # Only a failure with a named test says enough for a draft.
        named = next((c.id for c in result.failed if self._first_failures.get(c.id)), None)
        signal = None if named is None else f"test-{named}"
        return messages.broken(commit, names, tests, remember, signal)

    async def _failing_tests(self, failed: tuple[Check, ...]) -> list[str]:
        for check in failed[:MAX_FAILURES_READ]:
            if check.id not in self._first_failures:
                self._first_failures[check.id] = await self._github.first_failure(check.id)
        found = {self._first_failures.get(check.id) for check in failed}
        return sorted(" ".join(test.split()) for test in found if test)

    async def _offer(
        self, commits: list[Commit], verdicts: list[tuple[Commit, Verdict]], production: str
    ) -> Message | None:
        commit = next((c for c, v in verdicts if v.state == "green"), None)
        if commit is None or commit.sha.startswith(production):
            return None
        if self._state.get("offered") == commit.sha:
            return None
        shas = [c.sha for c in commits]
        base = next((i for i, sha in enumerate(shas) if sha.startswith(production)), None)
        changes = None if base is None else base - shas.index(commit.sha)
        return messages.ready(commit, changes, await self._needs_pc(production, commit.sha))

    async def _needs_pc(self, production: str, sha: str) -> str | None:
        files = await self._github.changed_files(production, sha)
        new_ledger = False
        if files and LEDGER_UPDATES in files:
            before = await self._github.ledger_version(production)
            new_ledger = before is None or before != await self._github.ledger_version(sha)
        return needs_pc(files, new_ledger)
