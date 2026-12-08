#!/bin/bash
# Copy the project to a server over SSH, build, run the tests in the image, then (re)start it.
# Usage: server/deploy.sh [ssh-host]   (default: $SURFLEX_HOST or "pc")
set -euo pipefail
cd "$(dirname "$0")/.."
HOST="${1:-${SURFLEX_HOST:-pc}}"
DIR="${SURFLEX_DIR:-Desktop/surflex}"
rsync -az --delete --exclude .git --exclude .venv --exclude __pycache__ --exclude '*.egg-info' --exclude .pytest_cache \
  --exclude server/.env --exclude server/docker-compose.override.yml --exclude server/cache --exclude server/uploads \
  --exclude macos/.build --exclude macos/dist --exclude mobile ./ "$HOST:$DIR/"
ssh "$HOST" "cd ~/$DIR/server && docker compose build -q && {
  docker run --rm --network none --entrypoint python surflex-api -m pytest -q -p no:cacheprovider /src/tests > /tmp/surflex-tests.log 2>&1; rc=\$?
  tail -1 /tmp/surflex-tests.log
  [ \$rc -eq 0 ] || { echo 'Tests failed, not restarting. See /tmp/surflex-tests.log on the server.'; exit 1; }
} && docker compose up -d && sleep 4 && curl -s http://127.0.0.1:\${SURFLEX_PORT:-8830}/api/v1/health; echo"
