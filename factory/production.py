"""Reads which version production runs."""

from __future__ import annotations

import re

import httpx

from factory.github import Unavailable, get_json

_COMMIT = re.compile(r"[0-9a-f]{7,40}(?![0-9a-z])")


async def production_commit(client: httpx.AsyncClient, url: str) -> str:
    data = await get_json(client, url, "Production")
    commit = data.get("commit") if isinstance(data, dict) else None
    # An image tag can carry a suffix after the commit, such as "-2".
    match = _COMMIT.match(commit) if isinstance(commit, str) else None
    if match is None:
        raise Unavailable("Production did not say which version it runs.")
    return match.group()
