"""Reading Sentry: recorded answers, including broken ones."""

from datetime import UTC, datetime, timedelta

import httpx
import pytest

from factory.github import Unavailable
from factory.sentry import Details, Event, Issue, Sentry

NOW = datetime(2026, 12, 27, 12, tzinfo=UTC)
ISSUE = {
    "id": "41",
    "title": "RuntimeError",
    "culprit": "/media/{name:path}",
    "lastSeen": "2026-12-27T11:59:00Z",
    "status": "unresolved",
    "substatus": "ongoing",
}
SEEN = datetime(2026, 12, 27, 11, 59, tzinfo=UTC)


def sentry(reply, asked=None, app=False) -> Sentry:
    def answer(request: httpx.Request) -> httpx.Response:
        if asked is not None:
            asked.append(request)
        if isinstance(reply, int):
            return httpx.Response(reply, text="private page")
        return httpx.Response(200, json=reply)

    client = httpx.AsyncClient(transport=httpx.MockTransport(answer))
    return Sentry(client, "secret-token", "org", "api", "production", app)


async def test_open_server_errors_are_read():
    asked = []
    issues = await sentry([ISSUE], asked).issues(NOW - timedelta(hours=24))
    assert issues == [Issue("41", "RuntimeError", "/media/{name:path}", SEEN, False)]
    [request] = asked
    assert request.url.host == "de.sentry.io"
    assert request.headers["authorization"] == "Bearer secret-token"
    assert "secret-token" not in str(request.url)
    assert request.url.params["project"] == "api"
    assert request.url.params["environment"] == "production"
    assert request.url.params["query"] == "is:unresolved lastSeen:>2026-12-26T12:00:00+00:00"


async def test_an_error_that_came_back_is_marked():
    [issue] = await sentry([{**ISSUE, "substatus": "regressed"}]).issues(NOW)
    assert issue.regressed


async def test_events_keep_only_the_time_and_the_anonymous_player():
    event = {"dateCreated": "2026-12-27T11:59:00Z", "platform": "python", "message": "private"}
    answer = [{**event, "user": {"id": "p1", "email": None}}, {**event, "user": None}]
    events = await sentry(answer).events("41", NOW - timedelta(hours=1), NOW)
    assert events == [Event(SEEN, "p1"), Event(SEEN, None)]


async def test_events_of_old_app_versions_are_left_out():
    event = {"dateCreated": "2026-12-27T11:59:00Z", "platform": "other", "user": None}
    assert await sentry([event]).events("41", NOW - timedelta(hours=1), NOW) == []


async def test_the_apps_events_bring_their_build():
    event = {"dateCreated": "2026-12-27T11:59:00Z", "platform": "other", "user": None}

    def tagged(release):
        return {
            **event,
            "tags": [{"key": "dist", "value": "1"}, {"key": "release", "value": release}],
        }

    answer = [
        tagged("mayos-mobile@0.1.0+16"),
        tagged("unknown"),
        event,
        {**event, "platform": "python"},
    ]
    events = await sentry(answer, app=True).events("41", NOW - timedelta(hours=1), NOW)
    assert [e.build for e in events] == [16, None, None]
    [issue] = await sentry([ISSUE], app=True).issues(NOW)
    assert issue.app


async def test_details_give_the_version_and_the_newest_return():
    activity = [
        {"type": "set_regression", "dateCreated": "2026-12-27T11:00:00Z"},
        {"type": "set_regression", "dateCreated": "2026-12-20T11:00:00Z"},
        {"type": "note", "dateCreated": "2026-12-27T11:59:00Z"},
    ]
    details = await sentry({"activity": activity, "firstRelease": {"version": "abc"}}).details("41")
    assert details == Details("abc", datetime(2026, 12, 27, 11, tzinfo=UTC))
    assert await sentry({"activity": [], "firstRelease": None}).details("41") == Details(None, None)


@pytest.mark.parametrize(
    "reply",
    [
        401,
        500,
        {"detail": "no"},
        [1],
        [{**ISSUE, "id": "../x"}],
        [{**ISSUE, "lastSeen": "soon"}],
        [{**ISSUE, "lastSeen": "2026-12-27T11:59:00"}],
    ],
)
async def test_trouble_is_unavailable_and_repeats_nothing(reply):
    with pytest.raises(Unavailable) as error:
        await sentry(reply).issues(NOW)
    assert "private" not in str(error.value) and "secret" not in str(error.value)


def test_link_opens_the_error():
    assert sentry([]).link("41") == "https://org.sentry.io/issues/41/"
