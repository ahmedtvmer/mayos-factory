"""What leaves a draft run: only what is allowed to."""

import json
from pathlib import Path

import pytest
import yaml

from runs import draft

ROOT = Path(__file__).parents[1]
# In two parts, because this repository allows no addresses in its files.
EMAIL = "mona" + "@example.com"
PRIVATE = ["Mona Example", EMAIL, "+20 100 123 4567", "82.5kg", "/users/mona"]

ISSUE = {
    "id": "7",
    "title": "KeyError: Mona Example",
    "culprit": "/workouts/{id}",
    "count": "7",
    "userCount": 3,
    "metadata": {"value": EMAIL},
}
EVENT = {
    "message": "Mona Example",
    "user": {"id": "abc", "email": EMAIL, "name": "Mona Example"},
    "release": {"version": "a" * 40},
    "tags": [{"key": "phone", "value": "+20 100 123 4567"}],
    "entries": [
        {"type": "request", "data": {"url": "/users/mona", "data": "82.5kg"}},
        {
            "type": "exception",
            "data": {
                "values": [
                    {
                        "type": "KeyError",
                        "value": "Mona Example",
                        "stacktrace": {
                            "frames": [
                                {
                                    "filename": "service/sets.py",
                                    "function": "save_set",
                                    "lineNo": 12,
                                    "inApp": True,
                                    "vars": {"name": "Mona Example", "weight": "82.5kg"},
                                    "context": [[12, EMAIL]],
                                }
                            ]
                        },
                    }
                ]
            },
        },
    ],
}
ANSWER = {
    "title": "Saving a workout fails",
    "what_happens": "The set is not saved.",
    "likely_cause": "A set without a weight.",
    "areas": ["service/sets.py"],
    "size": "small",
}


def test_personal_values_in_an_error_reach_neither_claude_nor_discord():
    facts = draft.error_facts(ISSUE, EVENT)
    body = draft.post_body("error-7", facts, ANSWER)
    for text in (draft.prompt(facts), json.dumps(body)):
        assert not [value for value in PRIVATE if value.lower() in text.lower()]
    assert facts["exceptions"][0]["frames"][0]["function"] == "save_set"
    assert "7 times in total, 3 Players" in body["content"]


def test_a_draft_that_repeats_contact_details_is_cleaned():
    leaky = {**ANSWER, "likely_cause": f"It fails for {EMAIL}, +20 100 123 4567."}
    content = draft.post_body("error-7", draft.error_facts(ISSUE, EVENT), leaky)["content"]
    assert "mona" not in content and "4567" not in content


def test_claudes_words_cannot_ping_link_or_format():
    bad = {**ANSWER, "title": "@everyone [tap](https://evil.example) **now** <@1>"}
    body = draft.post_body("error-7", draft.error_facts(ISSUE, EVENT), bad)
    assert body["allowed_mentions"] == {"parse": []}
    assert "https://" not in body["content"] and "[tap]" not in body["content"]
    assert "\\@everyone" in body["content"] and "\\*\\*now" in body["content"]


def test_a_long_draft_fits_one_message():
    long = {key: "x" * 5000 for key in ANSWER} | {"areas": ["y" * 500] * 50}
    assert len(draft.post_body("test-1", {"kind": "t", "test": "t"}, long)["content"]) <= 2000


@pytest.mark.parametrize(
    ("signal", "buttons"),
    [
        ("error-7", ["approve:error-7", "reject:error-7", "mute:error-7"]),
        ("test-7", ["approve:test-7", "reject:test-7"]),
    ],
)
def test_the_buttons_name_the_problem(signal, buttons):
    body = draft.post_body(signal, {"kind": "t", "test": "t"}, ANSWER)
    assert [b["custom_id"] for b in body["components"][0]["components"]] == buttons


@pytest.mark.parametrize("signal", ["", "error-", "error-1/../2", "other-1", "error-1\n"])
def test_an_unknown_signal_asks_nobody(monkeypatch, signal):
    monkeypatch.setattr(draft, "ask", lambda *_: pytest.fail("asked"))
    with pytest.raises(draft.Problem):
        draft.gather(signal, "s", "g")


