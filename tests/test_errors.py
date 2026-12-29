"""Which errors are said, and how often."""

from datetime import UTC, datetime, timedelta

import pytest

from factory.errors import Errors
from factory.github import Unavailable
from factory.sentry import Details, Event, Issue
from factory.state import State

START = datetime(2026, 12, 27, 12, tzinfo=UTC)


class FakeSentry:
    def __init__(self, clock):
        self.clock = clock
        self.found: dict[str, tuple[Issue, list[Event], Details]] = {}
        self.down = False

    def add(self, issue_id, *players, ago=1, returned=None, title="KeyError"):
        """An error with one event per given Player, some minutes ago."""
        at = self.clock.now - timedelta(minutes=ago)
        issue = Issue(issue_id, title, "/workouts/{id}", at, returned is not None)
        events = [Event(at, player) for player in players]
        self.found[issue_id] = (issue, events, Details("f" * 40, returned))

    async def issues(self, since):
        if self.down:
            raise Unavailable("Sentry gave no usable answer.")
        return [issue for issue, _, _ in self.found.values() if issue.last_seen > since]

    async def events(self, issue_id, since, until):
        return [e for e in self.found[issue_id][1] if since <= e.at <= until]

    async def details(self, issue_id):
        return self.found[issue_id][2]

    def link(self, issue_id):
        return f"https://sentry.example/{issue_id}/"


async def no_build():
    raise Unavailable("not asked for the server")


class Clock:
    now = START

    def __call__(self):
        return self.now

    def wait(self, **time):
        self.now += timedelta(**time)


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def sentry(clock):
    return FakeSentry(clock)


@pytest.fixture
def errors(sentry, clock, tmp_path):
    return Errors((sentry,), State(tmp_path / "factory.db"), clock, no_build)


async def poll(errors):
    """Poll and post, the way the bot does."""
    messages = await errors.poll()
    for message in messages:
        errors.said(message)
    return [message.text for message in messages]


@pytest.mark.parametrize("players", [("a", "a", "a"), ("a", "b"), (None, None, None)])
async def test_three_events_or_two_players_is_said_once(errors, sentry, players):
    sentry.add("1", *players)
    [text] = await poll(errors)
    assert "KeyError" in text and "/workouts/{id}" in text and "ffffffffffff" in text
    assert f"{len(players)} times" in text and "https://sentry.example/1/" in text
    assert await poll(errors) == []


@pytest.mark.parametrize("players", [(), ("a",), ("a", "a"), ("a", None)])
async def test_less_than_that_is_not_said(errors, sentry, players):
    sentry.add("1", *players)
    assert await poll(errors) == []


async def test_events_older_than_an_hour_do_not_count(errors, sentry):
    sentry.add("1", "a", "b", "c", ago=61)
    assert await poll(errors) == []


async def test_a_said_error_stays_quiet_when_it_goes_on(errors, sentry, clock):
    sentry.add("1", "a", "b")
    await poll(errors)
    clock.wait(days=3)
    sentry.add("1", "a", "b", "c")
    assert await poll(errors) == []


async def test_an_error_that_comes_back_is_said_even_once(errors, sentry, clock):
    await poll(errors)
    clock.wait(hours=2)
    sentry.add("1", "a", returned=clock.now)
    [text] = await poll(errors)
    assert "came back" in text
    clock.wait(minutes=5)
    assert await poll(errors) == []


async def test_each_return_is_said(errors, sentry, clock):
    sentry.add("1", "a", "b")
    await poll(errors)
    for _ in range(2):
        clock.wait(days=1)
        sentry.add("1", "a", returned=clock.now)
        clock.wait(minutes=1)
        assert len(await poll(errors)) == 1


async def test_a_return_from_before_the_bot_started_is_not_news(errors, sentry, clock):
    sentry.add("1", "a", returned=clock.now - timedelta(hours=1))
    assert await poll(errors) == []


