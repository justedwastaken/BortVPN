#!/usr/bin/env python3
"""Live TUN probe: start the core elevated (UAC) with TUN_STACK/mtu from
env, fetch https://example.com as fake opera.exe (matches the process
rule), report, disconnect (second UAC). Usage:
    TUN_STACK=system py tests/tun_probe.py
    py tests/tun_probe.py            (mixed stack, flow-less current default)
"""
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from bort_engine import BortEngine  # noqa: E402

engine = BortEngine()
engine.set_apps(["opera.exe"])
cfg = engine._current_config(tun=True)
stack = os.environ.get("TUN_STACK", "mixed")
for inbound in cfg["inbounds"]:
    if inbound.get("type") == "tun":
        inbound["stack"] = stack
        if os.environ.get("TUN_MTU"):
            inbound["mtu"] = int(os.environ["TUN_MTU"])
ok, out = engine.check_config(cfg)
print(f"stack={stack} mtu={os.environ.get('TUN_MTU', 'default')} check={'OK' if ok else out[:300]}")
if not ok:
    sys.exit(1)

fake = Path(os.environ["LOCALAPPDATA"]) / "Temp" / "opera.exe"
if not fake.exists():
    shutil.copy(r"C:\Windows\System32\curl.exe", fake)

started = time.time()
if not engine._elevated([engine.ensure_core(), "run", "-c", str(engine.config_path)]):
    print("UAC declined")
    sys.exit(1)
for _ in range(40):
    engine._pid = engine._find_core_pid(started)
    if engine._pid:
        break
    time.sleep(0.25)
print("core pid:", engine._pid)
time.sleep(2)
r = subprocess.run([str(fake), "-s", "--max-time", "15", "https://example.com",
                    "-o", "NUL", "-w", "code=%{http_code} exit=%{exitcode}\n"],
                   capture_output=True, text=True, timeout=30)
print("fake-opera via TUN:", r.stdout.strip(), r.stderr.strip())
engine.disconnect()
print("disconnected")
