"""Settings, read once from the environment and checked before the bot starts."""

from __future__ import annotations

import base64
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

MIN_POLL_SECONDS = 300


class ConfigError(ValueError):
    """A setting is missing or can't be used. Never contains the value."""


@dataclass(frozen=True)
class Settings:
    discord_token: str = field(repr=False)
    owner_id: int
    factory_channel_id: int
    deploys_channel_id: int
    queue_root: Path
    state_path: Path
    repo: str
    health_url: str
    poll_seconds: int
    # Without a token the bot runs, but sees no errors.
    sentry_token: str | None = field(repr=False)
    sentry_org: str
    sentry_project: str
    sentry_app_project: str
    sentry_environment: str
    # Without the App the bot still reports problems, but writes no drafts.
    app_id: str | None
    app_key: str | None = field(repr=False)
    sentry_mute_token: str | None = field(repr=False)
    # When Claude's key on GitHub ends. The daily summary warns two weeks before.
    claude_key_ends: date | None


def _required(env: Mapping[str, str], name: str) -> str:
    value = env.get(name, "").strip()
    if not value:
        raise ConfigError(f"{name} is not set.")
    return value


def _discord_id(env: Mapping[str, str], name: str) -> int:
    value = _required(env, name)
    if not value.isdecimal() or int(value) == 0:
        raise ConfigError(f"{name} must be a Discord id: digits only.")
    return int(value)


def _poll_seconds(env: Mapping[str, str]) -> int:
    value = env.get("FACTORY_POLL_SECONDS", "").strip() or str(MIN_POLL_SECONDS)
    if not value.isdecimal() or int(value) < MIN_POLL_SECONDS:
        raise ConfigError(f"FACTORY_POLL_SECONDS must be {MIN_POLL_SECONDS} or more.")
    return int(value)


def _date(env: Mapping[str, str], name: str) -> date | None:
    value = env.get(name, "").strip()
    try:
        return date.fromisoformat(value) if value else None
    except ValueError:
        raise ConfigError(f"{name} must be a date like 2027-01-31.") from None


def _app_key(env: Mapping[str, str]) -> str | None:
    """The App's key file, kept on one line as base64."""
    value = env.get("FACTORY_APP_KEY", "").strip()
    if not value:
        return None
    try:
        key = base64.b64decode(value, validate=True).decode("ascii")
    except ValueError:
        key = ""
    if "PRIVATE KEY" not in key:
        raise ConfigError("FACTORY_APP_KEY must be the App's key file as base64.")
    return key


def load_settings(env: Mapping[str, str]) -> Settings:
    def optional(name: str, default: str) -> str:
        return env.get(name, "").strip() or default

    return Settings(
        discord_token=_required(env, "DISCORD_BOT_TOKEN"),
        owner_id=_discord_id(env, "FACTORY_OWNER_DISCORD_ID"),
        factory_channel_id=_discord_id(env, "FACTORY_CHANNEL_ID"),
        deploys_channel_id=_discord_id(env, "DEPLOYS_CHANNEL_ID"),
        queue_root=Path(optional("FACTORY_QUEUE_ROOT", "/queue")),
        state_path=Path(optional("FACTORY_STATE_PATH", "/data/factory.db")),
        repo=optional("FACTORY_REPO", "ahmedtvmer/MAYOS"),
        health_url=optional("FACTORY_HEALTH_URL", "https://api.mayos.online/healthz"),
        poll_seconds=_poll_seconds(env),
        sentry_token=optional("SENTRY_READ_TOKEN", "") or None,
        sentry_org=optional("FACTORY_SENTRY_ORG", "mayos"),
        sentry_project=optional("FACTORY_SENTRY_PROJECT", "mayos-api"),
        sentry_app_project=optional("FACTORY_SENTRY_APP_PROJECT", "mayos-app"),
        sentry_environment=optional("FACTORY_SENTRY_ENVIRONMENT", "production"),
        app_id=optional("FACTORY_APP_ID", "") or None,
        app_key=_app_key(env),
        sentry_mute_token=optional("SENTRY_MUTE_TOKEN", "") or None,
        claude_key_ends=_date(env, "FACTORY_CLAUDE_KEY_ENDS"),
    )