async def test_an_old_app_versions_return_is_not_a_server_error(errors, sentry, clock):
    await poll(errors)
    clock.wait(minutes=5)
    sentry.add("1", returned=clock.now)
    assert await poll(errors) == []


async def test_a_message_that_was_not_posted_is_tried_again(errors, sentry):
    sentry.add("1", "a", "b")
    assert await errors.poll() == await errors.poll() != []


async def test_many_errors_come_five_at_a_time(errors, sentry):
    for number in range(7):
        sentry.add(str(number), "a", "b")
    assert [len(await poll(errors)) for _ in range(3)] == [5, 2, 0]


async def test_a_long_silence_from_sentry_is_said_once_and_so_is_its_end(errors, sentry, clock):
    sentry.down = True
    assert await poll(errors) == []
    clock.wait(minutes=30)
    assert await poll(errors) == []
    clock.wait(minutes=30)
    assert "can't read Sentry" in (await poll(errors))[0]
    clock.wait(hours=5)
    assert await poll(errors) == []
    sentry.down = False
    sentry.add("1", "a", "b")
    back, error = await poll(errors)
    assert "again" in back and "KeyError" in error
    assert await poll(errors) == []


async def test_short_troubles_do_not_add_up(errors, sentry, clock):
    for _ in range(4):
        sentry.down = True
        assert await poll(errors) == []
        clock.wait(minutes=30)
        sentry.down = False
        assert await poll(errors) == []
        clock.wait(minutes=30)


async def test_an_errors_words_cannot_format_or_link(errors, sentry):
    sentry.add("1", "a", "b", title="x` @everyone\n[tap](https://bad.example)")
    [text] = await poll(errors)
    assert "`x @everyone [tap](https://bad.example)`" in text


async def test_nothing_repeats_after_a_restart(sentry, clock, tmp_path):
    path = tmp_path / "factory.db"
    sentry.add("1", "a", "b")
    assert len(await poll(Errors((sentry,), State(path), clock, no_build))) == 1
    assert await poll(Errors((sentry,), State(path), clock, no_build)) == []


def app_error(clock, *builds, returned=None):
    """The app's project, with one event from another Player for each app build."""
    found = FakeSentry(clock)
    at = clock.now - timedelta(minutes=1)
    issue = Issue("9", "StateError", "program_tab.dart", at, returned is not None, app=True)
    events = [Event(at, str(n), build) for n, build in enumerate(builds)]
    found.found["9"] = (issue, events, Details("mayos-mobile@0.1.0+16", returned))
    return found


@pytest.mark.parametrize(
    ("builds", "said"),
    [
        ((16, 16), True),
        ((16, 17), True),
        ((None, None), True),
        ((15, 15), False),
        ((15, 16), False),
    ],
)
async def test_an_app_error_counts_only_in_the_newest_app(sentry, clock, tmp_path, builds, said):
    async def newest():
        return 16

    both = (sentry, app_error(clock, *builds))
    texts = await poll(Errors(both, State(tmp_path / "f.db"), clock, newest))
    assert bool(texts) == said
    if said:
        assert texts[0].startswith("App error") and "`0.1.0+16`" in texts[0]


async def test_a_return_only_in_an_old_app_is_not_said(clock, tmp_path):
    async def newest():
        return 16

    state = State(tmp_path / "f.db")
    await poll(Errors((), state, clock, newest))
    clock.wait(minutes=5)
    old = app_error(clock, 15, returned=clock.now)
    assert await poll(Errors((old,), state, clock, newest)) == []
    new = app_error(clock, 16, returned=clock.now)
    assert "App error came back" in (await poll(Errors((new,), state, clock, newest)))[0]


async def test_app_errors_are_said_when_the_newest_build_is_unknown(clock, tmp_path):
    errors = Errors((app_error(clock, 15, 15),), State(tmp_path / "f.db"), clock, no_build)
    assert len(await poll(errors)) == 1
