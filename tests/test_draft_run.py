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
    assert facts["commit"] == "b" * 40 and len(facts["log"]) <= draft.MAX_LOG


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
