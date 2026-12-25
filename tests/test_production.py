"""Reading which version production runs."""

import httpx
import pytest

from factory.github import Unavailable
from factory.production import production_commit

URL = "https://production.invalid/healthz"


def client(reply) -> httpx.AsyncClient:
    def answer(request: httpx.Request) -> httpx.Response:
        if reply == "timeout":
            raise httpx.ConnectTimeout("detail", request=request)
        return httpx.Response(200, json=reply)

    return httpx.AsyncClient(transport=httpx.MockTransport(answer))


@pytest.mark.parametrize(
    ("tag", "sha"),
    [
        ("dcb7531a67d1", "dcb7531a67d1"),
        ("dcb7531a67d1-2", "dcb7531a67d1"),
        ("dcb7531a67d1-20261225", "dcb7531a67d1"),
        ("a" * 40, "a" * 40),
    ],
)
async def test_production_commit_drops_the_suffix(tag, sha):
    assert await production_commit(client({"commit": tag}), URL) == sha


@pytest.mark.parametrize("reply", [{"commit": "unknown"}, {"commit": "abc"}, {}, [], "timeout"])
async def test_an_unclear_answer_is_unavailable(reply):
    with pytest.raises(Unavailable):
        await production_commit(client(reply), URL)
