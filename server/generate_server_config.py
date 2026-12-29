#!/usr/bin/env python3
"""
Generate the sing-box *server* config for the German BortVPN exit node.

Protocol: Shadowsocks 2022 (2022-blake3-aes-128-gcm). Chosen over
VLESS+Reality after live testing showed Reality's handshake read breaks
when sing-box's TUN layer delivers the ClientHello in small fragments
(TLS resets for browser traffic, while the same destinations worked
over SOCKS). SS2022 reads its header with full-read loops and is
fragmentation-proof.

Input : users.json  -> [{"username": "...", "uuid": "..."}, ...]
        (only the count is used today; SS2022 authenticates by the
         shared password, which is the server credential)
Output: sing-box server config.json with logging fully disabled.

Usage:
    python3 generate_server_config.py \
        --users users.json \
        --password '<base64 16-byte SS2022 password>' \
        --out /etc/sing-box/config.json
"""

import argparse
import json
import sys

METHOD = "2022-blake3-aes-128-gcm"


def build_server_config(users, password: str, port: int = 443) -> dict:
    return {
        # No-logging: logging is disabled outright, nothing is written.
        "log": {"disabled": True},
        "dns": {
            "servers": [{"type": "local", "tag": "local-dns"}],
            "final": "local-dns",
        },
        "inbounds": [
            {
                "type": "shadowsocks",
                "tag": "ss-in",
                "listen": "::",
                "listen_port": port,
                "method": METHOD,
                "password": password,
            }
        ],
        "outbounds": [
            {"type": "direct", "tag": "direct", "domain_resolver": "local-dns"}
        ],
        "route": {"final": "direct", "default_domain_resolver": "local-dns"},
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--users", required=True, help="users.json (count only)")
    ap.add_argument("--password", required=True,
                    help="SS2022 password (base64, 16 bytes)")
    ap.add_argument("--port", type=int, default=443)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    with open(args.users, encoding="utf-8") as fh:
        users = json.load(fh)
    if isinstance(users, dict):  # tolerate {"users": [...]} wrappers
        users = users.get("users", [])

    cfg = build_server_config(users, args.password, args.port)
    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(cfg, fh, indent=2)
    print(f"wrote {args.out} (shadowsocks 2022, {len(users)} user(s) provisioned); "
          "logging: disabled")
    return 0


if __name__ == "__main__":
    sys.exit(main())
