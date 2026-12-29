"""Stand-ins for GitHub and production. Nothing here touches the network."""

from __future__ import annotations

from factory.github import Check, Commit, Unavailable
from factory.rules import REQUIRED_CHECKS

PROD, OLD, NEW = "a" * 40, "b" * 40, "c" * 40


def green() -> list[Check]:
    return [Check(i, name, "completed", "success") for i, name in enumerate(REQUIRED_CHECKS, 1)]


def red(name: str = "Lint", check_id: int = 99) -> list[Check]:
    return [*green(), Check(check_id, name, "completed", "failure")]


def pending() -> list[Check]:
    return [*green(), Check(99, "Mobile Tests", "in_progress", None)]


class FakeGitHub:
    """Master is OLD on top of PROD unless a test says otherwise."""

    def __init__(self) -> None:
        self.commits = [Commit(OLD, "Fix"), Commit(PROD, "Before")]
        self.checks_by_sha = {OLD: green(), PROD: green(), NEW: green()}
        self.first_failures: dict[int, str] = {}
        self.files: list[str] | None = ["service/chat.py"]
        self.ledger: dict[str, int | None] = {}
        self.down = False
        self.requests = 0

    def _asked(self) -> None:
        self.requests += 1
        if self.down:
            raise Unavailable("GitHub did not answer.")

    async def master_commits(self) -> list[Commit]:
        self._asked()
        return list(self.commits)

    async def checks(self, sha: str) -> list[Check]:
        self._asked()
        return self.checks_by_sha[sha]

    async def first_failure(self, check_id: int) -> str | None:
        self._asked()
        return self.first_failures.get(check_id)

    async def changed_files(self, base: str, head: str) -> list[str] | None:
        self._asked()
        return self.files

    async def ledger_version(self, commit: str) -> int | None:
        self._asked()
        return self.ledger[commit]

    def push(self, sha: str, checks: list[Check]) -> None:
        self.commits.insert(0, Commit(sha, "New"))
        self.checks_by_sha[sha] = checks


class FakeHealth:
    def __init__(self, sha: str = PROD) -> None:
        self.sha = sha[:12]
        self.down = False

    async def __call__(self) -> str:
        if self.down:
            raise Unavailable("Production did not answer.")
        return self.sha
