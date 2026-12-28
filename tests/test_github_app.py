"""The App proves who it is, asks for little, and starts a run."""

import json
from datetime import UTC, datetime, timedelta

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from factory.github import Unavailable
from factory.github_app import GitHubApp

SECRET = rsa.generate_private_key(public_exponent=65537, key_size=2048)
PEM = SECRET.private_bytes(
    serialization.Encoding.PEM,
    serialization.PrivateFormat.PKCS8,
    serialization.NoEncryption(),
).decode()


class World:
    def __init__(self):
        self.now = datetime.now(UTC)
        self.requests = []
        self.answers = {
            "/repos/o/r/installation": {"id": 5},
            "/app/installations/5/access_tokens": {"token": "short-lived"},
            "/repos/o/r/actions/workflows/w.yml/dispatches": {"workflow_run_id": 77},
        }
        client = httpx.AsyncClient(transport=httpx.MockTransport(self._answer))
        self.app = GitHubApp(client, "o/r", "123", PEM, lambda: self.now)

    def _answer(self, request):
        self.requests.append(request)
        found = self.answers.get(request.url.path)
        return httpx.Response(200, json=found) if found is not None else httpx.Response(404)

    def paths(self):
        return [request.url.path for request in self.requests]


@pytest.fixture
def world():
    return World()


async def test_it_starts_a_run_on_master_with_a_small_short_lived_token(world):
    assert await world.app.start("w.yml", {"signal": "error-1"}) == 77
    home, access, start = world.requests
    proof = home.headers["Authorization"].removeprefix("Bearer ")
    claims = jwt.decode(proof, SECRET.public_key(), algorithms=["RS256"])
    assert claims["iss"] == "123" and claims["exp"] - claims["iat"] <= 600
    asked = {"repositories": ["r"], "permissions": {"actions": "write"}}
    assert json.loads(access.content) == asked
    assert start.headers["Authorization"] == "Bearer short-lived"
    assert json.loads(start.content) == {"ref": "master", "inputs": {"signal": "error-1"}}


async def test_the_token_is_kept_and_renewed_before_it_ends(world):
    await world.app.start("w.yml", {})
    await world.app.start("w.yml", {})
    assert world.paths().count("/app/installations/5/access_tokens") == 1
    world.now += timedelta(minutes=50)
    await world.app.start("w.yml", {})
    assert world.paths().count("/app/installations/5/access_tokens") == 2


@pytest.mark.parametrize(
    ("status", "conclusion", "expected"),
    [
        ("in_progress", None, "running"),
        ("completed", "success", "done"),
        ("completed", "failure", "failed"),
        ("completed", "cancelled", "failed"),
    ],
)
async def test_how_a_run_ended(world, status, conclusion, expected):
    run = {"status": status, "conclusion": conclusion}
    world.answers["/repos/o/r/actions/runs/77"] = run
    assert await world.app.outcome(77) == expected


@pytest.mark.parametrize(
    ("path", "answer"),
    [
        ("/repos/o/r/installation", None),
        ("/repos/o/r/installation", {}),
        ("/app/installations/5/access_tokens", []),
    ],
)
async def test_an_unclear_answer_is_unavailable_and_says_no_secret(world, path, answer):
    world.answers[path] = answer
    with pytest.raises(Unavailable) as caught:
        await world.app.start("w.yml", {})
    assert "short-lived" not in str(caught.value)


async def test_a_start_without_a_run_number_is_told_apart_from_a_failed_one(world):
    world.answers["/repos/o/r/actions/workflows/w.yml/dispatches"] = {}
    assert await world.app.start("w.yml", {}) is None
    assert world.requests[-1].headers["X-GitHub-Api-Version"] == "2026-03-10"


async def test_each_purpose_gets_its_own_small_token(world):
    world.answers["/repos/o/r/issues"] = {"number": 12}
    world.answers["/repos/o/r/pulls"] = [{"number": 13, "head": {"sha": "abc"}}]
    assert await world.app.create_issue("t", "b", "factory") == 12
    assert await world.app.pull_request("factory/12-1") == (13, "abc")
    asked = [json.loads(r.content) for r in world.requests if "access_tokens" in r.url.path]
    assert [a["permissions"] for a in asked] == [
        {"issues": "write"},
        {"actions": "read", "checks": "read", "pull_requests": "read"},
    ]


@pytest.mark.parametrize(
    ("conclusions", "expected"),
    [(["success", "failure"], "step 1"), (["success", None], "took too long")],
)
async def test_the_step_that_stopped_a_run_is_named(world, conclusions, expected):
    steps = [{"name": f"step {i}", "conclusion": c} for i, c in enumerate(conclusions)]
    world.answers["/repos/o/r/actions/runs/77/jobs"] = {"jobs": [{"steps": steps}]}
    assert expected in await world.app.failed_step(77)


@pytest.mark.parametrize(
    ("change", "reviews", "expected"),
    [
        ({}, [{"state": "COMMENTED"}], "good"),
        ({}, [{"state": "CHANGES_REQUESTED"}, {"state": "APPROVED"}], "bad"),
        ({"head": {"sha": "other"}}, [], "bad"),
        ({"merged": False}, [], "bad"),
        ({"merged": False, "state": "open"}, [], "open"),
    ],
)
async def test_a_good_pull_request_was_merged_as_it_was_made(world, change, reviews, expected):
    pull = {"state": "closed", "merged": True, "head": {"sha": "made"}, **change}
    world.answers["/repos/o/r/pulls/7"] = pull
    world.answers["/repos/o/r/pulls/7/reviews"] = reviews
    assert await world.app.pull_result(7, "made") == expected


async def test_reverts_are_found_in_every_form_github_writes(world):
    messages = [
        'Revert "Fix a (#1) (#12)" (#20)',
        "Merge pull request #21 from o/revert-13-fix\n\nRevert \"Fix b\"",
        "Fix the revert button (#14)",
        "Something else (#130)",
    ]
    world.answers["/repos/o/r/commits"] = [{"commit": {"message": text}} for text in messages]
    assert await world.app.reverted({12, 13, 14, 15}) == {12, 13}
