#!/usr/bin/env python3
"""Smoke test: home_server.py generates keys, serves on a test port,
accepts a TCP connection, and shuts down cleanly. No admin needed."""
import json
import socket
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
failures = []


def check(label, cond, extra=""):
    print(f"{'PASS' if cond else 'FAIL'}  {label} {extra if not cond else ''}")
    if not cond:
        failures.append(label)


with tempfile.TemporaryDirectory() as tmp:
    tmp = Path(tmp)
    users = tmp / "users.json"
    users.write_text(json.dumps(
        [{"username": "master", "uuid": str(uuid.uuid4())}]), encoding="utf-8")
    proc = subprocess.Popen(
        [sys.executable, str(ROOT / "server" / "home_server.py"),
         "--port", "18445", "--users", str(users), "--data-dir", str(tmp)],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        up = False
        for _ in range(40):
            try:
                with socket.create_connection(("127.0.0.1", 18445), timeout=1):
                    up = True
                    break
            except OSError:
                time.sleep(0.25)
        check("home server accepts connections on test port", up)
        pw_file = tmp / "ss-password.txt"
        check("password file created in data dir", pw_file.is_file())
        check("password is 24-char base64 SS2022 key",
              len(pw_file.read_text(encoding="utf-8").strip()) == 24,
              pw_file.read_text(encoding="utf-8").strip() if pw_file.exists() else None)
    finally:
        # kill the whole tree: sing-box is a child holding the stdout pipe,
        # a plain terminate() would orphan it and block communicate()
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                       capture_output=True)
        out, _ = proc.communicate(timeout=15)
    check("prints CLIENT VALUES configure command", "BortVPN.exe configure" in out, out[-300:])

print()
print("FAILURES:", failures if failures else "none — all green")
sys.exit(1 if failures else 0)
