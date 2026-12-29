"""One poll: what the bot says, and what it keeps to itself."""

import pytest

from factory.state import State
from factory.watch import Watch
from tests.fakes import NEW, OLD, PROD, FakeGitHub, FakeHealth, green, pending, red


@pytest.fixture
def github():
    return FakeGitHub()


@pytest.fixture
def health():
    return FakeHealth()


@pytest.fixture
def watch(github, health, tmp_path):
    return Watch(github, health, State(tmp_path / "factory.db"))


async def poll(watch):
    """Poll and post, the way the bot does."""
    messages = await watch.poll()
    for message in messages:
        watch.said(message)
    return messages


async def test_green_server_only_version_offers_deploy_once(watch):
    [message] = await poll(watch)
    assert (message.channel, message.deploy_sha) == ("deploys", OLD)
    assert "1 change" in message.text and "bbbbbbbb" in message.text and "Fix" in message.text
    assert await poll(watch) == []


async def test_changes_since_production_are_counted(watch, github):
    github.push(NEW, green())
    [message] = await poll(watch)
    assert message.deploy_sha == NEW and "2 changes" in message.text


async def test_release_that_needs_the_pc_has_no_button(watch, github):
    github.files = ["mobile/lib/main.dart"]
    [message] = await poll(watch)
    assert message.deploy_sha is None
    assert "PC" in message.text and "app" in message.text
    assert await poll(watch) == []


@pytest.mark.parametrize(
    ("before", "after", "offered"), [(87, 87, True), (87, 88, False), (None, None, False)]
)
async def test_only_a_new_database_version_holds_the_button_back(
    watch, github, before, after, offered
):
    github.files = ["database/migration_manager.py"]
    github.ledger = {PROD[:12]: before, OLD: after}
    [message] = await poll(watch)
    assert (message.deploy_sha == OLD) == offered
    assert ("database" in message.text) != offered
    assert (await watch.refusal(OLD) is None) == offered


async def test_nothing_is_said_when_production_is_current(watch, health):
    health.sha = OLD[:12]
    assert await poll(watch) == []


async def test_newest_pending_falls_back_to_the_green_one_before_it(watch, github):
    github.push(NEW, pending())
    [message] = await poll(watch)
    assert message.deploy_sha == OLD


async def test_a_message_that_was_not_posted_is_tried_again(watch):
    assert await watch.poll() == await watch.poll() != []


async def test_broken_master_is_said_once(watch, github):
    await poll(watch)
    github.push(NEW, red("Lint"))
    [message] = await poll(watch)
    assert (message.channel, message.deploy_sha) == ("factory", None)
    assert "broken" in message.text and "Lint" in message.text and "cccccccc" in message.text
    assert await poll(watch) == []


async def test_a_second_broken_version_is_not_said_again(watch, github):
    await poll(watch)
    github.push(NEW, red())
    await poll(watch)
    github.push("d" * 40, red())
    assert await poll(watch) == []


async def test_fixed_master_is_said_after_broken(watch, github):
    await poll(watch)
    github.push(NEW, red())
    await poll(watch)
    github.push("d" * 40, pending())
    assert await poll(watch) == []  # not finished: neither fixed nor broken again
    github.checks_by_sha["d" * 40] = green()
    texts = {m.channel: m.text for m in await poll(watch)}
    assert "fixed" in texts["factory"] and "dddddddd" in texts["deploys"]


async def test_a_rerun_that_passes_fixes_master(watch, github):
    await poll(watch)
    github.push(NEW, red())
    await poll(watch)
    github.checks_by_sha[NEW] = green()
    assert "fixed" in (await poll(watch))[0].text


async def test_github_trouble_says_nothing_and_recovers(watch, github):
    github.down = True
    assert await poll(watch) == []
    github.down = False
    assert len(await poll(watch)) == 1


async def test_production_trouble_says_nothing_and_recovers(watch, health):
    health.down = True
    assert await poll(watch) == []
    health.down = False
    assert len(await poll(watch)) == 1


async def test_a_poll_makes_at_most_four_github_requests(watch, github):
    for sha in ("d" * 40, "e" * 40, "f" * 40, NEW):
        github.push(sha, pending())
    await poll(watch)
    assert github.requests <= 4


async def test_unknown_production_version_has_no_button(watch, health, github):
    health.sha = "9" * 12
    github.files = None
    [message] = await poll(watch)
    assert message.deploy_sha is None


async def test_nothing_repeats_after_a_restart(github, health, tmp_path):
    path = tmp_path / "factory.db"
    await poll(Watch(github, health, State(path)))
    assert await poll(Watch(github, health, State(path))) == []
    assert PROD not in [m.deploy_sha for m in await poll(Watch(github, health, State(path)))]


A_TEST, B_TEST = "tests/test_a.py::test_one", "tests/test_b.py::test_two"


async def test_the_first_failing_test_is_named(watch, github):
    await poll(watch)
    github.push(NEW, red())
    github.first_failures[99] = A_TEST
    [message] = await poll(watch)
    assert A_TEST in message.text


async def test_the_same_failing_test_in_a_later_version_is_not_said_again(watch, github):
    await poll(watch)
    github.first_failures = {99: A_TEST, 100: A_TEST}
    github.push(NEW, red("Part 1"))
    await poll(watch)
    github.push("d" * 40, red("Part 2", 100))
    assert await poll(watch) == []


async def test_another_failing_test_in_a_later_version_is_said_once(watch, github):
    await poll(watch)
    github.first_failures = {99: A_TEST, 100: B_TEST, 101: A_TEST}
    github.push(NEW, red())
    await poll(watch)
    github.push("d" * 40, red(check_id=100))
    [message] = await poll(watch)
    assert B_TEST in message.text
    github.push("e" * 40, red(check_id=101))
    assert await poll(watch) == []


async def test_a_slower_failure_of_the_same_version_adds_no_message(watch, github):
    await poll(watch)
    github.first_failures = {99: A_TEST, 100: B_TEST}
    github.push(NEW, red("Part 2"))
    await poll(watch)
    github.checks_by_sha[NEW] = [*red("Part 2"), *red("Part 1", 100)[-1:]]
    assert await poll(watch) == []
    github.push("d" * 40, red(check_id=100))
    assert await poll(watch) == []


async def test_a_failed_check_is_asked_about_only_once(watch, github):
    await poll(watch)
    github.push(NEW, red())
    await poll(watch)
    github.requests = 0
    await poll(watch)
    assert github.requests <= 4


async def test_only_a_named_failing_test_asks_for_a_draft(watch, github):
    github.push(NEW, red())
    assert [m.signal for m in await watch.poll() if m.channel == "factory"] == [None]


async def test_a_named_failing_test_asks_for_a_draft_about_its_check(watch, github):
    github.push(NEW, red())
    github.first_failures[99] = A_TEST
    assert [m.signal for m in await watch.poll() if m.channel == "factory"] == ["test-99"]
