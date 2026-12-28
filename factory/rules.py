"""Pure decisions about a version: is it tested, and can the server deploy it alone?"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from factory.github import Check

REQUIRED_CHECKS = (
    "Lint",
    "Unit, Concurrency & Telemetry Tests",
    "Production Image Smoke Test",
)
_FAILED = {"failure", "timed_out"}
_FINE = {"success", "skipped", "neutral"}
# GitHub lists the factory's own runs beside MAYOS's tests. They say nothing about the version.
_OWN_RUNS = ("draft / ", "fix / ")

# What the server can't finish without the PC.
_NEEDS_PC = (
    (("mobile/",), "the app changed"),
    (("web_landing/",), "the website changed"),
    (("data/",), "the exercise or food library changed"),
    (("deploy/",), "the deploy files changed"),
    (("database/schema/", "database/migration_manager.py"), "the database changed"),
)


@dataclass(frozen=True)
class Verdict:
    state: Literal["green", "red", "pending"]
    failed: tuple[Check, ...] = ()


def verdict(checks: list[Check]) -> Verdict:
    newest: dict[str, Check] = {}
    for check in sorted(checks, key=lambda c: c.id):
        if not check.name.startswith(_OWN_RUNS):
            newest[check.name] = check
    results = {
        name: check.conclusion if check.status == "completed" else None
        for name, check in newest.items()
    }
    failed = tuple(newest[name] for name in sorted(newest) if results[name] in _FAILED)
    if failed:
        return Verdict("red", failed)
    passed = all(results.get(name) == "success" for name in REQUIRED_CHECKS)
    if passed and all(result in _FINE for result in results.values()):
        return Verdict("green")
    return Verdict("pending")


def needs_pc(files: list[str] | None) -> str | None:
    """Why this release can't be deployed from Discord, or None when it can."""
    if files is None:
        return "I can't list everything that changed"
    reasons = [reason for paths, reason in _NEEDS_PC if any(f.startswith(paths) for f in files)]
    return " and ".join(reasons) or None
