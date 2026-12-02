#!/usr/bin/env bash
# Pull the latest code and (re)start the stack. Run from anywhere inside the repo.
set -euo pipefail

cd "$(git rev-parse --show-toplevel)"

# Don't run alongside an automatic update (auto-update.sh holds this lock and calls us).
if [[ -z "${STOCKSCREENER_DEPLOY_LOCK_HELD:-}" ]]; then
  lock_dir="${XDG_STATE_HOME:-$HOME/.local/state}/stockscreener"
  mkdir -p "$lock_dir"
  exec 9>"$lock_dir/deploy.lock"
  if ! flock -n 9; then
    echo "An update is already running. Wait for it, or follow it with:" >&2
    echo "  journalctl -u stockscreener-update -f" >&2
    exit 1
  fi
fi

if [[ ! -f .env ]]; then
  echo "Missing .env. Copy .env.example to .env and fill it in first." >&2
  exit 1
fi

echo "==> Pulling latest code"
git pull --ff-only

echo "==> Building and starting containers"
docker compose -f infra/docker-compose.yml --env-file .env up -d --build --remove-orphans

echo "==> Cleaning up old images"
docker image prune -f >/dev/null

docker compose -f infra/docker-compose.yml --env-file .env ps
