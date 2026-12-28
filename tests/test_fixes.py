"""From Approve to a pull request, or to a clear reason why not."""

from datetime import UTC, datetime, timedelta

import pytest

from factory.fixes import MAX_A_DAY, NOTHING_CHANGED, WORKFLOW, Fixes, issue_text
from factory.github import Unavailable
from factory.record import Record
from factory.state import State
from tests.fakes import green, pending, red

DRAFT = "**Draft: Saving fails**\n7 times\nLikely cause: a set in service/a\\_b.py"


class FakeApp:
    def __init__(self):
        self.started, self.issues, self.reopened, self.blocked = [], [], [], []
        self.outcomes, self.pulls = {}, {}
        self.tests = pending()
        self.down = False
        self.result = "open"
        self.taken_back = set()

    def link(self, path):
        return f"https://example.com/{path}"

    def run_link(self, run):
        return self.link(f"actions/runs/{run}")

    async def start(self, workflow, inputs):
        assert workflow == WORKFLOW
        self.started.append(inputs)
        return len(self.started)

    async def outcome(self, run):
        return self.outcomes.get(run, "running")

    async def pull_request(self, branch):
        return self.pulls.get(branch)

    async def failed_step(self, run):
        return "The fix keeps to the rules"

    async def checks(self, sha):
        return self.tests

    async def pull_result(self, number, sha):
        return self.result

    async def reverted(self, numbers):
        return numbers & self.taken_back

    async def create_issue(self, title, body, label):
        if self.down:
            raise Unavailable("GitHub gave no usable answer.")
        self.issues.append((title, body, label))
        return 100 + len(self.issues)

    async def reopen_issue(self, number, comment):
        self.reopened.append(number)

    async def block_issue(self, number, comment):
        self.blocked.append((number, comment))


class World:
    def __init__(self, path):
        self.now = datetime(2026, 12, 28, 9, tzinfo=UTC)
        self.app = FakeApp()
        self.state = State(path)
        self.fixes = Fixes(
            self.app, lambda n: f"https://sentry.example/{n}/", self.state, lambda: self.now
        )

    async def poll(self):
        return [message.text for message in await self.fixes.poll()]

    async def write(self, signal, issue=101, run=1):
        """Approve, run and open the pull request."""
        await self.fixes.add(signal, DRAFT)
        await self.poll()
        self.app.outcomes[run] = "done"
        self.app.pulls[f"factory/{issue}-{run}"] = (7, "sha")
        return await self.poll()


@pytest.fixture
def world(tmp_path):
    return World(tmp_path / "factory.db")


async def test_approve_makes_an_issue_and_starts_one_run(world):
    reply = await world.fixes.add("error-5", DRAFT)
    assert "issues/101" in reply.text and "5 minutes" in reply.text
    await world.poll()
    await world.poll()
    assert world.app.started == [{"signal": "error-5", "issue": "101"}]


async def test_a_good_run_is_ready_only_after_the_full_tests(world):
    [text] = await world.write("error-5")
    assert "pull/7" in text and "tests are running" in text
    assert await world.poll() == []
    world.app.tests = green()
    [text] = await world.poll()
    assert text.startswith("Ready") and "Merging is up to you" in text
    assert await world.poll() == []


async def test_failing_full_tests_block_the_fix(world):
    await world.write("error-5")
    world.app.tests = red()
    [text] = await world.poll()
    assert "full tests failed" in text and world.app.blocked[0][0] == 101
    assert await world.poll() == []


async def test_tests_that_never_finish_block_the_fix(world):
    await world.write("error-5")
    world.now += timedelta(hours=2, minutes=1)
    assert "did not finish" in (await world.poll())[0]


@pytest.mark.parametrize("outcome", ["failed", "done"])
async def test_a_run_without_a_pull_request_says_where_it_stopped(world, outcome):
    await world.fixes.add("error-5", DRAFT)
    await world.poll()
    world.app.outcomes[1] = outcome
    [text] = await world.poll()
    assert "The fix keeps to the rules" in text and "issues/101" in text
    assert world.app.blocked[0][0] == 101


