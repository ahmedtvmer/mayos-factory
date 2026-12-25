"""Every word the bot says."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from factory.github import Commit


@dataclass(frozen=True)
class Message:
    channel: Literal["factory", "deploys"]
    text: str
    deploy_sha: str | None = None
    # What to remember once this is posted, so it is said only once.
    remember: tuple[str, str] | None = None


def _version(commit: Commit) -> str:
    return f"`{commit.sha[:8]}` ({commit.title})"


def broken(commit: Commit, failed: tuple[str, ...]) -> Message:
    text = f"MAYOS master is broken at {_version(commit)}. Failed: {', '.join(failed)}."
    return Message("factory", text, remember=("master", "broken"))


def fixed(commit: Commit) -> Message:
    text = f"MAYOS master is fixed at {_version(commit)}."
    return Message("factory", text, remember=("master", "ok"))


def ready(commit: Commit, changes: int | None, pc_reason: str | None) -> Message:
    if changes is None:
        size = "an unknown number of changes"
    else:
        size = f"{changes} change{'' if changes == 1 else 's'}"
    text = f"{_version(commit)} passed every test: {size} since production."
    if pc_reason:
        text += f" It must be deployed from the PC, because {pc_reason}."
    sha = None if pc_reason else commit.sha
    return Message("deploys", text, sha, remember=("offered", commit.sha))
