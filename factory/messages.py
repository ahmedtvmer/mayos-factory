"""Every word the bot says."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from factory.github import Commit
from factory.sentry import APP_RELEASE, Issue


@dataclass(frozen=True)
class Message:
    channel: Literal["factory", "deploys"]
    text: str
    deploy_sha: str | None = None
    # What to remember once this is posted, so it is said only once.
    remember: tuple[str, str] | None = None
    # The problem to write a draft about, once this is posted.
    signal: str | None = None


def _version(commit: Commit) -> str:
    return f"`{commit.sha[:8]}` ({commit.title})"


def _code(text: str) -> str:
    """Show text from elsewhere exactly as it is, so it can't format or link anything."""
    return f"`{' '.join(text.replace('`', ' ').split())[:200]}`"


def count(number: int, word: str, many: str | None = None) -> str:
    return f"{number} {word if number == 1 else many or word + 's'}"


def broken(
    commit: Commit, failed: list[str], tests: list[str], remember: str, signal: str | None = None
) -> Message:
    text = f"MAYOS master is broken at {_version(commit)}. Failed: {', '.join(failed)}."
    if tests:
        text += f" First failing test: {', '.join(_code(test) for test in tests)}."
    return Message("factory", text, remember=("master", remember), signal=signal)


def fixed(commit: Commit) -> Message:
    text = f"MAYOS master is fixed at {_version(commit)}."
    return Message("factory", text, remember=("master", "ok"))


def ready(commit: Commit, changes: int | None, pc_reason: str | None) -> Message:
    size = "an unknown number of changes" if changes is None else count(changes, "change")
    text = f"{_version(commit)} passed every test: {size} since production."
    if pc_reason:
        text += f" It must be deployed from the PC, because {pc_reason}."
    sha = None if pc_reason else commit.sha
    return Message("deploys", text, sha, remember=("offered", commit.sha))


def _error(issue: Issue) -> str:
    return _code(issue.title) + (f" in {_code(issue.where)}" if issue.where else "")


def _side(issue: Issue) -> str:
    return "App" if issue.app else "Server"


def _about(issue: Issue, text: str, now: datetime) -> Message:
    remember = (f"error:{issue.id}", now.isoformat())
    return Message("factory", text, remember=remember, signal=f"error-{issue.id}")


def error_repeats(
    issue: Issue, events: int, players: int, release: str | None, link: str, now: datetime
) -> Message:
    text = f"{_side(issue)} error: {_error(issue)}. {count(events, 'time')}"
    if players:
        text += f", {count(players, 'Player')}"
    text += " in the last hour."
    if release:
        text += f" First seen in version {_code(release.removeprefix(APP_RELEASE)[:12])}."
    return _about(issue, f"{text} <{link}>", now)


def error_returned(issue: Issue, link: str, now: datetime) -> Message:
    text = f"{_side(issue)} error came back after it was fixed: {_error(issue)}. <{link}>"
    return _about(issue, text, now)


def sentry_silent() -> Message:
    text = "I can't read Sentry, so I can't see errors. Its token may have ended."
    return Message("factory", text, remember=("sentry", "blind"))


def sentry_back() -> Message:
    return Message("factory", "I can read Sentry again.", remember=("sentry", "ok"))


def fix_opened(link: str) -> Message:
    text = f"The fix is written and the review says merge: <{link}>. The full tests are running."
    return Message("factory", text)


def fix_ready(link: str) -> Message:
    text = f"Ready: <{link}>. Tests passed. Review: merge. Merging is up to you."
    return Message("factory", text)


def fix_blocked(reason: str, issue: str, link: str) -> Message:
    text = f"I couldn't finish a fix. {reason}. Issue: <{issue}>. Details: <{link}>"
    return Message("factory", text)


def fix_not_needed(issue: str) -> Message:
    text = f"Claude read the newest code and changed nothing. Its reason is here: <{issue}>"
    return Message("factory", text)


def rolled_back(link: str, auto_ended: bool) -> Message:
    text = f"A merged fix did not hold: <{link}>."
    if auto_ended:
        text += " I ask you before every fix of this kind again."
    return Message("factory", text)


def approved_alone(answer: str) -> Message:
    return Message("factory", f"Auto is on for this kind, so I didn't wait. {answer}")


def draft_failed(signal: str, link: str) -> Message:
    return Message("factory", f"I couldn't write a draft for `{signal}`. <{link}>")
