"""Reading which version production runs."""

import httpx
import pytest

from factory.github import Unavailable
from factory.production import app_build, production_commit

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


@pytest.mark.parametrize(("version", "build"), [("0.1.0+16", 16), ("0.1.0", None), ("", None)])
async def test_the_apps_build_comes_from_the_same_version(version, build):
    asked = []

    def answer(request: httpx.Request) -> httpx.Response:
        asked.append(str(request.url))
        return httpx.Response(200, text=f"name: a\nversion: {version}\nx: 1+2\n")

    async with httpx.AsyncClient(transport=httpx.MockTransport(answer)) as web:
        if build is None:
            with pytest.raises(Unavailable):
                await app_build(web, "o/r", "abc1234")
        else:
            assert await app_build(web, "o/r", "abc1234") == build
    assert asked == ["https://raw.githubusercontent.com/o/r/abc1234/mobile/pubspec.yaml"]
