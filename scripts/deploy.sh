#!/usr/bin/env bash
# Send this commit to the server and start it.
# Usage: FACTORY_DEPLOY_HOST=deploy@203.0.113.10 scripts/deploy.sh
set -euo pipefail
cd "$(dirname "$0")/.."

host="${FACTORY_DEPLOY_HOST:?Set FACTORY_DEPLOY_HOST to user@server.}"
if [[ -n "$(git status --porcelain)" ]]; then
  echo "Refused: there are uncommitted changes." >&2
  exit 1
fi
git fetch --quiet origin master
commit="$(git rev-parse HEAD)"
if ! git merge-base --is-ancestor "$commit" origin/master; then
  echo "Refused: this commit is not on master." >&2
  exit 1
fi

git archive --format=tar "$commit" | ssh "$host" '
  set -eu
  cd /opt/factory/app
  find . -mindepth 1 -delete
  tar -x
  sudo docker compose --env-file /opt/factory/.env up -d --build --remove-orphans
  sudo docker compose --env-file /opt/factory/.env ps
'
echo "Sent ${commit:0:8}."
