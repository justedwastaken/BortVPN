#!/usr/bin/env python3
"""Single-session login service tests (store logic + HTTP + client flow).
Run: python tests/test_login_service.py
"""
import json
import shutil
import ssl
import subprocess
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "server"))

import login_service  # noqa: E402
from login_service import SessionStore, make_handler  # noqa: E402
from generate_server_config import build_server_config  # noqa: E402
from bort_engine import BortEngine, BortError  # noqa: E402
from http.server import ThreadingHTTPServer  # noqa: E402

failures = []


def check(label, cond, extra=""):
    print(f"{'PASS' if cond else 'FAIL'}  {label} {extra if not cond else ''}")
    if not cond:
        failures.append(label)


class FakeRunner:
    def __init__(self):
        self.calls = []

    def __call__(self, args, **kw):
        self.calls.append(args)
        return subprocess.CompletedProcess(args, 0, "", "")


def read_pw(cfg_path):
    cfg = json.loads(Path(cfg_path).read_text(encoding="utf-8"))
    return cfg["inbounds"][0]["password"]


def post(url, payload):
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode())


with tempfile.TemporaryDirectory() as tmp:
    tmp = Path(tmp)
    cfg_path = tmp / "config.json"
    cfg_path.write_text(json.dumps(build_server_config([], "AAECAwQFBgcICQoLDA0ODw==")),
                        encoding="utf-8")
    runner = FakeRunner()
    store = SessionStore(tmp / "state.json", cfg_path, runner=runner)
    store.set_number("1234567890")
    store.set_playit("ss.example.gg", 5951)

    check("wrong number rejected", store.login("0000000000", "devA", "pc-a") is None)
    a = store.login("1234567890", "devA", "pc-a")
    check("device A logs in", a is not None and a["host"] == "ss.example.gg"
          and a["port"] == 5951, a)
    check("server config password rotated to A's", read_pw(cfg_path) == a["password"])
    check("A heartbeat ok", store.heartbeat("devA", a["token"]) is True)

    b = store.login("1234567890", "devB", "pc-b")
    check("device B login supersedes A (new password)",
          b is not None and b["password"] != a["password"]
          and read_pw(cfg_path) == b["password"])
    check("A heartbeat now rejected (superseded)",
          store.heartbeat("devA", a["token"]) is False)
    check("B heartbeat ok", store.heartbeat("devB", b["token"]) is True)
    check("logout by superseded A is a no-op",
          store.logout("devA", a["token"]) is False
          and store.heartbeat("devB", b["token"]) is True)
    check("logout by owner B works", store.logout("devB", b["token"]) is True)
    check("B heartbeat after logout rejected",
          store.heartbeat("devB", b["token"]) is False)
    check("sing-box restart invoked on rotations", any(
        "restart" in c for c in runner.calls))

    # ---- HTTP loopback (no TLS) -------------------------------------------
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(store))
    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        code, _ = post(f"http://127.0.0.1:{port}/login",
                       {"number": "9999999999", "device_id": "devC", "device_name": "pc"})
        check("HTTP wrong number -> 401", code == 401, code)
        code, resp = post(f"http://127.0.0.1:{port}/login",
                          {"number": "1234567890", "device_id": "devC",
                           "device_name": "pc-c"})
        check("HTTP login -> 200 + password", code == 200 and bool(resp.get("password")), resp)
        code, _ = post(f"http://127.0.0.1:{port}/heartbeat",
                       {"device_id": "devC", "token": resp["token"]})
        check("HTTP heartbeat -> 200", code == 200, code)

        # ---- client engine against the real service ------------------------
        def make_client(name):
            e = BortEngine()
            d = tmp / name
            e.dir, e.account_path, e.codes_path = d, d / "account.json", d / "login_codes.json"
            e._account = {}
            e.configure_login(f"http://127.0.0.1:{port}", "")
            return e

        ca, cb = make_client("clientA"), make_client("clientB")
        acc_a = ca.login_with_number("1234567890")
        check("client A remote login saves device password",
              bool(acc_a["server"]["password"]) and acc_a["server"]["port"] == 5951, acc_a)
        check("client A heartbeat true", ca.heartbeat_once() is True)
        cb.login_with_number("1234567890")
        check("client B login supersedes A", ca.heartbeat_once() is False)
        check("client B heartbeat true", cb.heartbeat_once() is True)
    finally:
        server.shutdown()

    # ---- TLS pin (needs openssl) -------------------------------------------
    if shutil.which("openssl"):
        cert, key = login_service.ensure_cert(tmp / "state.json")
        pin = login_service.cert_pin(cert)
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(cert, key)
        tls_server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(store))
        tls_server.socket = ctx.wrap_socket(tls_server.socket, server_side=True)
        tport = tls_server.server_address[1]
        threading.Thread(target=tls_server.serve_forever, daemon=True).start()
        try:
            e = BortEngine()
            d = tmp / "clientTLS"
            e.dir, e.account_path, e.codes_path = d, d / "account.json", d / "login_codes.json"
            e._account = {}
            e.configure_login(f"https://127.0.0.1:{tport}", pin)
            acc = e.login_with_number("1234567890")
            check("TLS login with correct pin works", bool(acc["server"]["password"]))
            e2 = BortEngine()
            d2 = tmp / "clientTLSbad"
            e2.dir, e2.account_path, e2.codes_path = d2, d2 / "account.json", d2 / "login_codes.json"
            e2._account = {}
            e2.configure_login(f"https://127.0.0.1:{tport}", "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=")
            try:
                e2.login_with_number("1234567890")
                check("wrong pin is refused", False)
            except BortError as exc:
                check("wrong pin is refused", "pin" in str(exc).lower(), str(exc))
        finally:
            tls_server.shutdown()
    else:
        print("SKIP  TLS pin test (no openssl on this machine)")

print()
print("FAILURES:", failures if failures else "none — all green")
sys.exit(1 if failures else 0)
