"""Starts the factory's runs on MAYOS, as the factory's own GitHub App."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any, Literal

import httpx
import jwt

from factory.github import TIMEOUT_SECONDS, Unavailable

API = "https://api.github.com"
# A token lasts an hour. Asking again early means it never ends mid-request.
RENEW_AFTER = timedelta(minutes=50)

Outcome = Literal["running", "done", "failed"]


class GitHubApp:
    def __init__(
        self,
        client: httpx.AsyncClient,
        repo: str,
        app_id: str,
        key: str,
        now: Callable[[], datetime],
    ) -> None:
        self._client = client
        self._repo = repo
        self._app_id = app_id
        self._key = key
        self._now = now
        self._token: tuple[str, datetime] | None = None

    async def _send(self, method: str, path: str, bearer: str, body: Any = None) -> Any:
        try:
            response = await self._client.request(
                method,
                f"{API}/{path}",
                json=body,
                timeout=TIMEOUT_SECONDS,
                headers={
                    "Authorization": f"Bearer {bearer}",
                    "Accept": "application/vnd.github+json",
                },
            )
            response.raise_for_status()
            return response.json()
        except (httpx.HTTPError, ValueError):
            raise Unavailable("GitHub gave no usable answer.") from None

    async def _access(self) -> str:
        now = self._now()
        if self._token is not None and now - self._token[1] < RENEW_AFTER:
            return self._token[0]
        claims = {
            # GitHub's clock may be a little behind ours.
            "iat": int((now - timedelta(minutes=1)).timestamp()),
            "exp": int((now + timedelta(minutes=8)).timestamp()),
            "iss": self._app_id,
        }
        proof = jwt.encode(claims, self._key, algorithm="RS256")
        try:
            home = await self._send("GET", f"repos/{self._repo}/installation", proof)
            # Less than the App may do: starting runs needs nothing else.
            answer = await self._send(
                "POST",
                f"app/installations/{int(home['id'])}/access_tokens",
                proof,
                {
                    "repositories": [self._repo.partition("/")[2]],
                    "permissions": {"actions": "write"},
                },
            )
            token = str(answer["token"])
        except (KeyError, TypeError, ValueError):
            raise Unavailable("GitHub's answer to the App was unclear.") from None
        self._token = (token, now)
        return token

    async def start(self, workflow: str, inputs: dict[str, str]) -> int:
        """Start a run on master and return its number."""
        answer = await self._send(
            "POST",
            f"repos/{self._repo}/actions/workflows/{workflow}/dispatches",
            await self._access(),
            {"ref": "master", "inputs": inputs},
        )
        try:
            return int(answer["workflow_run_id"])
        except (KeyError, TypeError, ValueError):
            raise Unavailable("GitHub did not say which run it started.") from None

    async def outcome(self, run_id: int) -> Outcome:
        run = await self._send(
            "GET", f"repos/{self._repo}/actions/runs/{run_id}", await self._access()
        )
        try:
            if run["status"] != "completed":
                return "running"
            return "done" if run["conclusion"] == "success" else "failed"
        except (KeyError, TypeError):
            raise Unavailable("GitHub's answer about a run was unclear.") from None
