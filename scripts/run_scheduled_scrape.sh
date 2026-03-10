#!/usr/bin/env bash
set -euo pipefail

STATE="${1:-}"
PROJECT_DIR="${PROJECT_DIR:-/opt/openucc}"
ENV_FILE="${ENV_FILE:-$PROJECT_DIR/deploy/.env.prod}"
COMPOSE_FILE="${COMPOSE_FILE:-$PROJECT_DIR/deploy/compose.prod.yml}"

if [[ -z "$STATE" ]]; then
  echo "usage: $0 <STATE>" >&2
  exit 2
fi

STATE="$(echo "$STATE" | tr '[:lower:]' '[:upper:]')"

if [[ ! -f "$ENV_FILE" ]]; then
  echo "missing env file: $ENV_FILE" >&2
  exit 1
fi

set -a
source "$ENV_FILE"
set +a

heartbeat_var() {
  local phase="$1"
  local var="OPENUCC_HEARTBEAT_${phase}_URL_${STATE}"
  echo "${!var:-}"
}

ping_url() {
  local url="${1:-}"
  if [[ -n "$url" ]]; then
    curl -fsS -m 15 "$url" >/dev/null || true
  fi
}

trap 'ping_url "$(heartbeat_var FAIL)"' ERR

SINCE_ARG=()
case "$STATE" in
  CT|CO|OR|NE)
    SINCE_ARG=(--since "$(date -u -d '-3 days' +%F)")
    ;;
  WI|NM)
    ;;
  *)
    echo "unsupported scheduled state: $STATE" >&2
    exit 2
    ;;
esac

cd "$PROJECT_DIR"
ping_url "$(heartbeat_var START)"
docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" run --rm app openucc scrape "$STATE" "${SINCE_ARG[@]}"
ping_url "$(heartbeat_var SUCCESS)"