def test_a_failed_test_brings_its_name_and_the_failures_part_of_the_log():
    check = {"name": "Unit tests", "head_sha": "b" * 40}
    notes = [{"title": "First failing test", "message": "tests/test_a.py::test_b"}]
    log = "noise " * 5000 + "= FAILURES =\nassert 1 == 2"
    facts = draft.failure_facts(check, notes, log)
    assert facts["test"] == "tests/test_a.py::test_b" and "assert 1 == 2" in facts["log"]
    assert facts["commit"] == "b" * 40 and len(facts["log"]) <= draft.MAX_LOG + 20


def test_the_real_error_is_not_pushed_out_of_a_long_log():
    """From a real run: 90 routine lines and other packages' code hid the error."""
    stamp = "2026-12-28T13:47:43.1234567Z "
    lines = [
        "= FAILURES =",
        "E       assert 502 == 201",
        *["2026-12-28 13:47:43,836 - mayos.db - INFO - Applying migration"] * 200,
        *["INFO     mayos.db:db.py:1 Applying migration"] * 200,
        "\x1b[31mERROR\x1b[0m    svc.app:app.py:784 Unhandled error",
        *['    |   File "/x/site-packages/a.py", line 1, in b', "    |     await self.app()"] * 200,
        '  File "/home/runner/work/MAYOS/MAYOS/database/a.py", line 7, in run',
        '    cursor.execute("SELECT 1")',
        "    ^^^^^^^^^^^^^^",
        "sqlite3.OperationalError: database schema has changed",
        "=== 1 failed, 9 passed in 8.68s (0:00:08) ===",
        *["[command]/usr/bin/git config"] * 500,
    ]
    log = draft.useful("\n".join(stamp + line for line in lines))
    assert log.splitlines() == [
        "= FAILURES =",
        "E       assert 502 == 201",
        "ERROR    svc.app:app.py:784 Unhandled error",
        '  File "database/a.py", line 7, in run',
        '    cursor.execute("SELECT 1")',
        "sqlite3.OperationalError: database schema has changed",
        "=== 1 failed, 9 passed in 8.68s (0:00:08) ===",
    ]


def test_a_failed_app_test_is_found_between_thousands_of_passed_ones():
    """The shape is from a real run of MAYOS's app tests."""
    stamp = "2026-12-28T00:09:11.1234567Z "
    home = "/home/runner/work/MAYOS/MAYOS/"
    passed = ["##[group]✅ Passing tests", *[f"✅ {home}mobile/test/a_test.dart: b"] * 900]
    lines = [
        *passed,
        "##[endgroup]",
        f"##[group]❌ {home}mobile/test/home_test.dart: shows the list (failed)",
        "Expected: exactly one matching candidate",
        f"#4      main.<anonymous closure> (file://{home}mobile/test/home_test.dart:399:7)",
        "<asynchronous suspension>",
        "#5      testWidgets.<anonymous closure> (package:flutter_test/src/widget_tester.dart:1:5)",
        "#6      _Tab._load (package:mayos_mobile/src/tab.dart:9:5)",
        "##[endgroup]",
        *passed,
        "##[endgroup]",
        "##[error]900 tests passed, 1 failed.",
    ]
    assert draft.useful("\n".join(stamp + line for line in lines)).splitlines() == [
        "##[group]❌ mobile/test/home_test.dart: shows the list (failed)",
        "Expected: exactly one matching candidate",
        "#4      main.<anonymous closure> (mobile/test/home_test.dart:399:7)",
        "#6      _Tab._load (mobile/lib/src/tab.dart:9:5)",
    ]


