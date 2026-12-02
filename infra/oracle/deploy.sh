#!/usr/bin/env bash
# Pull the latest code and (re)start the stack. Run from anywhere inside the repo.
set -euo pipefail

cd "$(git rev-parse --show-toplevel)"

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
