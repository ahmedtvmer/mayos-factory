# MAYOS factory

A small Discord bot that watches [MAYOS](https://github.com/ahmedtvmer/MAYOS) and asks its owner before anything ships.

- In **#factory** it says when MAYOS's `master` breaks, with the first failing test, and when it is fixed.
- There it also says when a server or app error repeats (3 times, or 2 Players, within an hour) or comes back after a fix. Each error is said once. App errors that only come from versions older than production's are left out.
- In **#deploys** it says when a tested version is ready, with a **Deploy** button. Deploy asks once more, checks everything again, and then posts the result.

It never deploys by itself. It obeys one Discord account, accepts no incoming connections, and cannot read MAYOS's data. Its Sentry token can only read errors, which MAYOS has already cleaned of personal details.

A version has no button when the server can't finish it alone: the app, the website, the exercise or food library, the deploy files or the structure of the database changed. Those go out from the PC.

## Set up Discord, once

1. Open <https://discord.com/developers/applications>, choose **New Application** and name it.
2. Under **Bot**, choose **Reset Token**. Keep the token for the server's `.env` file. Never paste it in a chat.
3. Under **Bot**, turn **Public Bot** off. The bot needs none of the "privileged intents".
4. Under **OAuth2**, tick `bot`, then the permissions **View Channels** and **Send Messages**. Open the link it makes and add the bot to your server.
5. Create two private channels, `#factory` and `#deploys`, and add the bot to both.
6. In Discord's settings, under **Advanced**, turn on **Developer Mode**. Right-click yourself and each channel, and choose **Copy ID**.

## Set up Sentry, once

1. In Sentry, open **Settings**, then **Custom Integrations**, and choose **Create New Integration**, then **Internal Integration**.
2. Name it, and under **Permissions** set only **Issue & Event** to **Read**. Leave everything else at **No Access**.
3. Save, then create a token. Keep it for the server's `.env` file. Never paste it in a chat.

Without the token the bot still runs, but it can't see errors.

## Set up drafts, once

For each problem the bot reports, a run on GitHub reads the error and MAYOS's code and posts a short draft with **Approve**, **Reject** and **Mute** buttons. At most 5 a day. `/pause` stops new runs, and `/resume` continues with the waiting ones. `.github/workflows/draft.yml` can only read, and MAYOS calls it pinned to an exact version.

1. Create a GitHub App without a webhook, installed on MAYOS only, with these repository permissions: **Actions**, **Contents**, **Issues** and **Pull requests** read and write, **Checks** read. Put its App ID and its key file (`base64 -w0 key.pem`) in the server's `.env` file.
2. In Sentry, make a second internal integration with only **Issue & Event: Write**, for Mute. It stays on the server.
3. In MAYOS's GitHub settings, create the environment `factory`, limited to `master`, with the secrets `CLAUDE_CODE_OAUTH_TOKEN` (from `claude setup-token`), `SENTRY_READ_TOKEN` and `DRAFT_WEBHOOK`.
4. Give the bot **Manage Webhooks** on `#factory`. It then makes the address for `DRAFT_WEBHOOK` itself: run `python -m factory.make_webhook` in its container and pipe the output into `gh secret set`.

Without the App the bot still runs, but writes no drafts.

## Fixes

**Approve** makes a MAYOS issue from the draft and starts a fix run, at most 3 a day and one at a time:

1. **Write:** Claude (Opus) writes the fix and a test. It can run tests and nothing else, and can't change any repository.
2. **Test:** a job without any secret checks that the new test fails without the fix and passes with it.
3. **Review:** a second Claude run, which can only read, says "merge" or "fix first". One correction round is allowed.
4. **Open:** a job without Claude checks the changed files against the forbidden list in `runs/fix.py` and opens the pull request as the App.

The bot says "Ready" once MAYOS's full tests pass on the pull request. Merging and deploying stay with the owner. A fix that can't be finished gets the label `factory-blocked` and the step where it stopped. When Claude finds nothing to fix, it changes nothing and its reason goes on the issue. The patch and the review notes pass between the jobs as artifacts that are kept for one day. They hold only what the public pull request would show.

To practise, plant a bug on a MAYOS branch named `practice/...` and open a pull request that is never merged. A fix for its failing test starts from that branch, and its own pull request goes to master, where the bug and its repair cancel out.

This needs two more secrets in MAYOS's `factory` environment: `FACTORY_APP_ID` and `FACTORY_APP_KEY` (the key file as it is).

## Daily summary, track record and auto

Every morning the bot says in **#factory** what it did since the last summary and how many drafts and fixes are left today. `/status` says the same at any time. Set `FACTORY_CLAUDE_KEY_ENDS` in the server's `.env` file, and the summary warns two weeks before Claude's key ends. After each summary the bot keeps a second copy of its own small database beside the first.

For errors (server and app together) and for failed tests it counts the approved fixes in a row that were merged unchanged and held. A fix that stopped, was changed, was closed without merging, was reverted, or whose problem came back sets the count to 0. A run in which Claude found nothing to fix doesn't count.

From 10 in a row the owner can switch a kind on with `/auto`. Its fixes then start without **Approve**. Nothing switches this on by itself, and the first fix that doesn't hold switches it off. Merging and deploying always stay with the owner.

## Set up the server, once

Run these on the server as its administrator:

```bash
sudo useradd --system --no-create-home --shell /usr/sbin/nologin factory
sudo install -d -o root -g root -m 0755 /opt/factory
sudo install -d -o deploy -g deploy -m 0755 /opt/factory/app
sudo install -d -o factory -g factory -m 0700 /opt/factory/data
sudo install -o root -g root -m 0600 /dev/null /opt/factory/.env
id -u factory; id -g factory
sudo nano /opt/factory/.env
```

`/opt/factory/.env` holds these lines:

```text
FACTORY_UID=
FACTORY_GID=
DISCORD_BOT_TOKEN=
FACTORY_OWNER_DISCORD_ID=
FACTORY_CHANNEL_ID=
DEPLOYS_CHANNEL_ID=
SENTRY_READ_TOKEN=
FACTORY_APP_ID=
FACTORY_APP_KEY=
SENTRY_MUTE_TOKEN=
```

Then install MAYOS's deploy queue: see "Factory deploy queue" in MAYOS's `docs/DEPLOYMENT.md`. If `/opt/mayos/src` already exists, skip its `git clone` line.

## Start or update the bot

From a clean checkout of `master`:

```bash
FACTORY_DEPLOY_HOST=deploy@203.0.113.10 scripts/deploy.sh
```

To stop it, run `sudo docker compose -p factory down` on the server. MAYOS is not affected.

## Tests

`ruff check .`, `pytest -q` and `python scripts/check_public_repo.py`. GitHub runs all three on every pull request.
