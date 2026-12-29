#!/usr/bin/env python3
"""BortVPN single-session login service (runs on the Ubuntu box).

Enforces: one login number == one active device at a time.

How it works
------------
* Clients POST /login {number, device_id, device_name} (TLS, cert-pinned).
* On success the service ROTATES the Shadowsocks password in the
  sing-box server config and restarts sing-box. The previous device's
  password stops working at the tunnel layer immediately — enforcement
  does not rely on the old client behaving.
* The new device gets the fresh password + playit endpoint + a token.
* Clients heartbeat every minute; a superseded device is told so and
  disconnects itself (and its password is already useless anyway).
* Sessions expire after 24h without heartbeat (password rotates again).

Setup on the box:
    sudo python3 login_service.py set-number <your 10-digit number>
    sudo python3 login_service.py set-playit <host> <port>   # SS endpoint clients should use
    sudo python3 login_service.py serve                      # prints LOGIN_PIN=...
Run it under systemd (see README). Binds 127.0.0.1:8787 by default —
reach it through a playit Custom TCP tunnel to 127.0.0.1:8787.

State lives in /etc/sing-box/login-state.json (password hashes only,
never the number itself).
"""

import argparse
import base64
import hashlib
import hmac
import json
import secrets
import ssl
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ITERATIONS = 600_000
SESSION_TTL = 24 * 3600
DEFAULT_STATE = Path("/etc/sing-box/login-state.json")
DEFAULT_CONFIG = Path("/etc/sing-box/config.json")
DEFAULT_SINGBOX = "/usr/local/bin/sing-box"


def hash_number(number: str, salt: bytes) -> str:
    return hashlib.pbkdf2_hmac("sha256", number.encode(), salt, ITERATIONS).hex()


def new_ss_password() -> str:
    return base64.b64encode(secrets.token_bytes(16)).decode()


def cert_pin(cert_pem_path: Path) -> str:
    der = ssl.PEM_cert_to_DER_cert(cert_pem_path.read_text(encoding="utf-8"))
    return base64.b64encode(hashlib.sha256(der).digest()).decode()


class SessionStore:
    def __init__(self, state_path=DEFAULT_STATE, singbox_config=DEFAULT_CONFIG,
                 singbox_bin=DEFAULT_SINGBOX, runner=None):
        self.path = Path(state_path)
        self.config_path = Path(singbox_config)
        self.singbox_bin = singbox_bin
        self.runner = runner or subprocess.run
        self.lock = threading.Lock()
        self.state = self._load()

    def _load(self) -> dict:
        if self.path.exists():
            return json.loads(self.path.read_text(encoding="utf-8"))
        return {"number_hash": None, "salt": None, "password": None,
                "playit_host": "", "playit_port": 443, "device_id": None,
                "device_name": "", "token": None, "logged_at": 0, "seen_at": 0}

    def _save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.state, indent=2), encoding="utf-8")
        tmp.replace(self.path)

    # -- provisioning -------------------------------------------------------
    def set_number(self, number: str):
        salt = secrets.token_bytes(16)
        with self.lock:
            self.state["salt"] = salt.hex()
            self.state["number_hash"] = hash_number(number, salt)
            self._save()

    def set_playit(self, host: str, port: int):
        with self.lock:
            self.state["playit_host"] = host
            self.state["playit_port"] = int(port)
            self._save()

    # -- sing-box config rewrite ---------------------------------------------
    def _rewrite_singbox(self, password: str):
        cfg = json.loads(self.config_path.read_text(encoding="utf-8"))
        for inbound in cfg.get("inbounds", []):
            if inbound.get("type") == "shadowsocks":
                inbound["password"] = password
        tmp = self.config_path.with_suffix(".tmp.json")
        tmp.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
        check = self.runner([self.singbox_bin, "check", "-c", str(tmp)],
                            capture_output=True, text=True, timeout=30)
        if check.returncode != 0:
            raise RuntimeError(f"sing-box check failed: {check.stdout}{check.stderr}")
        tmp.replace(self.config_path)
        self.runner(["systemctl", "restart", "sing-box"],
                    capture_output=True, text=True, timeout=30)

    def _rotate_locked(self):
        password = new_ss_password()
        self._rewrite_singbox(password)
        self.state["password"] = password
        return password

    def _expire_locked(self):
        if self.state.get("token") and \
                time.time() - self.state.get("seen_at", 0) > SESSION_TTL:
            self.state.update(device_id=None, device_name="", token=None)
            self._rotate_locked()
            self._save()

    # -- session operations ---------------------------------------------------
    def login(self, number: str, device_id: str, device_name: str):
        """Returns session dict on success, None on bad number."""
        with self.lock:
            self._expire_locked()
            if not self.state.get("number_hash"):
                return None
            salt = bytes.fromhex(self.state["salt"])
            if not hmac.compare_digest(hash_number(number, salt),
                                        self.state["number_hash"]):
                return None
            password = self._rotate_locked()
            token = secrets.token_hex(16)
            now = int(time.time())
            self.state.update(device_id=device_id, device_name=device_name,
                              token=token, logged_at=now, seen_at=now)
            self._save()
            return {"password": password, "host": self.state["playit_host"],
                    "port": self.state["playit_port"], "token": token}

    def heartbeat(self, device_id: str, token: str) -> bool:
        with self.lock:
            self._expire_locked()
            current = self.state.get("token") == token \
                and self.state.get("device_id") == device_id
            if current:
                self.state["seen_at"] = int(time.time())
                self._save()
            return current

    def logout(self, device_id: str, token: str) -> bool:
        with self.lock:
            if self.state.get("token") != token \
                    or self.state.get("device_id") != device_id:
                return False
            self.state.update(device_id=None, device_name="", token=None)
            self._rotate_locked()
            self._save()
            return True


