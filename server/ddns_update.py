#!/usr/bin/env python3
"""Point de.bortmc.de (Cloudflare, DNS-only) at this home connection's
current public IPv4. Run it when your ISP changes your IP, or schedule
it hourly (Task Scheduler) for the home-server setup.

Needs a Cloudflare API token with Zone.DNS Edit permission for bortmc.de:
  Environment variables: CF_API_TOKEN, CF_ZONE_ID
  (Cloudflare dashboard -> My Profile -> API Tokens -> Create Token)
Usage:  py ddns_update.py [--name de.bortmc.de]
"""
import argparse
import json
import os
import sys
import urllib.request

API = "https://api.cloudflare.com/client/v4"


def cf(token: str, method: str, path: str, payload: dict | None = None) -> dict:
    req = urllib.request.Request(
        API + path,
        data=json.dumps(payload).encode() if payload else None,
        headers={"Authorization": f"Bearer {token}",
                 "Content-Type": "application/json"},
        method=method,
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode())


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--name", default="de.bortmc.de")
    args = ap.parse_args()

    token = os.environ.get("CF_API_TOKEN")
    zone = os.environ.get("CF_ZONE_ID")
    if not token or not zone:
        print("Set CF_API_TOKEN and CF_ZONE_ID first (see docstring).")
        return 2

    with urllib.request.urlopen("https://api.ipify.org", timeout=15) as resp:
        my_ip = resp.read().decode().strip()

    records = cf(token, "GET",
                 f"/zones/{zone}/dns_records?type=A&name={args.name}")["result"]
    payload = {"type": "A", "name": args.name, "content": my_ip, "proxied": False}
    if records:
        cf(token, "PUT", f"/zones/{zone}/dns_records/{records[0]['id']}", payload)
        print(f"{args.name} updated -> {my_ip}")
    else:
        cf(token, "POST", f"/zones/{zone}/dns_records", payload)
        print(f"{args.name} created -> {my_ip}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
