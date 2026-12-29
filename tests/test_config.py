"""Settings come from the environment and are checked before the bot starts."""

import base64
from pathlib import Path

import pytest

from factory.config import ConfigError, load_settings

ENV = {
    "DISCORD_BOT_TOKEN": "t",
    "FACTORY_OWNER_DISCORD_ID": "1",
    "FACTORY_CHANNEL_ID": "2",
    "DEPLOYS_CHANNEL_ID": "3",
}


def test_reads_settings_with_defaults():
    s = load_settings(ENV)
    assert (s.discord_token, s.owner_id) == ("t", 1)
    assert (s.factory_channel_id, s.deploys_channel_id) == (2, 3)
    assert (s.poll_seconds, s.repo) == (300, "ahmedtvmer/MAYOS")
    assert (s.queue_root, s.state_path) == (Path("/queue"), Path("/data/factory.db"))
    assert s.health_url == "https://api.mayos.online/healthz"


@pytest.mark.parametrize("name", sorted(ENV))
@pytest.mark.parametrize("blank", [None, "", "  "])
def test_missing_setting_is_named(name, blank):
    env = {k: v for k, v in ENV.items() if k != name}
    if blank is not None:
        env[name] = blank
    with pytest.raises(ConfigError, match=name):
        load_settings(env)


@pytest.mark.parametrize("name", sorted(set(ENV) - {"DISCORD_BOT_TOKEN"}))
@pytest.mark.parametrize("value", ["abc", "-5", "0", "1.5"])
def test_ids_must_be_discord_ids(name, value):
    with pytest.raises(ConfigError, match=name):
        load_settings({**ENV, name: value})


def test_token_never_shows_in_repr():
    assert "secret-token" not in repr(load_settings({**ENV, "DISCORD_BOT_TOKEN": "secret-token"}))


@pytest.mark.parametrize("value", ["60", "299", "soon"])
def test_polling_faster_than_five_minutes_is_refused(value):
    with pytest.raises(ConfigError, match="FACTORY_POLL_SECONDS"):
        load_settings({**ENV, "FACTORY_POLL_SECONDS": value})


def test_slower_polling_is_allowed():
    assert load_settings({**ENV, "FACTORY_POLL_SECONDS": "600"}).poll_seconds == 600


def test_sentry_is_optional_and_its_token_never_shows():
    assert load_settings(ENV).sentry_token is None
    s = load_settings({**ENV, "SENTRY_READ_TOKEN": "secret-token"})
    assert s.sentry_token == "secret-token" and "secret-token" not in repr(s)
    assert (s.sentry_org, s.sentry_project) == ("mayos", "mayos-api")
    assert s.sentry_app_project == "mayos-app"
    assert s.sentry_environment == "production"


def test_the_app_key_is_read_from_base64_and_never_shown():
    key = "-----BEGIN RSA PRIVATE" + " KEY-----\nabc"
    encoded = base64.b64encode(key.encode()).decode()
    s = load_settings({**ENV, "FACTORY_APP_ID": "5", "FACTORY_APP_KEY": encoded})
    assert s.app_key == key and s.app_id == "5" and "abc" not in repr(s)


@pytest.mark.parametrize("value", ["not base64!", "aGVsbG8="])
def test_a_wrong_app_key_is_refused_without_showing_it(value):
    with pytest.raises(ConfigError) as caught:
        load_settings({**ENV, "FACTORY_APP_KEY": value})
    assert value not in str(caught.value)
