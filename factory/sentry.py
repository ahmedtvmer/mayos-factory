"""Reads MAYOS's server errors from Sentry. The token goes only to Sentry, and only to read."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

import httpx

from factory.github import TIMEOUT_SECONDS, Unavailable, get_json

API = "https://de.sentry.io/api/0"
# One page is enough: the bot only needs to know whether there were a few.
PAGE = 100


@dataclass(frozen=True)
class Issue:
    id: str
    title: str
    where: str
    last_seen: datetime
    regressed: bool


@dataclass(frozen=True)
class Event:
    at: datetime
    # An anonymous code made by MAYOS, never a name or an email address.
    player: str | None


@dataclass(frozen=True)
class Details:
    first_release: str | None
    regressed_at: datetime | None


def issue_link(org: str, issue_id: str) -> str:
    return f"https://{org}.sentry.io/issues/{issue_id}/"


class Muter:
    """Holds the only token that can change anything in Sentry, and only mutes with it."""

    def __init__(self, client: httpx.AsyncClient, token: str, org: str) -> None:
        self._client = client
        self._headers = {"Authorization": f"Bearer {token}"}
        self._base = f"{API}/organizations/{org}/issues/"

    async def mute(self, issue_id: str) -> None:
        try:
            response = await self._client.put(
                f"{self._base}{int(issue_id)}/",
                json={"status": "ignored"},
                headers=self._headers,
                timeout=TIMEOUT_SECONDS,
            )
            response.raise_for_status()
        except httpx.HTTPError:
            raise Unavailable("Sentry did not accept that.") from None


def _time(raw: str) -> datetime:
    value = datetime.fromisoformat(raw)
    if value.tzinfo is None:
        raise ValueError("a time without a zone")
    return value


class Sentry:
    def __init__(
        self, client: httpx.AsyncClient, token: str, org: str, project: str, environment: str
    ) -> None:
        self._client = client
        self._headers = {"Authorization": f"Bearer {token}"}
        self._project = project
        self._environment = environment
        self._base = f"{API}/organizations/{org}/issues/"
        self._org = org

    def link(self, issue_id: str) -> str:
        return issue_link(self._org, issue_id)

    async def _get(self, path: str, **params: str) -> Any:
        params["environment"] = self._environment
        return await get_json(
            self._client, self._base + path, "Sentry", params=params, headers=self._headers
        )

    async def issues(self, since: datetime) -> list[Issue]:
        """Open server errors seen since then. Muted and resolved ones are left out."""
        data = await self._get(
            "",
            project=self._project,
            query=f"is:unresolved lastSeen:>{since.isoformat()}",
            sort="date",
            limit=str(PAGE),
        )
        try:
            return [
                Issue(
                    # Goes into an address, so it must be a plain number.
                    id=str(int(item["id"])),
                    title=str(item["title"]),
                    where=str(item.get("culprit") or ""),
                    last_seen=_time(item["lastSeen"]),
                    regressed=item.get("substatus") == "regressed",
                )
                for item in data
            ]
        except (KeyError, TypeError, ValueError, AttributeError):
            raise Unavailable("Sentry's list of errors was unclear.") from None

    async def events(self, issue_id: str, since: datetime, until: datetime) -> list[Event]:
        """The server's own events. Old app versions reported to this project too."""
        data = await self._get(
            f"{issue_id}/events/",
            start=since.isoformat(),
            end=until.isoformat(),
            per_page=str(PAGE),
        )
        try:
            return [
                Event(_time(item["dateCreated"]), (item.get("user") or {}).get("id"))
                for item in data
                if item["platform"] == "python"
            ]
        except (KeyError, TypeError, ValueError, AttributeError):
            raise Unavailable("Sentry's list of events was unclear.") from None

    async def details(self, issue_id: str) -> Details:
        data = await self._get(f"{issue_id}/")
        try:
            returns = [
                _time(entry["dateCreated"])
                for entry in data["activity"]
                if entry["type"] == "set_regression"
            ]
            release = (data.get("firstRelease") or {}).get("version")
        except (KeyError, TypeError, ValueError, AttributeError):
            raise Unavailable("Sentry's details of an error were unclear.") from None
        return Details(release, max(returns, default=None))
