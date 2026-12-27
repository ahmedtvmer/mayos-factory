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
from factory.errors import Errors
from factory.github import GitHub
from factory.production import production_commit
from factory.sentry import Sentry
from factory.state import State
from factory.watch import Watch


def now() -> datetime:
    return datetime.now(UTC)


def _errors(client: httpx.AsyncClient, settings: Settings, state: State) -> Errors | None:
    if settings.sentry_token is None:
        logging.getLogger("factory").warning("SENTRY_READ_TOKEN is not set: no server errors.")
        return None
    sentry = Sentry(
        client,
        settings.sentry_token,
        settings.sentry_org,
        settings.sentry_project,
        settings.sentry_environment,
    )
    return Errors(sentry, state, now)


async def run(settings: Settings) -> None:
    async with httpx.AsyncClient(headers={"User-Agent": "mayos-factory"}) as client:
        state = State(settings.state_path)
        health = partial(production_commit, client, settings.health_url)
        watch = Watch(GitHub(client, settings.repo), health, state)
        queue = DeployQueue(settings.queue_root)
        deploys = Deploys(watch, queue, state, now)
        async with FactoryBot(settings, watch, deploys, _errors(client, settings, state)) as bot:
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
