"""The Discord connection. It posts messages and passes the owner's taps on; it decides nothing."""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Awaitable, Callable
from functools import partial
from typing import Literal

import discord

from factory.config import Settings
from factory.deploys import Deploys, Reply
from factory.drafts import Drafts
from factory.errors import Errors
from factory.fixes import Fixes
from factory.messages import Message
from factory.watch import Watch

logger = logging.getLogger("factory")

TICK_SECONDS = 15
MAX_LENGTH = 2000
NO_PINGS = discord.AllowedMentions.none()
_DEPLOY_ID = re.compile(r"(deploy|confirm|cancel):([0-9a-f]{40})")
_DRAFT_ID = re.compile(r"(approve|reject|reason|mute):((?:error|test)-[0-9]{1,20})")


def _view(*buttons: tuple[str, discord.ButtonStyle, str]) -> discord.ui.View:
    # The ids carry everything, so a button still works after the bot restarts.
    view = discord.ui.View(timeout=None)
    for label, style, custom_id in buttons:
        view.add_item(discord.ui.Button(label=label, style=style, custom_id=custom_id))
    return view


def _ask_reason(signal: str) -> discord.ui.Modal:
    modal = discord.ui.Modal(title="Reject this draft", custom_id=f"reason:{signal}")
    modal.add_item(discord.ui.TextInput(label="Why?", max_length=500))
    return modal


def _typed(data: object) -> str:
    """The first text typed into a form, wherever Discord nests it."""
    if isinstance(data, dict):
        if isinstance(data.get("value"), str):
            return data["value"]
        inside = [data.get("components"), data.get("component")]
    else:
        inside = data if isinstance(data, list) else []
    return next((text for part in inside if (text := _typed(part))), "")


async def forever(step: Callable[[], Awaitable[None]], seconds: float) -> None:
    while True:
        try:
            await step()
        except Exception as error:  # one bad round must not end the bot
            logger.error("%s failed: %s", step.__name__, type(error).__name__)
        await asyncio.sleep(seconds)


