#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="${PROJECT_DIR:-/opt/openucc}"
ENV_FILE="${ENV_FILE:-$PROJECT_DIR/deploy/.env.prod}"
TMPDIR="$(mktemp -d)"
CONTAINER="openucc-restore-$(date -u +%s)"
RESTORE_DB_NAME="${RESTORE_DB_NAME:-openucc_restore}"
RESTORE_DB_USER="${RESTORE_DB_USER:-openucc_restore}"
RESTORE_DB_PASSWORD="${RESTORE_DB_PASSWORD:-openucc_restore}"
BACKUP_URI="${1:-}"

cleanup() {
  docker rm -f "$CONTAINER" >/dev/null 2>&1 || true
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

required_vars=(B2_ENDPOINT_URL B2_BUCKET BACKUP_PASSPHRASE AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY)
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

trap 'ping_url "${OPENUCC_HEARTBEAT_FAIL_URL_RESTORE:-}"' ERR

latest_backup_uri() {
  local latest
  latest="$(aws --endpoint-url "$B2_ENDPOINT_URL" s3 ls "s3://${B2_BUCKET}/postgres/nightly/" | awk '{print $4}' | sort | tail -n 1)"
  if [[ -z "$latest" ]]; then
    echo "no backup found" >&2
    exit 1
  fi
  echo "s3://${B2_BUCKET}/postgres/nightly/${latest}"
}

BACKUP_URI="${BACKUP_URI:-$(latest_backup_uri)}"
ENC_PATH="$TMPDIR/restore.dump.gpg"

ping_url "${OPENUCC_HEARTBEAT_START_URL_RESTORE:-}"

aws --endpoint-url "$B2_ENDPOINT_URL" s3 cp "$BACKUP_URI" "$ENC_PATH"

docker run -d --rm \
  --name "$CONTAINER" \
  -e POSTGRES_DB="$RESTORE_DB_NAME" \
  -e POSTGRES_USER="$RESTORE_DB_USER" \
  -e POSTGRES_PASSWORD="$RESTORE_DB_PASSWORD" \
  postgres:16-alpine >/dev/null

until docker exec "$CONTAINER" pg_isready -U "$RESTORE_DB_USER" -d "$RESTORE_DB_NAME" >/dev/null 2>&1; do
  sleep 2
done

gpg --batch --yes --decrypt --passphrase "$BACKUP_PASSPHRASE" "$ENC_PATH" | \
  docker exec -i "$CONTAINER" sh -c \
    "cat >/tmp/restore.dump && pg_restore -U '$RESTORE_DB_USER' -d '$RESTORE_DB_NAME' --clean --if-exists /tmp/restore.dump && rm /tmp/restore.dump"

counts="$(docker exec "$CONTAINER" \
  psql -U "$RESTORE_DB_USER" -d "$RESTORE_DB_NAME" -Atc \
  "SELECT jurisdiction || ':' || count(*) FROM ucc_filings WHERE jurisdiction IN ('CT','CO','OR') GROUP BY jurisdiction ORDER BY jurisdiction")"

for state in CT CO OR; do
  if ! grep -q "^${state}:[1-9]" <<<"$counts"; then
    echo "restore verification failed for ${state}" >&2
    exit 1
  fi
done

ping_url "${OPENUCC_HEARTBEAT_SUCCESS_URL_RESTORE:-}"
echo "restore drill complete"