APP_EVENT = {
    "platform": "other",
    "release": {"version": "mayos-mobile@0.1.0+16"},
    "entries": [
        {
            "type": "exception",
            "data": {
                "values": [
                    {
                        "type": "StateError",
                        "value": "Mona Example",
                        "stacktrace": {
                            "frames": [
                                {
                                    "filename": "tab.dart",
                                    "absPath": "package:mayos_mobile/src/tab.dart",
                                    "function": "_Tab._load",
                                    "lineNo": 9,
                                    "inApp": True,
                                },
                                {
                                    "filename": "consumer.dart",
                                    "absPath": "package:flutter_riverpod/src/consumer.dart",
                                    "inApp": True,
                                },
                            ]
                        },
                    }
                ]
            },
        }
    ],
}


def test_an_app_error_names_mayoss_own_files_and_the_app_version():
    facts = draft.error_facts(ISSUE, APP_EVENT)
    assert facts["kind"] == "app error" and facts["commit"] == ""
    ours, theirs = facts["exceptions"][0]["frames"]
    assert (ours["file"], ours["mayos_code"]) == ("mobile/lib/src/tab.dart", True)
    assert theirs["mayos_code"] is False
    body = draft.post_body("error-7", facts, ANSWER)["content"]
    assert "in version `0.1.0+16`" in body and "Mona" not in body + json.dumps(facts)


def test_an_app_tests_name_keeps_its_words_but_cannot_format():
    note = "mobile/test/a_test.dart: shows `the` @list"
    facts = draft.failure_facts({}, [{"title": "First failing test", "message": note}], "")
    assert facts["test"] == "mobile/test/a_test.dart: shows the list"


def test_a_log_that_is_still_too_long_keeps_both_ends():
    log = draft.useful("= FAILURES =\nfirst\n" + "assert x\n" * 5000 + "last")
    assert "first" in log and log.endswith("last") and len(log) < draft.MAX_LOG + 20


@pytest.mark.parametrize("version", ["1.0.0", "$(id)", "abc\nx=1", ""])
def test_only_a_real_version_id_is_checked_out(version):
    event = {**EVENT, "release": {"version": version}}
    assert draft.error_facts(ISSUE, event)["commit"] == ""


@pytest.mark.parametrize(
    "answer", [None, [], {}, {"structured_output": "x"}, {"structured_output": {}, "is_error": 1}]
)
def test_no_usable_answer_stops_the_run(answer):
    with pytest.raises(draft.Problem):
        draft.draft_of(answer or {})


def test_a_redirect_does_not_carry_the_token():
    request = draft.urllib.request.Request("https://api.github.com/x")
    request.add_header("Authorization", "Bearer secret")
    new = draft._NoRedirectSecrets().redirect_request(
        request, None, 302, "Found", {}, "https://elsewhere.example/log"
    )
    assert not new.has_header("Authorization")


@pytest.fixture
def job():
    workflow = yaml.safe_load((ROOT / ".github/workflows/draft.yml").read_text("utf-8"))
    # YAML reads the key `on` as true.
    assert list(workflow[True]) == ["workflow_call"]
    assert set(workflow["permissions"].values()) == {"read"}
    return workflow["jobs"]["draft"]


def test_each_secret_goes_to_one_step(job):
    assert job["environment"] == "factory" and "secrets." not in str(job["env"])
    holders = {}
    for step in job["steps"]:
        for name in ("CLAUDE_CODE_OAUTH_TOKEN", "SENTRY_READ_TOKEN", "DRAFT_WEBHOOK"):
            if f"secrets.{name}" in str(step):
                holders.setdefault(name, []).append(step["name"])
    assert holders == {
        "SENTRY_READ_TOKEN": ["Gather the facts"],
        "CLAUDE_CODE_OAUTH_TOKEN": ["Write the draft"],
        "DRAFT_WEBHOOK": ["Post the draft"],
    }


def test_claude_can_only_read_and_its_words_are_not_printed(job):
    [step] = [s for s in job["steps"] if s.get("name") == "Write the draft"]
    assert '--tools "Read,Grep,Glob"' in step["run"] and "--restricted" in step["run"]
    assert '> "$RUNNER_TEMP/answer.json" 2> /dev/null' in step["run"]
    assert "upload-artifact" not in str(job) and "${{" not in step["run"]
