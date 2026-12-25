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
