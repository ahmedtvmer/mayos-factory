"""Reads which version production runs, and which app version belongs to it."""

from __future__ import annotations

import re

import httpx

from factory.github import TIMEOUT_SECONDS, Unavailable, get_json

_COMMIT = re.compile(r"[0-9a-f]{7,40}(?![0-9a-z])")


async def production_commit(client: httpx.AsyncClient, url: str) -> str:
    data = await get_json(client, url, "Production")
    commit = data.get("commit") if isinstance(data, dict) else None
    # An image tag can carry a suffix after the commit, such as "-2".
    match = _COMMIT.match(commit) if isinstance(commit, str) else None
    if match is None:
        raise Unavailable("Production did not say which version it runs.")
    return match.group()


async def app_build(client: httpx.AsyncClient, repo: str, commit: str) -> int:
    """The app's build number in this version of MAYOS."""
    url = f"https://raw.githubusercontent.com/{repo}/{commit}/mobile/pubspec.yaml"
    try:
        response = await client.get(url, timeout=TIMEOUT_SECONDS)
        response.raise_for_status()
    except httpx.HTTPError:
        raise Unavailable("GitHub gave no usable answer.") from None
    found = re.search(r"^version: [\d.]+\+(\d+)\s*$", response.text, re.MULTILINE)
    if found is None:
        raise Unavailable("The app's version was unclear.")
    return int(found[1])
