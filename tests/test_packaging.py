"""How the bot is allowed to run on the server."""

import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).parent.parent


@pytest.fixture
def service():
    return yaml.safe_load((ROOT / "compose.yaml").read_text())["services"]["bot"]


def test_container_is_locked_down(service):
    assert service["read_only"] is True and service["cap_drop"] == ["ALL"]
    assert service["security_opt"] == ["no-new-privileges:true"]
    assert service["restart"] == "unless-stopped" and service["mem_limit"] == "256m"
    assert not {"ports", "privileged", "network_mode", "cap_add"} & set(service)
    assert "FACTORY_UID" in service["user"] and "FACTORY_GID" in service["user"]


def test_only_its_own_data_and_the_queue_are_reachable(service):
    assert service["volumes"] == [
        "/opt/factory/data:/data",
        "/opt/mayos/deploy-queue/requests:/queue/requests",
        "/opt/mayos/deploy-queue/results:/queue/results:ro",
    ]


def test_missing_settings_stop_the_start_without_a_traceback():
    env = {k: v for k, v in os.environ.items() if not k.startswith(("DISCORD_", "FACTORY_"))}
    done = subprocess.run(
        [sys.executable, "-m", "factory"], cwd=ROOT, env=env, capture_output=True, text=True
    )
    assert done.returncode == 1
    assert "DISCORD_BOT_TOKEN is not set" in done.stderr and "Traceback" not in done.stderr


def test_deploy_needs_a_host():
    env = {k: v for k, v in os.environ.items() if k != "FACTORY_DEPLOY_HOST"}
    done = subprocess.run(
        ["bash", "scripts/deploy.sh"], cwd=ROOT, env=env, capture_output=True, text=True
    )
    assert done.returncode != 0 and "FACTORY_DEPLOY_HOST" in done.stderr
