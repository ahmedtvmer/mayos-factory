"""What reaches Discord, and whose taps count. Nothing here connects to Discord."""

import asyncio
import logging
from types import SimpleNamespace

import pytest

from factory.bot import FactoryBot, forever
from factory.config import load_settings
from factory.deploys import Reply
from factory.messages import Message

OWNER, FACTORY, DEPLOYS = 1, 2, 3
SHA = "b" * 40


class FakeSource:
    """Stands in for Watch and Deploys."""

    def __init__(self):
        self.waiting: list[Message] = []
        self.posted: list[Message] = []
        self.calls: list[tuple[str, str]] = []

    async def poll(self):
        return list(self.waiting)

    tick = poll

    def said(self, message):
        self.waiting.remove(message)
        self.posted.append(message)

    async def ask(self, sha):
        self.calls.append(("ask", sha))
        return Reply("Sure?", "confirm")

    async def confirm(self, sha):
        self.calls.append(("confirm", sha))
        return Reply("Started")

    def cancel(self, sha):
        self.calls.append(("cancel", sha))
        return Reply("Cancelled")


class FakeChannel:
    def __init__(self):
        self.sent = []
        self.broken = False

    async def send(self, text, **options):
        if self.broken:
            raise RuntimeError("Discord is down")
        self.sent.append((text, options))


class Press:
    """A tap on a button."""

    def __init__(self, custom_id, user=OWNER, channel=DEPLOYS):
        self.user = SimpleNamespace(id=user)
        self.channel_id = channel
        self.data = {"custom_id": custom_id}
        self.deferred = False
        self.modals = []
        self.answers = []
        self.response = SimpleNamespace(
            defer=self._defer, send_modal=self._modal, send_message=self._answer
        )
        self.followup = FakeChannel()

    async def _defer(self, **_):
        self.deferred = True

    async def _modal(self, modal):
        self.modals.append(modal)

    async def _answer(self, text, **_):
        self.answers.append(text)


class FakeDrafts:
    def __init__(self):
        self.calls = []

    def add(self, signal):
        self.calls.append(("add", signal))

    async def poll(self):
        return []

    def summary(self):
        return [Message("factory", "Summary")]

    def said(self, message):
        self.calls.append(("said", message.text))

    async def approve(self, signal, text):
        self.calls.append(("approve", signal, text))
        return Reply("Approved")

    def reject(self, signal, reason):
        self.calls.append(("reject", signal, reason))
        return Reply("Rejected")

    async def mute(self, signal):
        self.calls.append(("mute", signal))
        return Reply("Muted")

    def pause(self):
        self.calls.append(("pause",))
        return Reply("Paused")


def labels(options):
    return [(b.label, b.custom_id) for b in options["view"].children] if "view" in options else []


@pytest.fixture
def world(monkeypatch):
    settings = load_settings(
        {
            "DISCORD_BOT_TOKEN": "t",
            "FACTORY_OWNER_DISCORD_ID": str(OWNER),
            "FACTORY_CHANNEL_ID": str(FACTORY),
            "DEPLOYS_CHANNEL_ID": str(DEPLOYS),
        }
    )
    watch, deploys = FakeSource(), FakeSource()
    drafts = FakeDrafts()
    bot = FactoryBot(settings, watch, deploys, drafts=drafts)
    channels = {FACTORY: FakeChannel(), DEPLOYS: FakeChannel()}
    monkeypatch.setattr(bot, "get_partial_messageable", channels.__getitem__)
    return SimpleNamespace(
        bot=bot, watch=watch, deploys=deploys, drafts=drafts, channels=channels
    )


async def test_messages_go_to_their_channel_with_their_button(world):
    world.watch.waiting = [Message("factory", "Broken"), Message("deploys", "Ready", SHA)]
    await world.bot.poll()
    [(text, options)] = world.channels[FACTORY].sent
    assert text == "Broken" and labels(options) == []
    [(text, options)] = world.channels[DEPLOYS].sent
    assert text == "Ready" and labels(options) == [("Deploy", f"deploy:{SHA}")]
    assert world.watch.waiting == []


async def test_deploy_results_are_posted(world):
    world.deploys.waiting = [Message("deploys", "Done")]
    await world.bot.tick()
    assert world.channels[DEPLOYS].sent[0][0] == "Done" and world.deploys.waiting == []


async def test_a_message_discord_refused_is_kept(world):
    world.watch.waiting = [Message("factory", "Broken")]
    world.channels[FACTORY].broken = True
    with pytest.raises(RuntimeError):
        await world.bot.poll()
    assert world.watch.waiting and not world.watch.posted


async def test_long_text_is_cut_to_what_discord_takes(world):
    world.watch.waiting = [Message("factory", "x" * 3000)]
    await world.bot.poll()
    assert len(world.channels[FACTORY].sent[0][0]) == 2000


async def test_messages_never_ping(world):
    world.watch.waiting = [Message("factory", "@everyone")]
    await world.bot.poll()
    press = Press(f"deploy:{SHA}")
    await world.bot.on_interaction(press)
    for _, options in [*world.channels[FACTORY].sent, *press.followup.sent]:
        allowed = options["allowed_mentions"]
        assert not (allowed.everyone or allowed.users or allowed.roles)


