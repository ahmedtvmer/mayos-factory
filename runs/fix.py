"""The steps of a fix run on GitHub: python runs/fix.py <step>

base|prompt|collect|test|review|verdict|explain|open

Only the standard library. GitHub's logs are public here: print ids, paths and states only.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from runs.draft import Problem, ask, draft_of, gather, plain, scrub  # noqa: E402

GITHUB = "https://api.github.com/repos/ahmedtvmer/MAYOS"
MAX_FILES = 10
MAX_PATCH = 200_000
MAX_DIFF_LINES = 1500
TEST_MINUTES = 15

# A fix never touches these. The owner changes them in a session of their own.
FORBIDDEN = (
    ".github/",
    ".claude/",
    ".git/",
    "deploy/",
    "docs/agents/",
    "data/",
    "database/schema/",
)
# All a fix may touch in the app. Packages, settings and shared test helpers stay as they are.
_APP_CODE = re.compile(r"mobile/lib/(?:\w+/)*\w+\.dart")
_APP_TEST = re.compile(r"mobile/test/(?:\w+/)*\w+_test\.dart")
_SERVER_TEST = re.compile(r"tests/(?:[\w-]+/)*test_\w+\.py")
FORBIDDEN_FILES = {
    "AGENTS.md",
    "CLAUDE.md",
    "GEMINI.md",
    "DECISIONS.md",
    "Dockerfile",
    "database/migration_manager.py",
    # These decide what every test does.
    "tests/conftest.py",
    "tests/first_failure.py",
    "pytest.ini",
    "pyproject.toml",
}
_ORDINARY = {"100644", "100755", "000000"}


def git(*args: str, cwd: Path, **more: object) -> str:
    done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, **more)
    if done.returncode:
        raise Problem(f"git {args[0]} did not work.")
    return done.stdout


def refusal(changes: list[tuple[str, str]], size: int) -> str | None:
    """Why these changes can't become a pull request. ``changes`` holds (file mode, path)."""
    paths = [path for _, path in changes]
    if not paths:
        return "Nothing was changed"
    if len(paths) > MAX_FILES or size > MAX_PATCH:
        return "The fix is too big"
    for mode, path in changes:
        plain_path = path.lower()
        blocked = plain_path in {name.lower() for name in FORBIDDEN_FILES}
        if in_app(plain_path):
            blocked = not (_APP_CODE.fullmatch(path) or _APP_TEST.fullmatch(path))
        if blocked or plain_path.startswith(FORBIDDEN) or plain_path.endswith("/conftest.py"):
            return "The fix needs a file the factory may not touch"
        if mode not in _ORDINARY:
            return "The fix holds something other than ordinary files"
    tests = tests_in(paths)
    code = [path for path in paths if path not in tests]
    if not tests or not {in_app(path) for path in code} <= {in_app(path) for path in tests}:
        return "The fix has no test"
    if not code:
        return "The fix changes only tests"
    return None


def in_app(path: str) -> bool:
    return path.lower().startswith("mobile/")


def tests_in(paths: list[str]) -> list[str]:
    return [path for path in paths if _SERVER_TEST.fullmatch(path) or _APP_TEST.fullmatch(path)]


def staged(repo: Path) -> list[tuple[str, str]]:
    raw = git("diff", "--cached", "--raw", "--no-renames", "-z", cwd=repo).split("\0")
    return [(raw[i].split(" ")[1], raw[i + 1]) for i in range(0, len(raw) - 1, 2)]


def checked(repo: Path) -> str:
    """The staged change as a patch, once it is allowed."""
    patch = git("diff", "--cached", "--binary", "--no-renames", cwd=repo)
    reason = refusal(staged(repo), len(patch))
    if reason:
        raise Problem(f"{reason}.")
    return patch


def apply(repo: Path, patch: Path) -> None:
    git("apply", "--index", "--whitespace=nowarn", str(patch.resolve()), cwd=repo)


def write_prompt(facts: dict, issue: dict, findings: list[str], patch: str) -> str:
    text = _rules("fix_prompt.md") + _block("problem", issue_of(issue)) + _block("facts", facts)
    if findings:
        text += _block("first_try", patch) + _block("what_was_wrong_with_it", findings)
    return text


def review_prompt(facts: dict, issue: dict, patch: str) -> str:
    return (
        _rules("review_prompt.md")
        + _block("problem", issue_of(issue))
        + _block("facts", facts)
        + _block("change", patch)
    )


