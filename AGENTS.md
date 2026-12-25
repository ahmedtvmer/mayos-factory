# Agent rules

Rules for coding agents working in `mayos-factory`.

## This repository is public

Never commit server addresses, Discord ids, email addresses, tokens, keys or Player data. Never print secrets or environment variables.

## What the bot may never do

- Listen for incoming connections, use the Docker socket or `sudo`, or read MAYOS's data.
- Obey anyone but the owner's Discord account.
- Deploy by itself. It only writes a request to the deploy queue after the owner confirms.

## Tests

- Every change comes with tests under `tests/`. Write the test first.
- Tests never contact Discord, GitHub or a server.
- `ruff check .`, `pytest -q` and `python scripts/check_public_repo.py` must pass.

## Writing

Plain English in code, messages and documentation. Keep the bot small.
