"""Which problems get a draft, when, and what an answer does."""

from datetime import UTC, datetime, timedelta

import pytest

from factory.drafts import MAX_A_DAY, WORKFLOW, Drafts
from factory.github import Unavailable
from factory.state import State


class FakeApp:
    def __init__(self):
        self.started = []
        self.outcomes = {}
        self.down = False

    async def start(self, workflow, inputs):
        if self.down:
            raise Unavailable("GitHub gave no usable answer.")
        assert workflow == WORKFLOW
        self.started.append(inputs["signal"])
        return len(self.started)

    async def outcome(self, run_id):
        return self.outcomes.get(run_id, "running")


class FakeMuter:
    def __init__(self):
        self.muted = []
        self.down = False

    async def mute(self, issue_id):
        if self.down:
            raise Unavailable("Sentry did not accept that.")
        self.muted.append(issue_id)


class World:
    def __init__(self, path):
        self.now = datetime(2026, 12, 28, 9, tzinfo=UTC)
        self.app, self.muter = FakeApp(), FakeMuter()
        self.path = path
        self.restart()

    def restart(self):
        self.drafts = Drafts(self.app, self.muter, State(self.path), lambda: self.now)

    def wait(self, **time):
        self.now += timedelta(**time)

    async def write(self, signal):
        """Ask for a draft and let its run finish."""
        self.drafts.add(signal)
        await self.drafts.poll()
        self.app.outcomes[len(self.app.started)] = "done"
        assert await self.drafts.poll() == []


@pytest.fixture
def world(tmp_path):
    return World(tmp_path / "factory.db")


async def test_problems_are_drafted_one_at_a_time_in_order(world):
    for signal in ("error-9", "error-1", "test-5"):
        world.drafts.add(signal)
        world.wait(seconds=1)
    await world.drafts.poll()
    await world.drafts.poll()
    assert world.app.started == ["error-9"]
    for run in (1, 2):
        world.app.outcomes[run] = "done"
        await world.drafts.poll()
        await world.drafts.poll()
    assert world.app.started == ["error-9", "error-1", "test-5"]


async def test_one_problem_gets_one_draft(world):
    world.drafts.add("error-1")
    world.drafts.add("error-1")
    await world.write("error-1")
    world.drafts.add("error-1")
    await world.drafts.poll()
    assert world.app.started == ["error-1"]


async def test_a_problem_that_returns_after_an_answer_is_drafted_again(world):
    await world.write("error-1")
    world.drafts.reject("error-1", "no")
    await world.write("error-1")
    assert world.app.started == ["error-1", "error-1"]


async def test_the_daily_limit_holds_over_a_restart_and_ends_at_midnight(world):
    for number in range(MAX_A_DAY):
        await world.write(f"error-{number}")
    world.drafts.add("error-99")
    world.restart()
    await world.drafts.poll()
    assert "error-99" not in world.app.started
    world.wait(days=1)
    await world.drafts.poll()
    assert world.app.started[-1] == "error-99"


async def test_pause_starts_nothing_and_loses_nothing(world):
    world.drafts.pause()
    world.drafts.add("error-1")
    world.restart()
    await world.drafts.poll()
    assert world.app.started == []
    assert "1 problem waiting" in world.drafts.resume().text
    await world.drafts.poll()
    assert world.app.started == ["error-1"]


async def test_a_failed_start_is_tried_again(world):
    world.drafts.add("error-1")
    world.app.down = True
    assert await world.drafts.poll() == []
    world.app.down = False
    await world.drafts.poll()
    assert world.app.started == ["error-1"]


@pytest.mark.parametrize(("outcome", "minutes"), [("failed", 1), ("running", 31)])
async def test_a_run_that_fails_or_hangs_is_said_and_frees_the_queue(world, outcome, minutes):
    world.drafts.add("error-1")
    await world.drafts.poll()
    world.app.outcomes[1] = outcome
    world.wait(minutes=minutes)
    [message] = await world.drafts.poll()
    assert "couldn't write a draft" in message.text
    assert await world.drafts.poll() == []


async def test_mute_reaches_sentry_once(world):
    await world.write("error-7")
    assert "Muted" in (await world.drafts.mute("error-7")).text
    assert "already" in (await world.drafts.mute("error-7")).text
    assert world.muter.muted == ["7"]


async def test_mute_that_sentry_refuses_changes_nothing(world):
    await world.write("error-7")
    world.muter.down = True
    assert "Nothing changed" in (await world.drafts.mute("error-7")).text
    world.muter.down = False
    assert "Muted" in (await world.drafts.mute("error-7")).text


async def test_a_failed_test_cannot_be_muted(world):
    await world.write("test-7")
    assert "can't mute" in (await world.drafts.mute("test-7")).text and world.muter.muted == []


async def test_a_draft_ends_after_seven_days_and_can_come_again(world):
    await world.write("error-1")
    world.wait(days=7, seconds=1)
    assert "has ended" in world.drafts.reject("error-1", "late").text
    world.drafts.add("error-1")
    await world.drafts.poll()
    assert world.app.started == ["error-1", "error-1"]


async def test_an_unknown_draft_is_refused(world):
    assert "don't know" in world.drafts.reject("error-5", "x").text
    assert "don't know" in (await world.drafts.mute("error-5")).text
