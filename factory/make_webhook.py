"""Print the address drafts are posted to: python -m factory.make_webhook

The bot must own it, because Discord shows buttons only from a bot's own webhook.
The address is a secret. Send it straight into GitHub's secrets, never to a screen.
"""

from __future__ import annotations

import os
import sys

import httpx

API = "https://discord.com/api/v10"
NAME = "Factory drafts"


def address(client: httpx.Client, channel_id: str) -> str:
    me = client.get("/users/@me").raise_for_status().json()["id"]
    found = client.get(f"/channels/{channel_id}/webhooks").raise_for_status().json()
    hook = next((h for h in found if h.get("application_id") == me and h.get("token")), None)
    if hook is None:
        made = client.post(f"/channels/{channel_id}/webhooks", json={"name": NAME})
        hook = made.raise_for_status().json()
    return f"{API}/webhooks/{hook['id']}/{hook['token']}"


def main() -> int:
    if sys.stdout.isatty():
        print("Refused: this would show a secret. Pipe it to `gh secret set`.", file=sys.stderr)
        return 1
    headers = {"Authorization": f"Bot {os.environ['DISCORD_BOT_TOKEN']}"}
    try:
        with httpx.Client(base_url=API, headers=headers, timeout=15) as client:
            print(address(client, os.environ["FACTORY_CHANNEL_ID"]), end="")
    except httpx.HTTPStatusError as error:
        print(f"Discord said {error.response.status_code}.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
