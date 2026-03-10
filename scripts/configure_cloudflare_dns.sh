#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="${PROJECT_DIR:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
ENV_FILE="${ENV_FILE:-$PROJECT_DIR/deploy/.env.hetzner}"

require_command() {
  if ! command -v "$1" >/dev/null 2>&1; then
    echo "missing required command: $1" >&2
    exit 1
  fi
}

require_env() {
  local name="$1"
  if [[ -z "${!name:-}" ]]; then
    echo "missing required env: $name" >&2
    exit 1
  fi
}

if [[ -f "$ENV_FILE" ]]; then
  set -a
  source "$ENV_FILE"
  set +a
fi

require_command curl
require_command python3
require_env CLOUDFLARE_API_TOKEN
require_env OPENUCC_DOMAIN
require_env SERVER_IPV4

CLOUDFLARE_RECORD_NAME="${CLOUDFLARE_RECORD_NAME:-$OPENUCC_DOMAIN}"
CLOUDFLARE_PROXIED="${CLOUDFLARE_PROXIED:-false}"
CLOUDFLARE_TTL="${CLOUDFLARE_TTL:-1}"

cf_get() {
  local path="$1"
  shift
  curl -fsS -G "https://api.cloudflare.com/client/v4${path}" \
    -H "Authorization: Bearer ${CLOUDFLARE_API_TOKEN}" \
    -H "Content-Type: application/json" \
    "$@"
}

cf_write() {
  local method="$1"
  local path="$2"
  local payload="$3"
  curl -fsS -X "$method" "https://api.cloudflare.com/client/v4${path}" \
    -H "Authorization: Bearer ${CLOUDFLARE_API_TOKEN}" \
    -H "Content-Type: application/json" \
    --data "$payload"
}

zone_id="${CLOUDFLARE_ZONE_ID:-}"
if [[ -z "$zone_id" ]]; then
  require_env CLOUDFLARE_ZONE_NAME
  zone_response="$(cf_get "/zones" --data-urlencode "name=${CLOUDFLARE_ZONE_NAME}" --data-urlencode "status=active" --data-urlencode "per_page=1")"
  zone_id="$(JSON_INPUT="$zone_response" python3 - <<'PY'
import json
import os
import sys

data = json.loads(os.environ["JSON_INPUT"])
if not data.get("success"):
    errors = "; ".join(error.get("message", "unknown error") for error in data.get("errors", []))
    raise SystemExit(errors or "Cloudflare zone lookup failed")

results = data.get("result") or []
if not results:
    raise SystemExit("Cloudflare zone not found")

print(results[0]["id"])
PY
)"
fi

record_lookup="$(cf_get "/zones/${zone_id}/dns_records" --data-urlencode "type=A" --data-urlencode "name=${CLOUDFLARE_RECORD_NAME}" --data-urlencode "per_page=1")"
record_id="$(JSON_INPUT="$record_lookup" python3 - <<'PY'
import json
import os
import sys

data = json.loads(os.environ["JSON_INPUT"])
if not data.get("success"):
    errors = "; ".join(error.get("message", "unknown error") for error in data.get("errors", []))
    raise SystemExit(errors or "Cloudflare DNS lookup failed")

results = data.get("result") or []
if results:
    print(results[0]["id"])
PY
)"

payload="$(python3 - "$CLOUDFLARE_RECORD_NAME" "$SERVER_IPV4" "$CLOUDFLARE_PROXIED" "$CLOUDFLARE_TTL" <<'PY'
import json
import sys

name = sys.argv[1]
content = sys.argv[2]
proxied = sys.argv[3].lower() == "true"
ttl = int(sys.argv[4])

print(json.dumps({
    "type": "A",
    "name": name,
    "content": content,
    "ttl": ttl,
    "proxied": proxied,
}))
PY
)"

if [[ -n "$record_id" ]]; then
  response="$(cf_write PATCH "/zones/${zone_id}/dns_records/${record_id}" "$payload")"
  action="updated"
else
  response="$(cf_write POST "/zones/${zone_id}/dns_records" "$payload")"
  action="created"
fi

JSON_INPUT="$response" python3 - <<'PY'
import json
import os
import sys

data = json.loads(os.environ["JSON_INPUT"])
if not data.get("success"):
    errors = "; ".join(error.get("message", "unknown error") for error in data.get("errors", []))
    raise SystemExit(errors or "Cloudflare DNS write failed")
PY

echo "${action} Cloudflare DNS record: ${CLOUDFLARE_RECORD_NAME} -> ${SERVER_IPV4}"
