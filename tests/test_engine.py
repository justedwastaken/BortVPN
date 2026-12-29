#!/usr/bin/env python3
"""Routing-engine tests. Run: python tests/test_engine.py  (no pytest needed)"""
import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "server"))

from bort_engine import BortEngine, build_client_config, resolve_exes  # noqa: E402
from generate_server_config import build_server_config  # noqa: E402

failures = []


def check(label, cond, extra=""):
    print(f"{'PASS' if cond else 'FAIL'}  {label} {extra if not cond else ''}")
    if not cond:
        failures.append(label)


# --- name resolution: what the UI's friendly names become ------------------
exes, paths = resolve_exes(["Discord", "Google Chrome", "firefox.exe",
                            r"C:\Program Files\Zoom\bin\Zoom.exe"])
check("friendly 'Discord' -> discord.exe", "discord.exe" in exes, exes)
check("friendly 'Google Chrome' -> chrome.exe", "chrome.exe" in exes, exes)
check("raw exe name kept", "firefox.exe" in exes, exes)
check("full path kept + exe derived", "zoom.exe" in exes and paths, (exes, paths))

# --- client config: split-tunnel invariants --------------------------------
SS_PW = "AAECAwQFBgcICQoLDA0ODw=="  # base64 of bytes 0..15 (test only)
cfg = build_client_config(
    password=SS_PW, host="de.bortmc.de",
    apps=["Discord", "Google Chrome"], tun=True)
check("final outbound is direct (games unaffected)", cfg["route"]["final"] == "direct")
proc_rules = [r for r in cfg["route"]["rules"]
              if r.get("process_name") and r.get("outbound") == "bort-de"]
check("process rule sends selected apps to bort-de",
      any("discord.exe" in r["process_name"] and "chrome.exe" in r["process_name"]
          for r in proc_rules), proc_rules)
check("QUIC (udp/443) rejected for selected apps", any(
    r.get("network") == "udp" and r.get("port") == 443 and r.get("action") == "reject"
    for r in cfg["route"]["rules"]), cfg["route"]["rules"])
_ob = [o for o in cfg["outbounds"] if o.get("tag") == "bort-de"][0]
check("tunnel is SS2022 (fragmentation-proof, replaced Reality/VLESS)",
      _ob.get("type") == "shadowsocks"
      and _ob.get("method") == "2022-blake3-aes-128-gcm", _ob)
check("core excludes itself from TUN", any(
    r.get("process_name") == ["sing-box.exe"] and r.get("outbound") == "direct"
    for r in cfg["route"]["rules"]))
check("TUN inbound present (system stack)",
      any(i["type"] == "tun" and i.get("stack") == "system" for i in cfg["inbounds"]))
check("socks fallback present", any(i["type"] == "socks" for i in cfg["inbounds"]))
socks_only = build_client_config(
    password=SS_PW, host="de.bortmc.de", tun=False)
check("socks-only mode has no TUN", all(i["type"] != "tun" for i in socks_only["inbounds"]))

# --- the real core must accept the generated configs ------------------------
engine = BortEngine()
# isolate ALL of this test's writes from the user's real account files
_tmp_root = Path(tempfile.mkdtemp(prefix="bortvpn-test-"))
engine.dir, engine.account_path, engine.codes_path = (
    _tmp_root, _tmp_root / "account.json", _tmp_root / "login_codes.json")
engine.configure_direct(uuid="7ee274e4-6d80-498f-8da9-7c2c92b2a1f5", host="de.bortmc.de",
                        password=SS_PW)
engine.set_apps(["Discord", "Google Chrome"])
ok, out = engine.check_config()
check("sing-box check accepts CLIENT config", ok, out[:300])

server_cfg = build_server_config(
    [{"username": "alice", "uuid": "7ee274e4-6d80-498f-8da9-7c2c92b2a1f5"}], SS_PW)
check("server logging disabled (no-log)", server_cfg["log"].get("disabled") is True)
with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as fh:
    json.dump(server_cfg, fh)
    server_path = fh.name
run = subprocess.run([engine.ensure_core(), "check", "-c", server_path],
                     capture_output=True, text=True, timeout=30)
check("sing-box check accepts SERVER config", run.returncode == 0,
      (run.stdout + run.stderr)[:300])

# --- engine refuses to fake a connection without an account -----------------
# isolated in a temp dir: never touch the user's real %LOCALAPPDATA% account
import tempfile as _tf
from pathlib import Path as _P
fresh = BortEngine()
_tmp = _P(_tf.mkdtemp(prefix="bortvpn-test-"))
fresh.dir, fresh.account_path, fresh.codes_path = _tmp, _tmp / "account.json", _tmp / "login_codes.json"
fresh.account_path.write_text("{}", encoding="utf-8")
fresh._account = {}
try:
    fresh.connect()
    check("connect without account raises", False)
except Exception as exc:
    check("connect without account raises", "No Bort ID" in str(exc), str(exc))

print()
print("FAILURES:", failures if failures else "none — all green")
sys.exit(1 if failures else 0)