class FactoryBot(discord.Client):
    def __init__(
        self,
        settings: Settings,
        watch: Watch,
        deploys: Deploys,
        errors: Errors | None = None,
        drafts: Drafts | None = None,
        fixes: Fixes | None = None,
    ) -> None:
        super().__init__(intents=discord.Intents(guilds=True), allowed_mentions=NO_PINGS)
        self._settings = settings
        self._watch = watch
        self._deploys = deploys
        self._errors = errors
        self._drafts = drafts
        self._fixes = fixes
        self._commands = discord.app_commands.CommandTree(self)
        self._loops: list[asyncio.Task[None]] = []

    async def setup_hook(self) -> None:
        self._loops = [
            asyncio.create_task(forever(self.poll, self._settings.poll_seconds)),
            asyncio.create_task(forever(self.tick, TICK_SECONDS)),
        ]
        if self._errors is not None:
            step = forever(self.poll_errors, self._settings.poll_seconds)
            self._loops.append(asyncio.create_task(step))

        if self._drafts is not None:
            step = forever(self.poll_drafts, self._settings.poll_seconds)
            self._loops.append(asyncio.create_task(step))
            self._add_commands(self._drafts)
            await self._commands.sync()

    def _add_commands(self, drafts: Drafts) -> None:
        @self._commands.command(description="Start nothing new until /resume")
        async def pause(interaction: discord.Interaction) -> None:
            await self.answer_command(interaction, drafts.pause)

        @self._commands.command(description="Work on waiting problems again")
        async def resume(interaction: discord.Interaction) -> None:
            await self.answer_command(interaction, drafts.resume)

        @self._commands.command(description="What I did, what is left today, and the track record")
        async def status(interaction: discord.Interaction) -> None:
            await self.answer_command(interaction, drafts.status)

        @self._commands.command(description="Start fixes of one kind without Approve")
        async def auto(
            interaction: discord.Interaction, kind: Literal["error", "test"], on: bool
        ) -> None:
            await self.answer_command(interaction, partial(drafts.auto, kind, on))

    async def answer_command(
        self, interaction: discord.Interaction, act: Callable[[], Reply]
    ) -> None:
        if not self._allowed(interaction, self._settings.factory_channel_id):
            await interaction.response.send_message("This is not for you.", ephemeral=True)
            return
        await interaction.response.send_message(act().text, allowed_mentions=NO_PINGS)

    async def poll(self) -> None:
        await self._say(await self._watch.poll(), self._watch.said)

    async def poll_errors(self) -> None:
        await self._say(await self._errors.poll(), self._errors.said)

    async def poll_drafts(self) -> None:
        await self._say(await self._drafts.poll(), self._drafts.said)
        if self._fixes is not None:
            await self._say(await self._fixes.poll(), self._fixes.said)
        await self._say(self._drafts.summary(), self._drafts.said)

    async def tick(self) -> None:
        await self._say(await self._deploys.tick(), self._deploys.said)

    async def _say(self, found: list[Message], said: Callable[[Message], None]) -> None:
        for message in found:
            await self._post(message)
            said(message)
            if message.signal is not None and self._drafts is not None:
                self._drafts.add(message.signal)

    async def _post(self, message: Message) -> None:
        ids = {
            "factory": self._settings.factory_channel_id,
            "deploys": self._settings.deploys_channel_id,
        }
        extra = {}
        if message.deploy_sha:
            button = ("Deploy", discord.ButtonStyle.primary, f"deploy:{message.deploy_sha}")
            extra["view"] = _view(button)
        channel = self.get_partial_messageable(ids[message.channel])
        await channel.send(message.text[:MAX_LENGTH], allowed_mentions=NO_PINGS, **extra)

    def _allowed(self, interaction: discord.Interaction, channel_id: int) -> bool:
        if interaction.user.id == self._settings.owner_id and interaction.channel_id == channel_id:
            return True
        logger.warning("Ignored a button press: wrong person or wrong channel.")
        return False

    async def on_interaction(self, interaction: discord.Interaction) -> None:
        custom_id = str((interaction.data or {}).get("custom_id", ""))
        if found := _DEPLOY_ID.fullmatch(custom_id):
            if self._allowed(interaction, self._settings.deploys_channel_id):
                await self._on_deploy(interaction, *found.groups())
            return
        found = _DRAFT_ID.fullmatch(custom_id)
        if found is None or self._drafts is None:
            return
        if self._allowed(interaction, self._settings.factory_channel_id):
            await self._on_draft(interaction, *found.groups())

    async def _on_deploy(self, interaction: discord.Interaction, action: str, sha: str) -> None:
        # Discord waits only 3 seconds, and the checks can take longer.
        await interaction.response.defer(thinking=True)
        reply = await self._act(action, sha)
        extra = {}
        if reply.buttons == "confirm":
            extra["view"] = _view(
                ("Confirm", discord.ButtonStyle.danger, f"confirm:{sha}"),
                ("Cancel", discord.ButtonStyle.secondary, f"cancel:{sha}"),
            )
        await self._reply(interaction, reply, **extra)

    async def _on_draft(self, interaction: discord.Interaction, action: str, signal: str) -> None:
        if action == "reject":
            # The answer comes back as another interaction, named reason:<signal>.
            await interaction.response.send_modal(_ask_reason(signal))
            return
        await interaction.response.defer(thinking=True)
        if action == "approve":
            draft = interaction.message.content if interaction.message else ""
            reply = await self._drafts.approve(signal, draft)
        elif action == "reason":
            reply = self._drafts.reject(signal, _typed(interaction.data))
        else:
            reply = await self._drafts.mute(signal)
        await self._reply(interaction, reply)

    async def _reply(
        self, interaction: discord.Interaction, reply: Reply, **extra: discord.ui.View
    ) -> None:
        await interaction.followup.send(
            reply.text[:MAX_LENGTH], allowed_mentions=NO_PINGS, **extra
        )

    async def _act(self, action: str, sha: str) -> Reply:
        if action == "deploy":
            return await self._deploys.ask(sha)
        if action == "confirm":
            return await self._deploys.confirm(sha)
        return self._deploys.cancel(sha)
