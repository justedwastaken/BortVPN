#!/usr/bin/env bash
# Re-pull Bort ID users from the Cloudflare Worker, rebuild the server
# config, validate it, and restart the node. Run after anyone registers.
#   sudo WORKERS_URL=https://auth.bortmc.de ADMIN_TOKEN=... bash refresh-users.sh
set -euo pipefail
CONF_DIR="/etc/sing-box"
cd "$(dirname "$0")"
[ "$(id -u)" -eq 0 ] || { echo "Run as root."; exit 1; }
. "$CONF_DIR/reality.txt"

: "${WORKERS_URL:?set WORKERS_URL}"; : "${ADMIN_TOKEN:?set ADMIN_TOKEN}"
curl -fsS -H "Authorization: Bearer $ADMIN_TOKEN" \
  "$WORKERS_URL/admin/users" > users.json

python3 generate_server_config.py --users users.json \
  --private-key "$PRIVATE_KEY" --short-id "$SHORT_ID" --out "$CONF_DIR/config.json"
sing-box check -c "$CONF_DIR/config.json"
systemctl restart sing-box
echo "BortVPN users refreshed: $(python3 -c "import json;print(len(json.load(open('users.json'))))") user(s)"
