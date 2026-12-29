"""The steps of a draft run on GitHub: python runs/draft.py facts|post

Only the standard library, so no other code runs next to the tokens. GitHub's logs are
public here: print ids and states, never an error's content or Claude's words.
"""

from __future__ import annotations

import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

SENTRY = "https://de.sentry.io/api/0/organizations/mayos/issues"
GITHUB = "https://api.github.com/repos/ahmedtvmer/MAYOS"
FIRST_FAILURE = "First failing test"
MAX_FRAMES = 40
MAX_LOG = 8000

_SIGNAL = re.compile(r"(error|test)-([0-9]{1,20})")
_COMMIT = re.compile(r"[0-9a-f]{7,40}")
_NAME = re.compile(r"[^\w./<>{}:\[\]-]")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_TIME = re.compile(r"^\d{4}-\d\d-\d\dT[\d:.]+Z ")
_COLOUR = re.compile(r"\x1b\[[0-9;]*m")
_FRAME = re.compile(r'File "([^"]+)", line \d+')
_NOT_MAYOS = re.compile(r"site-packages|hostedtoolcache|/lib/python")
_RAISED = re.compile(r"[\w.]*(?:Error|Exception|Group|Warning)\b")
_ROUTINE = re.compile(r" - (?:INFO|DEBUG) - |^(?:INFO|DEBUG) ")
_MARKS = re.compile(r"[\s|]*[\^~]+[\s^~]*")
_REPORT_ENDS = re.compile(r"=+ .*\b(?:failed|error)s?\b.* in [\d.]+s\b")
_HOME = "/home/runner/work/MAYOS/MAYOS/"
_APP_RELEASE = re.compile(r"mayos-mobile@(\d+\.\d+\.\d+\+\d+)")
_APP_PACKAGE = "package:mayos_mobile/"
_APP_FAILURE = re.compile(r"##\[group\]❌.*?(?=##\[endgroup\]|\Z)", re.DOTALL)
_TEST_NAME = re.compile(r"[^\w ./<>{}:\[\]-]")
_LONG_NUMBER = re.compile(r"\+?\d(?:[ .-]?\d){7,}")


class Problem(Exception):
    """Stops the run. Its text is safe to print."""


class _NoRedirectSecrets(urllib.request.HTTPRedirectHandler):
    """GitHub sends logs from another host, which must not get our token."""

    def redirect_request(self, *args: Any) -> urllib.request.Request | None:
        new = super().redirect_request(*args)
        if new is not None:
            new.remove_header("Authorization")
        return new


def ask(url: str, token: str, who: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "mayos-factory"})
    request.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.build_opener(_NoRedirectSecrets).open(request, timeout=20) as answer:
            return answer.read()
    except urllib.error.HTTPError as error:
        raise Problem(f"{who} said {error.code}.") from None
    except OSError:
        raise Problem(f"{who} did not answer.") from None


def name(value: object) -> str:
    """A file, function or route name, with anything else taken out."""
    return _NAME.sub("", str(value or ""))[:200]


def scrub(text: str) -> str:
    """The last net under everything that leaves the run."""
    text = _EMAIL.sub("[removed]", text)
    return _LONG_NUMBER.sub("[removed]", text)


def error_facts(issue: dict, event: dict) -> dict:
    """Only what is listed here goes on. Messages, values and requests never do."""
    app = str(event.get("platform") or "python") != "python"
    exceptions = []
    for entry in event.get("entries") or []:
        if entry.get("type") != "exception":
            continue
        for value in (entry.get("data") or {}).get("values") or []:
            frames = ((value.get("stacktrace") or {}).get("frames") or [])[-MAX_FRAMES:]
            exceptions.append(
                {
                    "type": name(value.get("type")),
                    "frames": [
                        {
                            "file": file_of(frame, app),
                            "function": name(frame.get("function")),
                            "line": int(frame.get("lineNo") or 0),
                            "mayos_code": is_ours(frame, app),
                        }
                        for frame in frames
                    ],
                }
            )
    release = str((event.get("release") or {}).get("version") or "")
    version = _APP_RELEASE.fullmatch(release)
    return {
        "kind": "app error" if app else "server error",
        "where": name(issue.get("culprit")),
        "times": int(issue.get("count") or 0),
        "players": int(issue.get("userCount") or 0),
        "commit": release if _COMMIT.fullmatch(release) else "",
        **({"app_version": version[1]} if version else {}),
        "exceptions": exceptions,
    }


