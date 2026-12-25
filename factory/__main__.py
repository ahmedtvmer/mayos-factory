"""Start the bot: python -m factory"""

from __future__ import annotations

import asyncio
import logging
import os
import sys
from datetime import UTC, datetime
from functools import partial

import discord
import httpx

from factory.bot import FactoryBot
from factory.config import ConfigError, Settings, load_settings
from factory.deploy_queue import DeployQueue
from factory.deploys import Deploys
from factory.github import GitHub
from factory.production import production_commit
from factory.state import State
from factory.watch import Watch


async def run(settings: Settings) -> None:
    async with httpx.AsyncClient(headers={"User-Agent": "mayos-factory"}) as client:
        state = State(settings.state_path)
        health = partial(production_commit, client, settings.health_url)
        watch = Watch(GitHub(client, settings.repo), health, state)
        queue = DeployQueue(settings.queue_root)
        deploys = Deploys(watch, queue, state, lambda: datetime.now(UTC))
        async with FactoryBot(settings, watch, deploys) as bot:
            await bot.start(settings.discord_token)


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    try:
        asyncio.run(run(load_settings(os.environ)))
    except ConfigError as error:
        print(f"Can't start: {error}", file=sys.stderr)
        return 1
    except discord.LoginFailure:
        print("Can't start: Discord refused the bot token.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
