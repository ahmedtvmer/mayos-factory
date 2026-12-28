"""Starts the factory's runs on MAYOS, as the factory's own GitHub App."""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any, Literal

import httpx
import jwt

from factory.github import TIMEOUT_SECONDS, Check, Unavailable, checks_of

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
        self._tokens: dict[str, tuple[str, datetime]] = {}

    def link(self, path: str) -> str:
        return f"https://github.com/{self._repo}/{path}"

    def run_link(self, run_id: int | None) -> str:
        return self.link("actions" if run_id is None else f"actions/runs/{run_id}")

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
                    # Older versions don't say which run they started.
                    "X-GitHub-Api-Version": "2026-03-10",
                },
            )
            response.raise_for_status()
            return response.json() if response.content else {}
        except (httpx.HTTPError, ValueError):
            raise Unavailable("GitHub gave no usable answer.") from None

    async def _access(self, **permissions: str) -> str:
        """A token for exactly this. The App itself may do more."""
        now = self._now()
        purpose = str(sorted(permissions.items()))
        if purpose in self._tokens and now - self._tokens[purpose][1] < RENEW_AFTER:
            return self._tokens[purpose][0]
        claims = {
            # GitHub's clock may be a little behind ours.
            "iat": int((now - timedelta(minutes=1)).timestamp()),
            "exp": int((now + timedelta(minutes=8)).timestamp()),
            "iss": self._app_id,
        }
        proof = jwt.encode(claims, self._key, algorithm="RS256")
        try:
            home = await self._send("GET", f"repos/{self._repo}/installation", proof)
            answer = await self._send(
                "POST",
                f"app/installations/{int(home['id'])}/access_tokens",
                proof,
                {
                    "repositories": [self._repo.partition("/")[2]],
                    "permissions": permissions,
                },
            )
            token = str(answer["token"])
        except (KeyError, TypeError, ValueError):
            raise Unavailable("GitHub's answer to the App was unclear.") from None
        self._tokens[purpose] = (token, now)
        return token

    async def start(self, workflow: str, inputs: dict[str, str]) -> int | None:
        """Start a run on master and return its number, or None when GitHub doesn't tell it.

        The run did start then, so the caller must not try again.
        """
        answer = await self._send(
            "POST",
            f"repos/{self._repo}/actions/workflows/{workflow}/dispatches",
            await self._access(actions="write"),
            {"ref": "master", "inputs": inputs},
        )
        try:
            return int(answer["workflow_run_id"])
        except (KeyError, TypeError, ValueError):
            return None

    async def _read(self, path: str) -> Any:
        token = await self._access(actions="read", checks="read", pull_requests="read")
        return await self._send("GET", f"repos/{self._repo}/{path}", token)

    async def outcome(self, run_id: int) -> Outcome:
        run = await self._read(f"actions/runs/{run_id}")
        try:
            if run["status"] != "completed":
                return "running"
            return "done" if run["conclusion"] == "success" else "failed"
        except (KeyError, TypeError):
            raise Unavailable("GitHub's answer about a run was unclear.") from None

    async def failed_step(self, run_id: int) -> str:
        """The name of the step that stopped a run. The names are ours, so they can be said."""
        data = await self._read(f"actions/runs/{run_id}/jobs?per_page=100")
        try:
            steps = [step for job in data["jobs"] for step in job["steps"]]
            failed = [step["name"] for step in steps if step["conclusion"] == "failure"]
        except (KeyError, TypeError):
            raise Unavailable("GitHub's answer about a run was unclear.") from None
        return failed[0] if failed else "The run took too long or was cancelled"

    async def checks(self, sha: str) -> list[Check]:
        return checks_of(await self._read(f"commits/{sha}/check-runs?per_page=100"))

    async def pull_request(self, branch: str) -> tuple[int, str] | None:
        """The open pull request from this branch, and the version it holds."""
        owner = self._repo.partition("/")[0]
        found = await self._read(f"pulls?state=open&head={owner}:{branch}")
        try:
            return (int(found[0]["number"]), str(found[0]["head"]["sha"])) if found else None
        except (KeyError, TypeError, ValueError):
            raise Unavailable("GitHub's list of pull requests was unclear.") from None

    async def pull_result(self, number: int, sha: str) -> Literal["open", "good", "bad"]:
        """Good means merged exactly as the factory made it, without a request for changes."""
        pull = await self._read(f"pulls/{number}")
        try:
            if pull["state"] == "open":
                return "open"
            if not pull["merged"] or pull["head"]["sha"] != sha:
                return "bad"
            reviews = await self._read(f"pulls/{number}/reviews?per_page=100")
            asked = any(review["state"] == "CHANGES_REQUESTED" for review in reviews)
            return "bad" if asked else "good"
        except (KeyError, TypeError):
            raise Unavailable("GitHub's answer about a pull request was unclear.") from None

    async def reverted(self, numbers: set[int]) -> set[int]:
        """Which of these pull requests a newer commit on master took back."""
        token = await self._access(contents="read")
        path = f"repos/{self._repo}/commits?sha=master&per_page=50"
        data = await self._send("GET", path, token)
        try:
            texts = [str(item["commit"]["message"]) for item in data]
        except (KeyError, TypeError):
            raise Unavailable("GitHub's list of commits was unclear.") from None
        taken_back = [text for text in texts if re.search(r"^reverts?\b", text, re.I | re.M)]
        # GitHub names the branch of a revert after the pull request: revert-12-...
        return {n for n in numbers if any(re.search(rf"(#|revert-){n}\b", t) for t in taken_back)}

    async def _issue(self, method: str, path: str, body: dict) -> Any:
        token = await self._access(issues="write")
        return await self._send(method, f"repos/{self._repo}/issues{path}", token, body)

    async def create_issue(self, title: str, body: str, label: str) -> int:
        made = await self._issue("POST", "", {"title": title, "body": body, "labels": [label]})
        try:
            return int(made["number"])
        except (KeyError, TypeError, ValueError):
            raise Unavailable("GitHub did not say which issue it made.") from None

    async def reopen_issue(self, number: int, comment: str) -> None:
        await self._issue("PATCH", f"/{number}", {"state": "open", "labels": ["factory"]})
        await self._issue("POST", f"/{number}/comments", {"body": comment})

    async def block_issue(self, number: int, comment: str) -> None:
        await self._issue("POST", f"/{number}/labels", {"labels": ["factory-blocked"]})
        await self._issue("POST", f"/{number}/comments", {"body": comment})