def is_ours(frame: dict, app: bool) -> bool:
    # Sentry counts the app's packages as its own code.
    ours = str(frame.get("absPath") or "").startswith(_APP_PACKAGE)
    return ours if app else bool(frame.get("inApp"))


def file_of(frame: dict, app: bool) -> str:
    """Dart names only the file. Its package path says where that file is."""
    path = str((app and frame.get("absPath")) or frame.get("filename") or "")
    return name(path.replace(_APP_PACKAGE, "mobile/lib/", 1))


def useful(log: str) -> str:
    """A test log's failures, short enough for Claude."""
    text = app_failures(log) or server_failures(log)
    if len(text) <= MAX_LOG:
        return text
    half = MAX_LOG // 2
    return f"{text[:half]}\n[...]\n{text[-half:]}"


def app_failures(log: str) -> str:
    """Flutter puts each failed test in a group of its own, between thousands of passed ones."""
    plain_log = "\n".join(_COLOUR.sub("", _TIME.sub("", line)) for line in log.splitlines())
    text = "\n".join(_APP_FAILURE.findall(plain_log)).replace(f"file://{_HOME}", "")
    text = text.replace(_APP_PACKAGE, "mobile/lib/")
    lines = (line.rstrip() for line in text.replace(_HOME, "").splitlines())
    return "\n".join(
        line for line in lines if line != "<asynchronous suspension>" and "(package:" not in line
    )


def server_failures(log: str) -> str:
    """Without routine messages and other packages' code.

    Those two can fill thousands of lines and push the real error out.
    """
    kept: list[str] = []
    seen: set[str] = set()
    skipping = False
    for raw in log[max(log.find("= FAILURES ="), 0) :].splitlines():
        line = _COLOUR.sub("", _TIME.sub("", raw)).rstrip()
        # Python's own nested errors draw a frame of | and + in front of each line.
        inner = line.lstrip(" |+-")
        frame = _FRAME.match(inner)
        if frame:
            skipping = bool(_NOT_MAYOS.search(frame[1])) or inner in seen
            seen.add(inner)
        elif skipping and re.match(r"[\s|]{4,}\S", line) and not _RAISED.match(inner):
            continue
        else:
            skipping = False
        if not (skipping or _ROUTINE.search(line) or _MARKS.fullmatch(line)):
            kept.append(line.replace(_HOME, ""))
        if _REPORT_ENDS.match(line):
            break
    return "\n".join(kept)


def failure_facts(check: dict, notes: list, log: str) -> dict:
    """The log's part around the failures. MAYOS's tests hold no Player data."""
    test = next((n["message"] for n in notes if n.get("title") == FIRST_FAILURE), "")
    commit = str(check.get("head_sha") or "")
    return {
        "kind": "failed test",
        "test": _TEST_NAME.sub("", test)[:200],
        "check": " ".join(str(check.get("name") or "").split())[:100],
        "commit": commit if _COMMIT.fullmatch(commit) else "",
        "log": scrub(useful(log)),
    }


def gather(signal: str, sentry_token: str, github_token: str) -> dict:
    found = _SIGNAL.fullmatch(signal)
    if found is None:
        raise Problem("The signal is not one I know.")
    kind, number = found.groups()
    if kind == "error":
        issue = json.loads(ask(f"{SENTRY}/{number}/", sentry_token, "Sentry"))
        # The bot asks only about production by itself. The owner may ask about staging too.
        latest = f"{SENTRY}/{number}/events/latest/"
        return error_facts(issue, json.loads(ask(latest, sentry_token, "Sentry")))
    check = json.loads(ask(f"{GITHUB}/check-runs/{number}", github_token, "GitHub"))
    notes = json.loads(ask(f"{GITHUB}/check-runs/{number}/annotations", github_token, "GitHub"))
    log = ask(f"{GITHUB}/actions/jobs/{number}/logs", github_token, "GitHub")
    return failure_facts(check, notes, log.decode("utf-8", "replace"))


