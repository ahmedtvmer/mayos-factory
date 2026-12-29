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
from factory.drafts import Drafts
from factory.errors import Errors
from factory.fixes import Fixes
from factory.github import GitHub
from factory.github_app import GitHubApp
from factory.production import app_build, production_commit
from factory.sentry import Muter, Sentry, issue_link
from factory.state import State
from factory.watch import Watch


def now() -> datetime:
    return datetime.now(UTC)


def _errors(client: httpx.AsyncClient, settings: Settings, state: State) -> Errors | None:
    if settings.sentry_token is None:
        logging.getLogger("factory").warning("SENTRY_READ_TOKEN is not set: no errors from Sentry.")
        return None
    server, app = (
        Sentry(
            client,
            settings.sentry_token,
            settings.sentry_org,
            project,
            settings.sentry_environment,
            app=app,
        )
        for project, app in (
            (settings.sentry_project, False),
            (settings.sentry_app_project, True),
        )
    )

    async def newest_build() -> int:
        commit = await production_commit(client, settings.health_url)
        return await app_build(client, settings.repo, commit)

    return Errors((server, app), state, now, newest_build)


def _drafts(
    client: httpx.AsyncClient, settings: Settings, state: State
) -> tuple[Drafts, Fixes] | tuple[None, None]:
    if settings.app_id is None or settings.app_key is None:
        logging.getLogger("factory").warning("The GitHub App is not set: no drafts.")
        return None, None
    app = GitHubApp(client, settings.repo, settings.app_id, settings.app_key, now)
    token = settings.sentry_mute_token
    muter = None if token is None else Muter(client, token, settings.sentry_org)
    fixes = Fixes(app, partial(issue_link, settings.sentry_org), state, now)
    return Drafts(app, fixes, muter, state, now, settings.claude_key_ends), fixes


async def run(settings: Settings) -> None:
    async with httpx.AsyncClient(headers={"User-Agent": "mayos-factory"}) as client:
        state = State(settings.state_path)
        health = partial(production_commit, client, settings.health_url)
        watch = Watch(GitHub(client, settings.repo), health, state)
        queue = DeployQueue(settings.queue_root)
        deploys = Deploys(watch, queue, state, now)
        errors = _errors(client, settings, state)
        drafts, fixes = _drafts(client, settings, state)
        async with FactoryBot(settings, watch, deploys, errors, drafts, fixes) as bot:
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