async def test_three_fixes_a_day(world):
    for number in range(MAX_A_DAY):
        await world.write(f"error-{number}", 101 + number, number + 1)
    assert "tomorrow" in (await world.fixes.add("error-9", DRAFT)).text
    await world.poll()
    assert MAX_A_DAY == 3 and len(world.app.started) == 3
    world.now += timedelta(days=1)
    world.app.tests = green()
    for _ in range(4):
        await world.poll()
    assert len(world.app.started) == 4


async def test_a_problem_that_comes_back_keeps_its_issue(world):
    await world.write("error-5")
    world.app.tests = green()
    await world.poll()
    await world.fixes.add("error-5", DRAFT)
    assert len(world.app.issues) == 1 and world.app.reopened == [101]


async def test_two_quick_approvals_make_one_issue(world):
    await world.fixes.add("error-5", DRAFT)
    assert "already working" in (await world.fixes.add("error-5", DRAFT)).text
    assert len(world.app.issues) == 1


async def test_a_refused_issue_leaves_nothing_behind(world):
    world.app.down = True
    with pytest.raises(Unavailable):
        await world.fixes.add("error-5", DRAFT)
    assert not world.fixes.busy_with("error-5")


async def test_pause_holds_an_approved_fix(world):
    world.state.set("paused", "now")
    assert "/resume" in (await world.fixes.add("error-5", DRAFT)).text
    await world.poll()
    assert world.app.started == [] and world.fixes.waiting == 1


def test_the_issue_holds_the_draft_a_private_link_and_a_marker():
    title, body = issue_text("error-5", DRAFT, "https://sentry.example/5/")
    assert title == "Saving fails" and "Likely cause" in body
    assert "https://sentry.example/5/" in body and "<!-- factory-signal: error-5 -->" in body


def test_the_issue_calls_nobody_and_points_at_no_other_issue():
    title, body = issue_text("test-5", "**Draft: \\@someone broke \\#12**\nask \\@other", None)
    assert not {"@", "#"} & set(title + body)


def test_an_empty_draft_still_gets_a_title():
    assert issue_text("test-5", "", None)[0]


async def test_nothing_to_fix_is_said_as_an_answer(world, monkeypatch):
    async def step(run):
        return NOTHING_CHANGED

    monkeypatch.setattr(world.app, "failed_step", step)
    await world.fixes.add("error-5", DRAFT)
    await world.poll()
    world.app.outcomes[1] = "failed"
    [text] = await world.poll()
    assert "changed nothing" in text and "couldn't" not in text and "issues/101" in text


async def merged(world, result="good"):
    await world.write("error-5")
    world.app.tests = green()
    await world.poll()
    world.app.result = result
    assert await world.poll() == []
    return Record(world.state, lambda: world.now)


async def test_a_fix_counts_once_it_is_merged_unchanged(world):
    record = await merged(world)
    await world.poll()
    assert record.in_a_row("error") == 1 and record.in_a_row("test") == 0


async def test_a_changed_or_closed_fix_does_not_count(world):
    assert (await merged(world, "bad")).in_a_row("error") == 0


async def test_a_revert_resets_the_count_and_is_said_once(world):
    record = await merged(world)
    world.app.taken_back = {7}
    [text] = await world.poll()
    assert "did not hold" in text and record.in_a_row("error") == 0
    assert await world.poll() == []


async def test_a_problem_that_returns_after_its_fix_resets_the_count(world):
    record = await merged(world)
    world.fixes.came_back("error-5")
    assert record.in_a_row("error") == 0


async def test_finding_nothing_to_fix_neither_counts_nor_resets(world, monkeypatch):
    record = Record(world.state, lambda: world.now)
    record.result("error-1", 50, good=True)

    async def step(run):
        return NOTHING_CHANGED

    monkeypatch.setattr(world.app, "failed_step", step)
    await world.fixes.add("error-5", DRAFT)
    await world.poll()
    world.app.outcomes[1] = "failed"
    await world.poll()
    assert record.in_a_row("error") == 1
