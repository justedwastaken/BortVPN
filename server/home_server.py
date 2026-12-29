#!/usr/bin/env python3
"""Run the BortVPN server on your own PC (free German exit node).

Generates Reality keys on first run (stored in --data-dir, keep private),
builds the server config from users.json (logging disabled), and runs
sing-box in the foreground. Ctrl+C stops it.

Setup checklist:
  1. Router: forward TCP 443 -> this PC's local IP (same port).
  2. Cloudflare: de.bortmc.de A record -> your public IP, proxy OFF.
     Home IPs change sometimes: run ddns_update.py whenever it does
     (or schedule it; see README).
  3. Keep this PC on while others use BortVPN.

Usage:  py home_server.py [--port 443] [--host-name de.bortmc.de]
                           [--users users.json] [--data-dir DIR]
"""
import argparse
import json
import os
import secrets
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "server"))
from generate_server_config import build_server_config  # noqa: E402

CORE = ROOT / "bin" / "sing-box.exe"


def load_or_create_password(data_dir: Path) -> str:
    pw_path = data_dir / "ss-password.txt"
    if pw_path.exists():
        return pw_path.read_text(encoding="utf-8").strip()
    import base64
    password = base64.b64encode(secrets.token_bytes(16)).decode()
    data_dir.mkdir(parents=True, exist_ok=True)
    pw_path.write_text(password + "\n", encoding="utf-8")
    print(f"(server password generated -> {pw_path}; keep this file private)")
    return password


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--port", type=int, default=443)
    ap.add_argument("--host-name", default="de.bortmc.de")
    ap.add_argument("--users", default=str(Path(__file__).parent / "users.json"))
    ap.add_argument("--data-dir", default=str(
        Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "BortVPN"))
    args = ap.parse_args()
    try:
        sys.stdout.reconfigure(line_buffering=True)
    except Exception:
        pass

    if not CORE.is_file():
        print(f"sing-box core not found at {CORE} — run from the BortVPN folder.")
        return 1
    data_dir = Path(args.data_dir)
    password = load_or_create_password(data_dir)

    users = json.loads(Path(args.users).read_text(encoding="utf-8"))
    if isinstance(users, dict):
        users = users.get("users", [])
    cfg = build_server_config(users, password, args.port)
    cfg_path = data_dir / "home-server-config.json"
    cfg_path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")

    check = subprocess.run([str(CORE), "check", "-c", str(cfg_path)],
                           capture_output=True, text=True, timeout=30)
    if check.returncode != 0:
        print(check.stdout + check.stderr)
        return 1

    print("=" * 60)
    print("BortVPN home server running (no logging). Ctrl+C to stop.")
    print(f"Users loaded: {len(users)}")
    print("CLIENT VALUES (run once on each client PC):")
    print(f"  BortVPN.exe configure {password} {args.host_name} {args.port}")
    print("=" * 60)

    proc = subprocess.Popen([str(CORE), "run", "-c", str(cfg_path)])
    try:
        proc.wait()
    except KeyboardInterrupt:
        print("\nStopping...")
        proc.terminate()
        proc.wait(timeout=10)
    return 0


if __name__ == "__main__":
    sys.exit(main())