@pytest.mark.parametrize(
    ("button", "call", "answer", "buttons"),
    [
        ("deploy", "ask", "Sure?", [("Confirm", f"confirm:{SHA}"), ("Cancel", f"cancel:{SHA}")]),
        ("confirm", "confirm", "Started", []),
        ("cancel", "cancel", "Cancelled", []),
    ],
)
async def test_each_button_reaches_its_action(world, button, call, answer, buttons):
    press = Press(f"{button}:{SHA}")
    await world.bot.on_interaction(press)
    assert press.deferred and world.deploys.calls == [(call, SHA)]
    [(text, options)] = press.followup.sent
    assert text == answer and labels(options) == buttons


@pytest.mark.parametrize("where", [{"user": 99}, {"channel": FACTORY}, {"channel": 99}])
async def test_a_stranger_or_another_channel_is_ignored(world, caplog, where):
    press = Press(f"confirm:{SHA}", **where)
    with caplog.at_level(logging.INFO):
        await world.bot.on_interaction(press)
    assert not press.deferred and press.followup.sent == [] and world.deploys.calls == []
    assert "Ignored" in caplog.text and SHA not in caplog.text and "99" not in caplog.text


@pytest.mark.parametrize(
    "custom_id",
    ["", "deploy", "deploy:abc", f"destroy:{SHA}", f"deploy:{SHA}\n", f"x deploy:{SHA}"],
)
async def test_unknown_or_broken_button_does_nothing(world, custom_id):
    press = Press(custom_id)
    await world.bot.on_interaction(press)
    assert not press.deferred and world.deploys.calls == []


async def test_a_press_without_data_does_nothing(world):
    press = Press("")
    press.data = None
    await world.bot.on_interaction(press)
    assert not press.deferred


async def test_a_failing_round_does_not_stop_the_loop(caplog):
    rounds = 0
    done = asyncio.Event()

    async def step():
        nonlocal rounds
        rounds += 1
        if rounds == 1:
            raise RuntimeError("secret detail")
        done.set()

    loop = asyncio.create_task(forever(step, 0))
    await asyncio.wait_for(done.wait(), 5)
    loop.cancel()
    assert "RuntimeError" in caplog.text and "secret detail" not in caplog.text


async def test_server_errors_reach_the_factory_channel(world):
    errors = FakeSource()
    errors.waiting = [Message("factory", "Server error")]
    world.bot._errors = errors
    await world.bot.poll_errors()
    assert world.channels[FACTORY].sent[0][0] == "Server error" and errors.waiting == []


async def test_a_posted_problem_gets_a_draft(world):
    world.watch.waiting = [Message("factory", "Broken", signal="test-7"), Message("factory", "Hi")]
    await world.bot.poll()
    assert world.drafts.calls == [("add", "test-7")]


async def test_reject_asks_why_and_the_answer_is_kept(world):
    press = Press("reject:error-7", channel=FACTORY)
    await world.bot.on_interaction(press)
    assert [modal.custom_id for modal in press.modals] == ["reason:error-7"]
    assert world.drafts.calls == []

    form = Press("reason:error-7", channel=FACTORY)
    typed = {"type": 4, "custom_id": "x", "value": "Not worth it"}
    form.data["components"] = [{"type": 1, "components": [typed]}]
    await world.bot.on_interaction(form)
    assert world.drafts.calls == [("reject", "error-7", "Not worth it")]
    assert form.followup.sent[0][0] == "Rejected"


async def test_mute_reaches_the_draft(world):
    press = Press("mute:error-7", channel=FACTORY)
    await world.bot.on_interaction(press)
    assert press.deferred and world.drafts.calls == [("mute", "error-7")]


@pytest.mark.parametrize("where", [{"user": 99, "channel": FACTORY}, {"channel": DEPLOYS}])
@pytest.mark.parametrize("button", ["approve", "reject", "reason", "mute"])
async def test_a_stranger_or_another_channel_cannot_answer_a_draft(world, button, where):
    press = Press(f"{button}:error-7", **where)
    await world.bot.on_interaction(press)
    assert not press.deferred and not press.modals and world.drafts.calls == []


@pytest.mark.parametrize("custom_id", ["mute:error-", "mute:other-7", "mute:error-7/../8"])
async def test_a_broken_draft_button_does_nothing(world, custom_id):
    press = Press(custom_id, channel=FACTORY)
    await world.bot.on_interaction(press)
    assert not press.deferred and world.drafts.calls == []


async def test_only_the_owner_can_pause(world):
    stranger = Press("", user=99, channel=FACTORY)
    await world.bot.answer_command(stranger, world.drafts.pause)
    assert world.drafts.calls == [] and stranger.answers == ["This is not for you."]
    owner = Press("", channel=FACTORY)
    await world.bot.answer_command(owner, world.drafts.pause)
    assert owner.answers == ["Paused"]


async def test_approve_passes_the_draft_on_as_it_was_posted(world):
    press = Press("approve:error-7", channel=FACTORY)
    press.message = SimpleNamespace(content="**Draft: x**")
    await world.bot.on_interaction(press)
    assert press.deferred and world.drafts.calls == [("approve", "error-7", "**Draft: x**")]


async def test_the_summary_is_posted_and_remembered(world):
    await world.bot.poll_drafts()
    assert [text for text, _ in world.channels[FACTORY].sent] == ["Summary"]
    assert ("said", "Summary") in world.drafts.calls
