#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="${PROJECT_DIR:-/opt/openucc}"
ENV_FILE="${ENV_FILE:-$PROJECT_DIR/deploy/.env.prod}"
COMPOSE_FILE="${COMPOSE_FILE:-$PROJECT_DIR/deploy/compose.prod.yml}"
TMPDIR="$(mktemp -d)"
TIMESTAMP="$(date -u +%Y%m%dT%H%M%SZ)"

cleanup() {
  rm -rf "$TMPDIR"
}
trap cleanup EXIT

if [[ ! -f "$ENV_FILE" ]]; then
  echo "missing env file: $ENV_FILE" >&2
  exit 1
fi

set -a
source "$ENV_FILE"
set +a

required_vars=(POSTGRES_USER POSTGRES_DB B2_ENDPOINT_URL B2_BUCKET BACKUP_PASSPHRASE AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY)
for var in "${required_vars[@]}"; do
  if [[ -z "${!var:-}" ]]; then
    echo "missing required variable: $var" >&2
    exit 1
  fi
done

ping_url() {
  local url="${1:-}"
  if [[ -n "$url" ]]; then
    curl -fsS -m 15 "$url" >/dev/null || true
  fi
}

trap 'ping_url "${OPENUCC_HEARTBEAT_FAIL_URL_BACKUP:-}"' ERR

prune_prefix() {
  local prefix="$1"
  local keep="$2"
  mapfile -t objects < <(aws --endpoint-url "$B2_ENDPOINT_URL" s3 ls "s3://${B2_BUCKET}/${prefix}/" | awk '{print $4}' | sort)
  if (( ${#objects[@]} <= keep )); then
    return
  fi
  local delete_count=$(( ${#objects[@]} - keep ))
  for ((i = 0; i < delete_count; i++)); do
    aws --endpoint-url "$B2_ENDPOINT_URL" s3 rm "s3://${B2_BUCKET}/${prefix}/${objects[$i]}"
  done
}

cd "$PROJECT_DIR"
ping_url "${OPENUCC_HEARTBEAT_START_URL_BACKUP:-}"

DUMP_PATH="$TMPDIR/openucc_${TIMESTAMP}.dump"
ENC_PATH="${DUMP_PATH}.gpg"

docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" exec -T db \
  pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc > "$DUMP_PATH"

gpg --batch --yes --symmetric --cipher-algo AES256 --passphrase "$BACKUP_PASSPHRASE" -o "$ENC_PATH" "$DUMP_PATH"

aws --endpoint-url "$B2_ENDPOINT_URL" s3 cp "$ENC_PATH" "s3://${B2_BUCKET}/postgres/nightly/openucc_${TIMESTAMP}.dump.gpg"

if [[ "$(date -u +%u)" == "1" ]]; then
  aws --endpoint-url "$B2_ENDPOINT_URL" s3 cp \
    "$ENC_PATH" \
    "s3://${B2_BUCKET}/postgres/weekly/openucc_weekly_$(date -u +%G-W%V).dump.gpg"
fi

prune_prefix "postgres/nightly" 14
prune_prefix "postgres/weekly" 8

ping_url "${OPENUCC_HEARTBEAT_SUCCESS_URL_BACKUP:-}"
echo "backup complete"
