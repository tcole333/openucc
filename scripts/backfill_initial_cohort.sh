#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="${PROJECT_DIR:-/opt/openucc}"
ENV_FILE="${ENV_FILE:-$PROJECT_DIR/deploy/.env.prod}"
COMPOSE_FILE="${COMPOSE_FILE:-$PROJECT_DIR/deploy/compose.prod.yml}"
ORDER=(OR CT NE WI NM CO)

if [[ ! -f "$ENV_FILE" ]]; then
  echo "missing env file: $ENV_FILE" >&2
  exit 1
fi

cd "$PROJECT_DIR"
for state in "${ORDER[@]}"; do
  echo "backfilling $state"
  docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" run --rm app openucc scrape "$state"
done
