"""Deploy, Confirm and the result."""

import asyncio
from datetime import UTC, datetime, timedelta

import pytest

from factory.deploy_queue import DeployQueue
from factory.deploys import Deploys
from factory.state import State
from factory.watch import Watch
from tests.fakes import NEW, OLD, FakeGitHub, FakeHealth, green, pending, red


class World:
    """Everything around Deploys, with a clock the test moves."""

    def __init__(self, root):
        self.root = root
        for name in ("requests", "results"):
            (root / name).mkdir()
        self.github = FakeGitHub()
        self.health = FakeHealth()
        self.time = datetime(2026, 12, 25, 12, tzinfo=UTC)
        self.start()

    def start(self):
        """A fresh process on the same files."""
        self.state = State(self.root / "factory.db")
        watch = Watch(self.github, self.health, self.state)
        self.deploys = Deploys(watch, DeployQueue(self.root), self.state, lambda: self.time)

    def requests(self):
        return sorted((self.root / "requests").iterdir())

    def finish(self, outcome):
        [request] = self.requests()
        rid = request.stem
        text = f"request_id: {rid}\ncommit: {OLD}\noutcome: {outcome}\noutput_tail:\nprivate\n"
        (self.root / "results" / f"{rid}.result").write_text(text)
        request.unlink()

    async def tick(self):
        messages = await self.deploys.tick()
        for message in messages:
            self.deploys.said(message)
        return messages


@pytest.fixture
def world(tmp_path):
    return World(tmp_path)


async def start_deploy(world):
    await world.deploys.ask(OLD)
    return await world.deploys.confirm(OLD)


async def test_ask_offers_confirm_with_the_short_id(world):
    reply = await world.deploys.ask(OLD)
    assert "Deploy `bbbbbbbb`" in reply.text and "production?" in reply.text
    assert reply.buttons == "confirm"
    assert world.requests() == []


async def test_confirm_writes_one_request(world):
    reply = await start_deploy(world)
    assert "started" in reply.text and reply.buttons == "none"
    [request] = world.requests()
    assert request.read_text().split("\n")[1] == OLD


async def test_confirm_without_deploy_first_does_nothing(world):
    assert (await world.deploys.confirm(OLD)).buttons == "none"
    assert world.requests() == []


async def test_second_confirm_changes_nothing(world):
    await start_deploy(world)
    assert "already" in (await world.deploys.confirm(OLD)).text
    assert "already" in (await world.deploys.ask(OLD)).text
    assert len(world.requests()) == 1


async def test_two_confirms_at_once_write_one_request(world):
    import asyncio

    await world.deploys.ask(OLD)
    await asyncio.gather(world.deploys.confirm(OLD), world.deploys.confirm(OLD))
    assert len(world.requests()) == 1


async def test_confirm_after_ten_minutes_is_refused(world):
    await world.deploys.ask(OLD)
    world.time += timedelta(minutes=10, seconds=1)
    assert "too long" in (await world.deploys.confirm(OLD)).text
    assert world.requests() == []


async def test_cancel_forgets_the_question(world):
    await world.deploys.ask(OLD)
    assert "Cancelled" in world.deploys.cancel(OLD).text
    await world.deploys.confirm(OLD)
    assert world.requests() == []


async def test_confirm_for_another_version_than_asked_is_refused(world):
    await world.deploys.ask(OLD)
    await world.deploys.confirm(NEW)
    assert world.requests() == []


def newer(world):
    world.github.push(NEW, green())


def broke(world):
    world.github.checks_by_sha[OLD] = red()


def newer_broke(world):
    world.github.push(NEW, red())


def rerunning(world):
    world.github.checks_by_sha[OLD] = pending()


def silent(world):
    world.github.down = True


def production_silent(world):
    world.health.down = True


def already_live(world):
    world.health.sha = OLD[:12]


def app_changed(world):
    world.github.files = ["mobile/lib/main.dart"]


@pytest.mark.parametrize(
    ("change", "words"),
    [
        (newer, "newer"),
        (broke, "no longer pass"),
        (rerunning, "no longer pass"),
        (silent, "try again"),
        (production_silent, "try again"),
        (already_live, "already runs"),
        (app_changed, "PC"),
    ],
)
async def test_confirm_checks_everything_again(world, change, words):
    await world.deploys.ask(OLD)
    change(world)
    reply = await world.deploys.confirm(OLD)
    assert words in reply.text and reply.buttons == "none"
    assert world.requests() == []


async def test_a_tested_version_can_go_out_while_a_newer_one_is_broken(world):
    newer_broke(world)
    await start_deploy(world)
    assert len(world.requests()) == 1


async def test_a_request_that_cannot_be_written_is_said(world):
    await world.deploys.ask(OLD)
    (world.root / "requests").rmdir()
    assert "could not" in (await world.deploys.confirm(OLD)).text
    (world.root / "requests").mkdir()
    assert "started" in (await start_deploy(world)).text


@pytest.mark.parametrize(
    ("outcome", "words"),
    [
        ("ready", "Done. Production runs `bbbbbbbb`"),
        ("rolled back", "went back to the version before"),
        ("refused: another deployment is running", "another deployment is running"),
        ("unknown", "Check"),
    ],
)
async def test_result_is_posted_once(world, outcome, words):
    await start_deploy(world)
    assert await world.tick() == []
    world.finish(outcome)
    if outcome == "ready":
        world.health.sha = OLD[:12]
    [message] = await world.tick()
    assert words in message.text and message.channel == "deploys"
    assert "private" not in message.text
    assert await world.tick() == []


async def test_ready_is_not_claimed_when_production_shows_another_version(world):
    await start_deploy(world)
    world.finish("ready")
    [message] = await world.tick()
    assert "Done" not in message.text and "still" in message.text


async def test_ready_waits_when_production_does_not_answer(world):
    await start_deploy(world)
    world.finish("ready")
    world.health.down = True
    assert await world.tick() == []
    world.health.down = False
    world.health.sha = OLD[:12]
    assert "Done" in (await world.tick())[0].text


async def test_a_result_that_was_not_posted_is_tried_again(world):
    await start_deploy(world)
    world.finish("rolled back")
    assert await world.deploys.tick() == await world.deploys.tick() != []


async def test_no_result_after_45_minutes_is_said_and_unblocks(world):
    await start_deploy(world)
    world.time += timedelta(minutes=44)
    assert await world.tick() == []
    world.time += timedelta(minutes=2)
    [message] = await world.tick()
    assert "45 minutes" in message.text
    assert world.requests() == []  # it must not start by itself later
    assert (await world.deploys.ask(OLD)).buttons == "confirm"


async def test_running_deploy_survives_a_restart(world):
    await start_deploy(world)
    world.start()
    assert "already" in (await world.deploys.ask(OLD)).text
    world.finish("rolled back")
    assert len(await world.tick()) == 1
    world.start()
    assert await world.tick() == []
