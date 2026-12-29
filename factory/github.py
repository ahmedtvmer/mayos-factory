"""Reads MAYOS's public repository. Uses no token and never retries: the next poll does."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

import httpx

TIMEOUT_SECONDS = 15
# GitHub cuts a comparison's file list here, so a full list can't be trusted.
MAX_FILES = 300
# MAYOS's tests publish their first failure as a GitHub note with this title.
FIRST_FAILURE = "First failing test"


class Unavailable(Exception):
    """No usable answer. Never contains the answer's text."""


@dataclass(frozen=True)
class Commit:
    sha: str
    title: str


@dataclass(frozen=True)
class Check:
    id: int
    name: str
    status: str
    conclusion: str | None


def checks_of(data: Any) -> list[Check]:
    try:
        runs = [Check(r["id"], r["name"], r["status"], r["conclusion"]) for r in data["check_runs"]]
        complete = data["total_count"] == len(runs)
    except (KeyError, TypeError):
        complete = False
    if not complete:
        raise Unavailable("GitHub's list of checks was incomplete.")
    return runs


async def get_json(client: httpx.AsyncClient, url: str, who: str, **request: Any) -> Any:
    try:
        response = await client.get(url, timeout=TIMEOUT_SECONDS, **request)
        response.raise_for_status()
        return response.json()
    except (httpx.HTTPError, ValueError):
        raise Unavailable(f"{who} gave no usable answer.") from None


async def get_file(client: httpx.AsyncClient, repo: str, commit: str, path: str) -> str:
    """One file of a public repository, as it was in this commit."""
    url = f"https://raw.githubusercontent.com/{repo}/{commit}/{path}"
    try:
        response = await client.get(url, timeout=TIMEOUT_SECONDS)
        response.raise_for_status()
    except httpx.HTTPError:
        raise Unavailable("GitHub gave no usable answer.") from None
    return response.text


class GitHub:
    def __init__(self, client: httpx.AsyncClient, repo: str) -> None:
        self._client = client
        self._repo = repo
        self._base = f"https://api.github.com/repos/{repo}"

    async def _get(self, path: str) -> Any:
        return await get_json(self._client, f"{self._base}/{path}", "GitHub")

    async def master_commits(self) -> list[Commit]:
        """Newest first. Follows first parents, so a merged branch's own commits are left out."""
        data = await self._get("commits?sha=master&per_page=50")
        try:
            by_sha = {c["sha"]: c for c in data}
            commits = []
            sha = data[0]["sha"]
            while sha in by_sha:
                item = by_sha.pop(sha)
                commits.append(Commit(sha, item["commit"]["message"].split("\n")[0]))
                sha = item["parents"][0]["sha"] if item["parents"] else None
            return commits
        except (KeyError, IndexError, TypeError, AttributeError):
            raise Unavailable("GitHub's list of commits was unclear.") from None

    async def checks(self, sha: str) -> list[Check]:
        return checks_of(await self._get(f"commits/{sha}/check-runs?per_page=100"))

    async def first_failure(self, check_id: int) -> str | None:
        """The first test that failed in this check, when it says so."""
        data = await self._get(f"check-runs/{check_id}/annotations")
        try:
            return next((n["message"] for n in data if n["title"] == FIRST_FAILURE), None)
        except (KeyError, TypeError):
            raise Unavailable("GitHub's notes on a check were unclear.") from None

    async def changed_files(self, base: str, head: str) -> list[str] | None:
        """Every path touched, old names included. None when it can't be known."""
        data = await self._get(f"compare/{base}...{head}")
        try:
            files = data["files"]
            if data["status"] != "ahead" or len(files) >= MAX_FILES:
                return None
            names = []
            for file in files:
                names.append(file["filename"])
                if "previous_filename" in file:
                    names.append(file["previous_filename"])
            return names
        except (KeyError, TypeError):
            raise Unavailable("GitHub's comparison was unclear.") from None

    async def ledger_version(self, commit: str) -> int | None:
        """The number of the database's structure in this version. None when it isn't there."""
        text = await get_file(self._client, self._repo, commit, "database/migration_manager.py")
        line = r"^CURRENT_LEDGER_SCHEMA_VERSION\b[^=\n]*= *(\d+)\s*$"
        found = re.search(line, text, re.MULTILINE)
        return int(found[1]) if found else None
