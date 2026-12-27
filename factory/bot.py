"""The Discord connection. It posts messages and passes the owner's taps on; it decides nothing."""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Awaitable, Callable

import discord

from factory.config import Settings
from factory.deploys import Deploys, Reply
from factory.errors import Errors
from factory.messages import Message
from factory.watch import Watch

logger = logging.getLogger("factory")

TICK_SECONDS = 15
MAX_LENGTH = 2000
NO_PINGS = discord.AllowedMentions.none()
_BUTTON_ID = re.compile(r"(deploy|confirm|cancel):([0-9a-f]{40})")


def _view(*buttons: tuple[str, discord.ButtonStyle, str]) -> discord.ui.View:
    # The ids carry everything, so a button still works after the bot restarts.
    view = discord.ui.View(timeout=None)
    for label, style, custom_id in buttons:
        view.add_item(discord.ui.Button(label=label, style=style, custom_id=custom_id))
    return view


async def forever(step: Callable[[], Awaitable[None]], seconds: float) -> None:
    while True:
        try:
            await step()
        except Exception as error:  # one bad round must not end the bot
            logger.error("%s failed: %s", step.__name__, type(error).__name__)
        await asyncio.sleep(seconds)


class FactoryBot(discord.Client):
    def __init__(
        self, settings: Settings, watch: Watch, deploys: Deploys, errors: Errors | None = None
    ) -> None:
        super().__init__(intents=discord.Intents(guilds=True), allowed_mentions=NO_PINGS)
        self._settings = settings
        self._watch = watch
        self._deploys = deploys
        self._errors = errors
        self._loops: list[asyncio.Task[None]] = []

    async def setup_hook(self) -> None:
        self._loops = [
            asyncio.create_task(forever(self.poll, self._settings.poll_seconds)),
            asyncio.create_task(forever(self.tick, TICK_SECONDS)),
        ]
        if self._errors is not None:
            step = forever(self.poll_errors, self._settings.poll_seconds)
            self._loops.append(asyncio.create_task(step))

    async def poll(self) -> None:
        for message in await self._watch.poll():
            await self._post(message)
            self._watch.said(message)

    async def poll_errors(self) -> None:
        for message in await self._errors.poll():
            await self._post(message)
            self._errors.said(message)

    async def tick(self) -> None:
        for message in await self._deploys.tick():
            await self._post(message)
            self._deploys.said(message)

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

    async def on_interaction(self, interaction: discord.Interaction) -> None:
        if (
            interaction.user.id != self._settings.owner_id
            or interaction.channel_id != self._settings.deploys_channel_id
        ):
            logger.warning("Ignored a button press: wrong person or wrong channel.")
            return
        found = _BUTTON_ID.fullmatch(str((interaction.data or {}).get("custom_id", "")))
        if found is None:
            return
        # Discord waits only 3 seconds, and the checks can take longer.
        await interaction.response.defer(thinking=True)
        action, sha = found.groups()
        reply = await self._act(action, sha)
        extra = {}
        if reply.buttons == "confirm":
            extra["view"] = _view(
                ("Confirm", discord.ButtonStyle.danger, f"confirm:{sha}"),
                ("Cancel", discord.ButtonStyle.secondary, f"cancel:{sha}"),
            )
        await interaction.followup.send(
            reply.text[:MAX_LENGTH], allowed_mentions=NO_PINGS, **extra
        )

    async def _act(self, action: str, sha: str) -> Reply:
        if action == "deploy":
            return await self._deploys.ask(sha)
        if action == "confirm":
            return await self._deploys.confirm(sha)
        return self._deploys.cancel(sha)