def issue_of(issue: dict) -> dict:
    return {key: scrub(str(issue.get(key) or ""))[:4000] for key in ("title", "body")}


def _rules(name: str) -> str:
    return Path(__file__).with_name(name).read_text("utf-8")


def _block(name: str, content: object) -> str:
    text = content if isinstance(content, str) else json.dumps(content, indent=1)
    return f"\n<{name}>\n{text}\n</{name}>\n"


def tests_pass(repo: Path, tests: list[str], app: bool) -> bool:
    """One side's tests: the app's or the server's."""
    command = [sys.executable, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider", *tests]
    if app:
        command = [str(Path(__file__).with_name("bin") / "app-test"), *tests]
        # Flutter keeps compiled code here.
        shutil.rmtree(repo / "mobile/build", ignore_errors=True)
    # A kept compiled copy could stand in for the code that was just put back.
    env = {**os.environ, "SKIP_LLM_LOAD": "true", "PYTHONDONTWRITEBYTECODE": "1"}
    try:
        done = subprocess.run(
            command, cwd=repo, env=env, capture_output=True, timeout=TEST_MINUTES * 60
        )
    except subprocess.TimeoutExpired:
        return False
    return done.returncode == 0


def proof(repo: Path) -> list[str]:
    """The fix's own tests must pass with it and fail without it."""
    paths = [path for _, path in staged(repo)]
    tests = tests_in(paths)
    code = [path for path in paths if path not in tests]
    sides = {app: [test for test in tests if in_app(test) == app] for app in map(in_app, tests)}
    if not all(tests_pass(repo, own, app) for app, own in sides.items()):
        return ["P1: The change's own tests do not pass."]
    git("restore", "--source=HEAD", "--staged", "--worktree", "--", *code, cwd=repo)
    if any(tests_pass(repo, sides[app], app) for app in {in_app(path) for path in code}):
        return ["P1: The new test also passes without the fix, so it does not show the problem."]
    return []


def review_result(answer: dict) -> tuple[str, list[str]]:
    findings = [
        f"{item['grade']}: {plain(item.get('text'), 600)}"
        for item in answer.get("findings") or []
        if isinstance(item, dict) and item.get("grade") in ("P1", "P2", "P3")
    ]
    blocking = any(finding.startswith(("P1", "P2")) for finding in findings)
    good = answer.get("verdict") == "merge" and not blocking
    return ("merge" if good else "fix first"), findings


def pull_body(issue: str, summary: dict, findings: list[str]) -> str:
    notes = "\n".join(f"- {finding}" for finding in findings) or "- Nothing left to fix"
    return (
        f"Closes #{issue}\n\n{plain(summary.get('summary'), 1500)}\n\n"
        "The new test fails without this change and passes with it. A second Claude run, "
        f"which did not see the first one's work, reviewed it.\n\n**Review: merge**\n{notes}\n\n"
        "Written by the software factory after the owner approved the draft. "
        "It can't merge its own work.\n\n"
        "🤖 Generated with [Claude Code](https://claude.com/claude-code)\n"
    )


def open_pull(repo: Path, folder: Path, issue: str, branch: str) -> None:
    summary = json.loads((folder / "summary.json").read_text("utf-8"))
    findings = json.loads((folder / "findings.json").read_text("utf-8"))
    apply(repo, folder / "fix.patch")
    checked(repo)
    words = " ".join(re.sub(r"[@#`\\]", " ", str(summary.get("title") or "A fix")).split())
    title = f"{scrub(words)[:100]} (#{issue})"
    bot = "mayos-factory[bot]"
    who = ["-c", f"user.name={bot}", "-c", f"user.email={bot}" + "@users.noreply.github.com"]
    git("checkout", "--quiet", "-b", branch, cwd=repo)
    note = "Co-Authored-By: Claude Opus 5.6 <noreply" + "@anthropic.com>"
    git(*who, "commit", "--quiet", "-m", f"{title}\n\n{note}", cwd=repo)
    git("push", "--quiet", "origin", branch, cwd=repo)
    done = subprocess.run(
        ["gh", "pr", "create", "--base", "master", "--head", branch, "--label", "factory"]
        + ["--title", title, "--body", pull_body(issue, summary, findings)],
        cwd=repo,
        capture_output=True,
    )
    if done.returncode:
        raise Problem("GitHub did not open the pull request.")


def explain(folder: Path, issue: str) -> None:
    """Claude may find that nothing needs a fix. The owner should read why."""
    summary = json.loads((folder / "summary.json").read_text("utf-8"))
    words = plain(summary.get("summary"), 1500) or "It gave no reason."
    text = f"Claude read the newest code and changed nothing. Its reason: {words}"
    done = subprocess.run(
        ["gh", "issue", "comment", issue, "--repo", "ahmedtvmer/MAYOS", "--body", text],
        capture_output=True,
    )
    if done.returncode:
        raise Problem("GitHub did not take the comment.")


def base_of(signal: str, master: str, read: Callable[[str], Any]) -> str:
    """The version a fix starts from: master, or a practice branch of MAYOS itself.

    Someone else's copy of MAYOS can have a branch with such a name too, so the branch
    must exist in MAYOS and still hold the version whose test failed.
    """
    kind, _, number = signal.partition("-")
    if kind != "test" or not number.isdecimal():
        return master
    check = read(f"check-runs/{number}")
    branch = str(read(f"check-suites/{int(check['check_suite']['id'])}").get("head_branch") or "")
    if not re.fullmatch(r"practice/[a-z0-9-]{1,40}", branch):
        return master
    commit = str(read(f"git/ref/heads/{branch}")["object"]["sha"])
    if commit != check["head_sha"] or not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise Problem("The practice branch has moved on.")
    return commit


def main(step: str) -> None:
    here, folder = Path("mayos"), Path("fix")
    folder.mkdir(exist_ok=True)
    temp = Path(os.environ["RUNNER_TEMP"])
    issue = os.environ["ISSUE"]
    if not re.fullmatch(r"[0-9]{1,9}", issue):
        raise Problem("The issue number is not a number.")

    def saved(name: str, otherwise: str) -> str:
        path = folder / name
        return path.read_text("utf-8") if path.is_file() else otherwise

    if step == "base":
        token = os.environ["GITHUB_TOKEN"]
        commit = base_of(
            os.environ["SIGNAL"],
            os.environ["GITHUB_SHA"],
            lambda path: json.loads(ask(f"{GITHUB}/{path}", token, "GitHub")),
        )
        _output("commit", commit)
    elif step in ("prompt", "review"):
        github = os.environ["GITHUB_TOKEN"]
        facts = gather(os.environ["SIGNAL"], os.environ["SENTRY_READ_TOKEN"], github)
        about = json.loads(ask(f"{GITHUB}/issues/{issue}", github, "GitHub"))
        patch = saved("fix.patch", "")
        if step == "prompt":
            text = write_prompt(facts, about, json.loads(saved("findings.json", "[]")), patch)
        else:
            text = review_prompt(facts, about, patch)
        (temp / "prompt.txt").write_text(text, "utf-8")
    elif step == "collect":
        git("add", "--all", cwd=here)
        summary = draft_of(json.loads((temp / "answer.json").read_text("utf-8")))
        kept = {key: scrub(str(summary.get(key) or "")) for key in ("title", "summary")}
        (folder / "summary.json").write_text(json.dumps(kept), "utf-8")
        changed = bool(staged(here))
        if changed:
            (folder / "fix.patch").write_text(checked(here), "utf-8", newline="\n")
        _output("changed", "true" if changed else "false")
    elif step == "test":
        apply(here, folder / "fix.patch")
        checked(here)
        findings = proof(here)
        (folder / "findings.json").write_text(json.dumps(findings), "utf-8")
        _output("passed", "false" if findings else "true")
    elif step == "verdict":
        answer = draft_of(json.loads((temp / "answer.json").read_text("utf-8")))
        verdict, findings = review_result(answer)
        (folder / "findings.json").write_text(json.dumps(findings), "utf-8")
        _output("verdict", verdict)
    elif step == "explain":
        explain(folder, issue)
    elif step == "open":
        open_pull(here, folder, issue, f"factory/{issue}-{os.environ['GITHUB_RUN_ID']}")
    else:
        raise Problem("I don't know this step.")
    print(f"{step}: done")


def _output(name: str, value: str) -> None:
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
        output.write(f"{name}={value}\n")
    print(f"{name}: {value}")


if __name__ == "__main__":
    try:
        main(sys.argv[1])
    except Problem as problem:
        sys.exit(f"Stopped: {problem}")
    except Exception as error:  # a traceback could show content in a public log
        sys.exit(f"Stopped: {type(error).__name__}")
