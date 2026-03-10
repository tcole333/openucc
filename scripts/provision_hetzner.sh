#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="${PROJECT_DIR:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
ENV_FILE="${ENV_FILE:-$PROJECT_DIR/deploy/.env.hetzner}"
CLOUD_INIT_FILE="${CLOUD_INIT_FILE:-$PROJECT_DIR/deploy/cloud-init.prod.yaml}"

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

expand_path() {
  python3 - "$1" <<'PY'
import os
import sys

print(os.path.abspath(os.path.expanduser(sys.argv[1])))
PY
}

resource_id_by_name() {
  local resource="$1"
  local name="$2"
  local json_output

  case "$resource" in
    server)
      json_output="$(hcloud server list -o json)"
      ;;
    firewall)
      json_output="$(hcloud firewall list -o json)"
      ;;
    ssh-key)
      json_output="$(hcloud ssh-key list -o json)"
      ;;
    *)
      echo "unsupported resource type: $resource" >&2
      exit 1
      ;;
  esac

  JSON_INPUT="$json_output" python3 - "$name" <<'PY'
import json
import os
import sys

target = sys.argv[1]
for item in json.loads(os.environ["JSON_INPUT"]):
    if item.get("name") == target:
        print(item.get("id"))
        raise SystemExit(0)
raise SystemExit(1)
PY
}

server_address() {
  local field="$1"
  JSON_INPUT="$(hcloud server describe "$HCLOUD_SERVER_NAME" -o json)" python3 - "$field" <<'PY'
import json
import os
import sys

field = sys.argv[1]
data = json.loads(os.environ["JSON_INPUT"])
server = data.get("server", data)

if field == "ipv4":
    print((server.get("public_net") or {}).get("ipv4", {}).get("ip", ""))
elif field == "ipv6":
    print((server.get("public_net") or {}).get("ipv6", {}).get("ip", ""))
else:
    raise SystemExit(f"unsupported field: {field}")
PY
}

detect_current_ipv4_cidr() {
  local ip
  ip="$(curl -fsS https://api.ipify.org)"
  if [[ -z "$ip" ]]; then
    echo "unable to detect current public IPv4 for SSH allowlist" >&2
    exit 1
  fi
  printf '%s/32\n' "$ip"
}

write_firewall_rules() {
  local output_file="$1"
  python3 - "$output_file" "${HCLOUD_SSH_ALLOWED_IPV4_CIDRS:-}" "${HCLOUD_SSH_ALLOWED_IPV6_CIDRS:-}" <<'PY'
import json
import sys

output_file = sys.argv[1]
ipv4_raw = sys.argv[2]
ipv6_raw = sys.argv[3]

ssh_sources = [cidr.strip() for cidr in ipv4_raw.split(",") if cidr.strip()]
ssh_sources.extend(cidr.strip() for cidr in ipv6_raw.split(",") if cidr.strip())
if not ssh_sources:
    raise SystemExit("no SSH CIDRs configured")

rules = [
    {
        "direction": "in",
        "protocol": "tcp",
        "port": "22",
        "source_ips": ssh_sources,
        "description": "Allow SSH from admin CIDRs",
    },
    {
        "direction": "in",
        "protocol": "tcp",
        "port": "80",
        "source_ips": ["0.0.0.0/0", "::/0"],
        "description": "Allow HTTP",
    },
    {
        "direction": "in",
        "protocol": "tcp",
        "port": "443",
        "source_ips": ["0.0.0.0/0", "::/0"],
        "description": "Allow HTTPS",
    },
]

with open(output_file, "w", encoding="utf-8") as handle:
    json.dump(rules, handle, indent=2)
    handle.write("\n")
PY
}

if [[ -f "$ENV_FILE" ]]; then
  set -a
  source "$ENV_FILE"
  set +a
fi

require_command hcloud
require_command python3
require_command curl
require_env HCLOUD_TOKEN
require_env HCLOUD_SERVER_NAME
require_env HCLOUD_SSH_KEY_NAME
require_env HCLOUD_SSH_PUBLIC_KEY_FILE
require_env OPENUCC_DOMAIN

HCLOUD_SERVER_TYPE="${HCLOUD_SERVER_TYPE:-cx43}"
HCLOUD_LOCATION="${HCLOUD_LOCATION:-ash}"
HCLOUD_IMAGE="${HCLOUD_IMAGE:-ubuntu-24.04}"
HCLOUD_ENABLE_BACKUP="${HCLOUD_ENABLE_BACKUP:-true}"
HCLOUD_ENABLE_DELETE_PROTECTION="${HCLOUD_ENABLE_DELETE_PROTECTION:-true}"
HCLOUD_ENABLE_REBUILD_PROTECTION="${HCLOUD_ENABLE_REBUILD_PROTECTION:-true}"
HCLOUD_FIREWALL_NAME="${HCLOUD_FIREWALL_NAME:-openucc-web}"
HCLOUD_SERVER_LABELS="${HCLOUD_SERVER_LABELS:-app=openucc,env=prod,role=api}"
HCLOUD_FIREWALL_LABELS="${HCLOUD_FIREWALL_LABELS:-app=openucc,env=prod}"
CLOUDFLARE_CREATE_DNS="${CLOUDFLARE_CREATE_DNS:-false}"

HCLOUD_SSH_PUBLIC_KEY_FILE="$(expand_path "$HCLOUD_SSH_PUBLIC_KEY_FILE")"
if [[ ! -f "$HCLOUD_SSH_PUBLIC_KEY_FILE" ]]; then
  echo "SSH public key not found: $HCLOUD_SSH_PUBLIC_KEY_FILE" >&2
  exit 1
fi