def make_handler(store: SessionStore):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):  # quiet
            pass

        def _json(self, code, obj):
            body = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _body(self):
            length = int(self.headers.get("Content-Length") or 0)
            try:
                return json.loads(self.rfile.read(length).decode() or "{}")
            except Exception:
                return {}

        def do_GET(self):
            if self.path == "/health":
                self._json(200, {"ok": True, "app": "BortVPN login"})
            else:
                self._json(404, {"error": "not found"})

        def do_POST(self):
            data = self._body()
            try:
                if self.path == "/login":
                    result = store.login(str(data.get("number", "")),
                                         str(data.get("device_id", "")),
                                         str(data.get("device_name", "")))
                    if result is None:
                        self._json(401, {"error": "Wrong login number."})
                    else:
                        self._json(200, result)
                elif self.path == "/heartbeat":
                    ok = store.heartbeat(str(data.get("device_id", "")),
                                         str(data.get("token", "")))
                    self._json(200 if ok else 409,
                               {"ok": ok} if ok else
                               {"error": "This login is active on another device."})
                elif self.path == "/logout":
                    ok = store.logout(str(data.get("device_id", "")),
                                      str(data.get("token", "")))
                    self._json(200, {"ok": ok})
                else:
                    self._json(404, {"error": "not found"})
            except Exception as exc:  # never leak stack traces to clients
                self._json(500, {"error": f"server error: {exc}"})

    return Handler


def ensure_cert(state_path: Path) -> tuple[Path, Path]:
    cert, key = state_path.parent / "login-cert.pem", state_path.parent / "login-key.pem"
    if not cert.exists() or not key.exists():
        subprocess.run(
            ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
             "-keyout", str(key), "-out", str(cert), "-days", "3650",
             "-subj", "/CN=bortvpn-login"],
            check=True, capture_output=True, timeout=60)
        key.chmod(0o600)
    return cert, key


def serve(args) -> int:
    store = SessionStore(args.state, args.config, singbox_bin=args.singbox)
    server = ThreadingHTTPServer((args.bind, args.port), make_handler(store))
    if not args.no_tls:
        cert, key = ensure_cert(Path(args.state))
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(cert, key)
        server.socket = ctx.wrap_socket(server.socket, server_side=True)
        print(f"LOGIN_PIN={cert_pin(cert)}")
        print("(configure clients with: BortVPN.exe configure-login "
              f"<url> <pin above>)")
    print(f"BortVPN login service listening on {args.bind}:{args.port} "
          f"tls={not args.no_tls}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--state", default=str(DEFAULT_STATE))
    ap.add_argument("--config", default=str(DEFAULT_CONFIG))
    ap.add_argument("--singbox", default=DEFAULT_SINGBOX)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("set-number"); p.add_argument("number")
    p = sub.add_parser("set-playit"); p.add_argument("host"); p.add_argument("port", type=int)
    p = sub.add_parser("serve")
    p.add_argument("--bind", default="127.0.0.1"); p.add_argument("--port", type=int, default=8787)
    p.add_argument("--no-tls", action="store_true")
    args = ap.parse_args()

    store = SessionStore(args.state, args.config, singbox_bin=args.singbox)
    if args.cmd == "set-number":
        store.set_number(args.number)
        print("login number set (stored as hash only)")
    elif args.cmd == "set-playit":
        store.set_playit(args.host, args.port)
        print(f"SS endpoint for clients: {args.host}:{args.port}")
    elif args.cmd == "serve":
        return serve(args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
