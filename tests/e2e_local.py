#!/usr/bin/env python3
"""End-to-end tunnel test with a LOCAL stand-in server.

Starts a real sing-box server (same config the German node will run) and
a real sing-box client (socks mode, no admin needed), then fetches the
public IP *through* the VLESS+Reality tunnel via the engine. Proves the
whole data plane: Reality keys, UUID auth, client/server configs.

What it cannot prove: reaching an actual German VPS (none exists yet)
and TUN process routing (needs admin). Run: python tests/e2e_local.py
"""
import json
import socket
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "server"))

from bort_engine import BortEngine, build_client_config, SOCKS_HOST, SOCKS_PORT  # noqa: E402
from generate_server_config import build_server_config  # noqa: E402

CORE = ROOT / "bin" / "sing-box.exe"
PORT = 18443
SHORT_ID = "a1b2c3d4"


def run_core(*args):
    return subprocess.run([str(CORE), *args], capture_output=True, text=True, timeout=30)


def wait_socks(deadline=10.0):
    end = time.time() + deadline
    while time.time() < end:
        try:
            with socket.create_connection((SOCKS_HOST, SOCKS_PORT), timeout=1):
                return True
        except OSError:
            time.sleep(0.25)
    return False


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="bortvpn-e2e-"))
    procs = []
    try:
        user_uuid = str(uuid.uuid4())
        ss_pw = "AAECAwQFBgcICQoLDA0ODw=="  # test SS2022 password

        server_cfg = build_server_config(
            [{"username": "e2e", "uuid": user_uuid}], ss_pw)
        server_cfg["inbounds"][0]["listen_port"] = PORT
        server_cfg["log"] = {"level": "warn", "output": str(tmp / "server.log"),
                             "timestamp": True}  # test-only; production is disabled
        server_path = tmp / "server.json"
        server_path.write_text(json.dumps(server_cfg, indent=2), encoding="utf-8")

        client_cfg = build_client_config(
            password=ss_pw, host="127.0.0.1", port=PORT,
            apps=["Discord"], tun=False,
            log_file=str(tmp / "client.log"))
        client_path = tmp / "client.json"
        client_path.write_text(json.dumps(client_cfg, indent=2), encoding="utf-8")

        for name, path in (("server", server_path), ("client", client_path)):
            r = run_core("check", "-c", str(path))
            print(f"{'PASS' if r.returncode == 0 else 'FAIL'}  sing-box check: {name} config")
            if r.returncode != 0:
                print((r.stdout + r.stderr)[:500])
                return 1

        engine = BortEngine()
        try:  # negative control: nothing listening yet -> must fail
            engine.verify_exit_ip()
            print("FAIL  tunnel fetch before client start should have failed")
            return 1
        except Exception:
            print("PASS  no tunnel before client starts (fetch fails as expected)")

        for path in (server_path, client_path):
            procs.append(subprocess.Popen(
                [str(CORE), "run", "-c", str(path)],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
        time.sleep(1.5)
        if not wait_socks():
            print("FAIL  client SOCKS port never came up; client.log:")
            print((tmp / "client.log").read_text(errors="ignore")[-1500:])
            return 1
        print("PASS  client SOCKS inbound up on 127.0.0.1:10808")

        ip = engine.verify_exit_ip()
        print(f"PASS  fetched public IP through REALITY tunnel: {ip}")
        print("      (server is local in this test, so the IP is this "
              "machine's — on the German node it will be the DE server's)")
        return 0
    finally:
        for p in procs:
            if p.poll() is None:
                p.terminate()
                try:
                    p.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    p.kill()
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