if [[ ! -f "$CLOUD_INIT_FILE" ]]; then
  echo "cloud-init file not found: $CLOUD_INIT_FILE" >&2
  exit 1
fi

if [[ -z "${HCLOUD_SSH_ALLOWED_IPV4_CIDRS:-}" ]]; then
  HCLOUD_SSH_ALLOWED_IPV4_CIDRS="$(detect_current_ipv4_cidr)"
  echo "using detected SSH IPv4 allowlist: $HCLOUD_SSH_ALLOWED_IPV4_CIDRS"
fi

if [[ "$HCLOUD_ENABLE_DELETE_PROTECTION" != "$HCLOUD_ENABLE_REBUILD_PROTECTION" ]]; then
  echo "Hetzner requires delete and rebuild protection to match; enabling both protections." >&2
  HCLOUD_ENABLE_DELETE_PROTECTION=true
  HCLOUD_ENABLE_REBUILD_PROTECTION=true
fi

ssh_key_id="$(resource_id_by_name ssh-key "$HCLOUD_SSH_KEY_NAME" || true)"
if [[ -z "$ssh_key_id" ]]; then
  ssh_key_cmd=(hcloud ssh-key create --name "$HCLOUD_SSH_KEY_NAME" --public-key-from-file "$HCLOUD_SSH_PUBLIC_KEY_FILE")
  IFS=',' read -r -a ssh_key_labels <<<"${HCLOUD_SERVER_LABELS}"
  for label in "${ssh_key_labels[@]}"; do
    [[ -n "$label" ]] || continue
    ssh_key_cmd+=(--label "$label")
  done
  "${ssh_key_cmd[@]}" >/dev/null
  echo "created SSH key: $HCLOUD_SSH_KEY_NAME"
else
  echo "SSH key already exists: $HCLOUD_SSH_KEY_NAME"
fi

firewall_id="$(resource_id_by_name firewall "$HCLOUD_FIREWALL_NAME" || true)"
if [[ -z "$firewall_id" ]]; then
  tmp_rules_file="$(mktemp)"
  trap 'rm -f "$tmp_rules_file"' EXIT
  write_firewall_rules "$tmp_rules_file"

  firewall_cmd=(hcloud firewall create --name "$HCLOUD_FIREWALL_NAME" --rules-file "$tmp_rules_file")
  IFS=',' read -r -a firewall_labels <<<"${HCLOUD_FIREWALL_LABELS}"
  for label in "${firewall_labels[@]}"; do
    [[ -n "$label" ]] || continue
    firewall_cmd+=(--label "$label")
  done
  "${firewall_cmd[@]}" >/dev/null
  echo "created firewall: $HCLOUD_FIREWALL_NAME"
else
  echo "firewall already exists: $HCLOUD_FIREWALL_NAME"
fi

server_id="$(resource_id_by_name server "$HCLOUD_SERVER_NAME" || true)"
if [[ -z "$server_id" ]]; then
  server_cmd=(
    hcloud server create
    --name "$HCLOUD_SERVER_NAME"
    --type "$HCLOUD_SERVER_TYPE"
    --image "$HCLOUD_IMAGE"
    --location "$HCLOUD_LOCATION"
    --ssh-key "$HCLOUD_SSH_KEY_NAME"
    --firewall "$HCLOUD_FIREWALL_NAME"
    --user-data-from-file "$CLOUD_INIT_FILE"
  )
  if [[ "$HCLOUD_ENABLE_BACKUP" == "true" ]]; then
    server_cmd+=(--enable-backup)
  fi
  if [[ "$HCLOUD_ENABLE_DELETE_PROTECTION" == "true" || "$HCLOUD_ENABLE_REBUILD_PROTECTION" == "true" ]]; then
    server_cmd+=(--enable-protection delete)
    server_cmd+=(--enable-protection rebuild)
  fi
  IFS=',' read -r -a server_labels <<<"${HCLOUD_SERVER_LABELS}"
  for label in "${server_labels[@]}"; do
    [[ -n "$label" ]] || continue
    server_cmd+=(--label "$label")
  done
  "${server_cmd[@]}" >/dev/null
  echo "created server: $HCLOUD_SERVER_NAME"
else
  echo "server already exists: $HCLOUD_SERVER_NAME"
fi

if [[ "$HCLOUD_ENABLE_DELETE_PROTECTION" == "true" || "$HCLOUD_ENABLE_REBUILD_PROTECTION" == "true" ]]; then
  hcloud server enable-protection "$HCLOUD_SERVER_NAME" delete rebuild >/dev/null
fi

SERVER_IPV4="$(server_address ipv4)"
SERVER_IPV6="$(server_address ipv6)"

if [[ -z "$SERVER_IPV4" ]]; then
  echo "server created but no public IPv4 was found" >&2
  exit 1
fi

echo
echo "server ready:"
echo "  name: $HCLOUD_SERVER_NAME"
echo "  ipv4: $SERVER_IPV4"
if [[ -n "$SERVER_IPV6" ]]; then
  echo "  ipv6: $SERVER_IPV6"
fi
echo "  ssh: ssh root@$SERVER_IPV4"
echo

if [[ "$CLOUDFLARE_CREATE_DNS" == "true" ]]; then
  export SERVER_IPV4 SERVER_IPV6
  "$PROJECT_DIR/scripts/configure_cloudflare_dns.sh"
fi

echo "next:"
echo "  1. ssh root@$SERVER_IPV4"
echo "  2. run: cloud-init status --wait"
echo "  3. git clone <repo-url> /opt/openucc && cd /opt/openucc"
echo "  4. cp deploy/env.prod.example deploy/.env.prod"
echo "  5. fill deploy/.env.prod and run ./scripts/deploy.sh on the host"
