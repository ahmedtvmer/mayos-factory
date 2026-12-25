"""One poll: read the facts, return what to say. Posting is someone else's job."""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from factory import messages
from factory.github import Commit, GitHub, Unavailable
from factory.messages import Message
from factory.rules import Verdict, needs_pc, verdict
from factory.state import State

# With the commit list and the changed files, a poll stays within 4 GitHub requests.
MAX_CHECKED = 2


class Watch:
    def __init__(
        self, github: GitHub, health: Callable[[], Awaitable[str]], state: State
    ) -> None:
        self._github = github
        self._health = health
        self._state = state

    async def poll(self) -> list[Message]:
        """What to say now. Call ``said`` after posting each one, or it comes again."""
        try:
            production = await self._health()
            commits = await self._github.master_commits()
            verdicts = await self._verdicts(commits, production)
            found = [self._master(verdicts), await self._offer(commits, verdicts, production)]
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
        reason = needs_pc(await self._github.changed_files(production, sha))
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

    def _master(self, verdicts: list[tuple[Commit, Verdict]]) -> Message | None:
        """The newest finished version decides whether master is broken."""
        finished = next(((c, v) for c, v in verdicts if v.state != "pending"), None)
        if finished is None:
            return None
        commit, result = finished
        was_broken = self._state.get("master") == "broken"
        if result.state == "red" and not was_broken:
            return messages.broken(commit, result.failed)
        if result.state == "green" and was_broken:
            return messages.fixed(commit)
        return None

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
        files = await self._github.changed_files(production, commit.sha)
        return messages.ready(commit, changes, needs_pc(files))
