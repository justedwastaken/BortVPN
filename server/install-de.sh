#!/usr/bin/env bash
# BortVPN — German exit node installer (Debian/Ubuntu, root, amd64/arm64)
#
#   sudo bash install-de.sh            # first run: creates keys + template users.json
#   # put real users in users.json (from the Worker: GET /admin/users), then:
#   sudo WORKERS_URL=https://auth.bortmc.de ADMIN_TOKEN=... bash install-de.sh
#
# The node itself never logs connections (sing-box log disabled).
set -euo pipefail

SINGBOX_VERSION="1.14.12"
CONF_DIR="/etc/sing-box"
PW_FILE="$CONF_DIR/ss-password.txt"
cd "$(dirname "$0")"

[ "$(id -u)" -eq 0 ] || { echo "Run as root: sudo bash install-de.sh"; exit 1; }
. /etc/os-release 2>/dev/null || true
case "${ID:-}" in debian|ubuntu) ;; *) echo "Only Debian/Ubuntu supported."; exit 1;; esac
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq && apt-get install -y -qq curl ca-certificates python3 ufw openssl >/dev/null

case "$(uname -m)" in
  x86_64) ARCH=amd64 ;; aarch64|arm64) ARCH=arm64 ;;
  *) echo "Unsupported arch: $(uname -m)"; exit 1 ;;
esac

# --- sing-box binary (pinned) --------------------------------------------
if ! sing-box version 2>/dev/null | grep -q "$SINGBOX_VERSION"; then
  echo "Installing sing-box $SINGBOX_VERSION ($ARCH)..."
  tmp="$(mktemp -d)"
  curl -fsSL -o "$tmp/sb.tgz" \
    "https://github.com/SagerNet/sing-box/releases/download/v${SINGBOX_VERSION}/sing-box-${SINGBOX_VERSION}-linux-${ARCH}.tar.gz"
  tar -xzf "$tmp/sb.tgz" -C "$tmp"
  install -m 0755 "$tmp"/sing-box-*/sing-box /usr/local/bin/sing-box
  rm -rf "$tmp"
fi

mkdir -p "$CONF_DIR"; chmod 700 "$CONF_DIR"

# --- server password (generated once, never leaves this box) -------------
if [ ! -s "$PW_FILE" ]; then
  echo "Generating server password..."
  umask 077
  python3 -c "import secrets,base64;print(base64.b64encode(secrets.token_bytes(16)).decode())" > "$PW_FILE"
fi
SS_PASSWORD="$(cat "$PW_FILE")"

# --- users (Bort IDs) ------------------------------------------------------
USERS_FILE="${USERS_FILE:-users.json}"
if [ -n "${WORKERS_URL:-}" ] && [ -n "${ADMIN_TOKEN:-}" ]; then
  echo "Fetching users from $WORKERS_URL/admin/users ..."
  curl -fsS -H "Authorization: Bearer $ADMIN_TOKEN" \
    "$WORKERS_URL/admin/users" > "$USERS_FILE"
fi
if [ ! -s "$USERS_FILE" ] || ! python3 -c "import json,sys; d=json.load(open('$USERS_FILE')); assert isinstance(d.get('users', d), list)" 2>/dev/null; then
  cat > "$USERS_FILE" <<'JSON'
[{"username": "example", "uuid": "REPLACE-WITH-REGISTERED-USER-UUID"}]
JSON
  echo "No valid users.json found — wrote a template. Fill in real Bort ID users"
  echo "(Worker: curl -H \"Authorization: Bearer TOKEN\" $WORKERS_URL/admin/users > users.json)"
  echo "then re-run this script. Keys and firewall are still applied below where possible."
fi

python3 generate_server_config.py --users "$USERS_FILE" \
  --password "$SS_PASSWORD" --out "$CONF_DIR/config.json"
sing-box check -c "$CONF_DIR/config.json"

# --- systemd ---------------------------------------------------------------
cat > /etc/systemd/system/sing-box.service <<'UNIT'
[Unit]
Description=BortVPN exit node (sing-box, no logging)
After=network.target nss-lookup.target

[Service]
User=root
ExecStart=/usr/local/bin/sing-box run -c /etc/sing-box/config.json
Restart=on-failure
RestartSec=3
LimitNOFILE=infinity

[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload
systemctl enable --now sing-box
systemctl restart sing-box

# --- firewall: SSH stays reachable, node only on 443/tcp -------------------
ufw allow OpenSSH >/dev/null 2>&1 || ufw allow 22/tcp
ufw allow 443/tcp
ufw --force enable

cat <<EOF

======================================================================
BortVPN German exit node is up (systemctl status sing-box).

CLIENT VALUES  (run once on each client PC; password stays valid
as long as $PW_FILE is kept):
  BortVPN.exe configure $SS_PASSWORD de.bortmc.de

Cloudflare DNS:
  de.bortmc.de  A  <this server's public IPv4>  Proxy OFF (grey cloud!)

After changing users, re-run: bash refresh-users.sh
======================================================================
EOF
