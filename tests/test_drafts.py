"""Which problems get a draft, when, and what an answer does."""

from datetime import UTC, datetime, timedelta

import pytest

from factory.deploys import Reply
from factory.drafts import MAX_A_DAY, WORKFLOW, Drafts
from factory.github import Unavailable
from factory.record import NEEDED, Record
from factory.state import State


class FakeApp:
    def __init__(self):
        self.started = []
        self.outcomes = {}
        self.down = False
        self.blind = False

    def run_link(self, run):
        return f"https://example.com/{run}"

    async def start(self, workflow, inputs):
        if self.down:
            raise Unavailable("GitHub gave no usable answer.")
        assert workflow == WORKFLOW
        self.started.append(inputs["signal"])
        return None if self.blind else len(self.started)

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


class FakeFixes:
    waiting = 0
    left_today = 3

    def __init__(self):
        self.added = []
        self.returned = []
        self.busy = set()
        self.down = False

    def came_back(self, signal):
        self.returned.append(signal)

    def busy_with(self, signal):
        return signal in self.busy

    async def add(self, signal, text):
        if self.down:
            raise Unavailable("GitHub gave no usable answer.")
        self.added.append((signal, text))
        return Reply("Approved")


class World:
    def __init__(self, path):
        self.now = datetime(2026, 12, 28, 9, tzinfo=UTC)
        self.app, self.muter = FakeApp(), FakeMuter()
        self.fixes = FakeFixes()
        self.path = path
        self.restart()

    def restart(self):
        self.drafts = Drafts(
            self.app, self.fixes, self.muter, State(self.path), lambda: self.now
        )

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


async def test_a_start_github_did_not_confirm_is_never_repeated(world):
    world.app.blind = True
    world.drafts.add("error-1")
    await world.drafts.poll()
    [message] = await world.drafts.poll()
    assert "couldn't write a draft" in message.text
    await world.drafts.poll()
    assert world.app.started == ["error-1"]


async def test_approve_hands_the_draft_over_once(world):
    await world.write("error-1")
    assert (await world.drafts.approve("error-1", "words")).text == "Approved"
    assert "already approved" in (await world.drafts.approve("error-1", "words")).text
    assert world.fixes.added == [("error-1", "words")]


async def test_an_approve_that_github_refuses_can_be_pressed_again(world):
    await world.write("error-1")
    world.fixes.down = True
    assert "Nothing was started" in (await world.drafts.approve("error-1", "x")).text
    world.fixes.down = False
    assert (await world.drafts.approve("error-1", "x")).text == "Approved"


async def test_an_old_draft_cannot_be_approved(world):
    await world.write("error-1")
    world.wait(days=8)
    assert "has ended" in (await world.drafts.approve("error-1", "x")).text
    assert world.fixes.added == []


async def test_a_problem_being_fixed_gets_no_new_draft(world):
    world.fixes.busy.add("error-1")
    world.drafts.add("error-1")
    await world.drafts.poll()
    assert world.app.started == []


async def finish_a_draft(world, signal="error-5"):
    world.drafts.add(signal)
    await world.drafts.poll()
    world.app.outcomes[len(world.app.started)] = "done"
    return [message.text for message in await world.drafts.poll()]


async def test_auto_approves_only_a_kind_the_owner_switched_on(world):
    record = Record(State(world.path), lambda: world.now)
    for run in range(NEEDED):
        record.result("error-1", run, good=True)
    assert await finish_a_draft(world) == [] and world.fixes.added == []
    assert world.drafts.auto("error", True).text.startswith("On")
    [text] = await finish_a_draft(world, "error-6")
    assert "didn't wait" in text and [signal for signal, _ in world.fixes.added] == ["error-6"]
    assert await finish_a_draft(world, "test-7") == []


async def test_a_problem_found_again_is_told_to_the_fixes(world):
    world.drafts.add("error-5")
    assert world.fixes.returned == ["error-5"]


async def test_the_summary_comes_once_a_day_and_counts_from_the_last_one(world):
    await finish_a_draft(world)
    [message] = world.drafts.summary()
    assert "problems found 1, drafts 1" in message.text and "4 drafts, 3 fixes" in message.text
    world.drafts.add("error-6")  # while the summary is being posted
    world.drafts.said(message)
    assert world.drafts.summary() == []
    world.now += timedelta(days=1)
    [message] = world.drafts.summary()
    assert "problems found 1." in message.text