def prompt(facts: dict) -> str:
    rules = Path(__file__).with_name("draft_prompt.md").read_text("utf-8")
    return f"{rules}\n<facts>\n{json.dumps(facts, indent=1)}\n</facts>\n"


def plain(value: object, limit: int) -> str:
    """Claude's words as plain text: they can't link, ping or format anything."""
    text = " ".join(scrub(str(value or "")).split())
    text = re.sub(r"https?://", "", text)
    text = re.sub(r"([\\*_~|`<>\[\]@#])", r"\\\1", text)
    return text if len(text) <= limit else text[: limit - 1].rstrip("\\") + "…"


def how_often(facts: dict) -> str:
    if facts["kind"] not in ("server error", "app error"):
        return f"First failing test: `{facts['test']}`" if facts["test"] else "A test failed"
    text = f"{facts['times']} times in total"
    if facts["players"]:
        text += f", {facts['players']} Player{'' if facts['players'] == 1 else 's'}"
    version = facts["commit"][:8] or facts.get("app_version")
    return text + (f", in version `{version}`" if version else "")


def draft_of(answer: Any) -> dict:
    """The structured part of what Claude's command printed."""
    result = answer[-1] if isinstance(answer, list) else answer
    draft = result.get("structured_output") if isinstance(result, dict) else None
    if not isinstance(draft, dict) or result.get("is_error"):
        raise Problem("Claude gave no usable draft.")
    return draft


def post_body(signal: str, facts: dict, draft: dict) -> dict:
    areas = ", ".join(plain(area, 80) for area in (draft.get("areas") or [])[:6])
    lines = [
        f"**Draft: {plain(draft.get('title'), 150)}**",
        how_often(facts),
        f"What happens: {plain(draft.get('what_happens'), 400)}",
        f"Likely cause: {plain(draft.get('likely_cause'), 500)}",
        f"Where: {areas or 'not clear'}",
        f"Size: {plain(draft.get('size'), 20)}",
    ]
    buttons = [
        {"type": 2, "style": 3, "label": "Approve", "custom_id": f"approve:{signal}"},
        {"type": 2, "style": 4, "label": "Reject", "custom_id": f"reject:{signal}"},
    ]
    if signal.startswith("error-"):
        buttons.append({"type": 2, "style": 2, "label": "Mute", "custom_id": f"mute:{signal}"})
    return {
        "content": "\n".join(lines)[:2000],
        "allowed_mentions": {"parse": []},
        "components": [{"type": 1, "components": buttons}],
    }


def post(webhook: str, body: dict) -> None:
    request = urllib.request.Request(
        f"{webhook}?wait=true&with_components=true",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "User-Agent": "mayos-factory"},
    )
    try:
        with urllib.request.urlopen(request, timeout=20):
            pass
    except urllib.error.HTTPError as error:
        raise Problem(f"Discord said {error.code}.") from None
    except (OSError, ValueError):
        raise Problem("Discord did not answer.") from None


def main(step: str, folder: Path) -> None:
    signal = os.environ["SIGNAL"]
    if step == "facts":
        facts = gather(signal, os.environ["SENTRY_READ_TOKEN"], os.environ["GITHUB_TOKEN"])
        (folder / "facts.json").write_text(json.dumps(facts), "utf-8")
        (folder / "prompt.txt").write_text(prompt(facts), "utf-8")
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
            output.write(f"commit={facts['commit']}\n")
    elif step == "post":
        facts = json.loads((folder / "facts.json").read_text("utf-8"))
        draft = draft_of(json.loads((folder / "answer.json").read_text("utf-8")))
        post(os.environ["DRAFT_WEBHOOK"], post_body(signal, facts, draft))
    else:
        raise Problem("The step must be facts or post.")
    print(f"{step}: done")


if __name__ == "__main__":
    try:
        main(sys.argv[1], Path(os.environ["RUNNER_TEMP"]))
    except Problem as problem:
        sys.exit(f"Stopped: {problem}")
    except Exception as error:  # a traceback could show content in a public log
        sys.exit(f"Stopped: {type(error).__name__}")
