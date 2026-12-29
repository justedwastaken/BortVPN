"""
BortVPN routing engine — per-app split tunneling for Windows.

How routing actually works here
-------------------------------
A normal VPN (WireGuard/OpenVPN) routes by *destination IP*, so it cannot
send "Discord -> Germany, everything else -> direct". BortVPN instead runs
the sing-box core locally with a TUN virtual interface:

  selected app traffic  -> TUN -> process rule match -> VLESS+Reality
                           outbound -> de.bortmc.de (Germany) -> internet
  everything else       -> route.final = "direct" (your normal connection,
                           games keep your own IP / full speed)

The UI does not need to know any of this. Friendly names from the preview
("Discord"), exe names ("Discord.exe") and full paths are all accepted.

Public API for the UI:

    from bort_engine import BortEngine
    engine = BortEngine()
    engine.register("myname", "password")   # or engine.login(...)
    engine.set_apps(["Discord", "Google Chrome"])   # tolerant input
    engine.connect()                        # blocks briefly, raises BortError
    engine.status()                         # dict for the UI
    engine.verify_exit_ip()                 # proves the German exit IP
    engine.disconnect()

Admin note: the TUN interface needs Administrator rights once per connect
(Windows UAC prompt). Socks-only mode (tun=False) needs no admin but only
covers apps you point at 127.0.0.1:10808 manually.
"""

from __future__ import annotations

import base64
import ctypes
import hashlib
import hmac
import http.client
import json
import os
import platform
import re
import secrets
import shutil
import socket
import ssl
import subprocess
import sys
import time
import urllib.parse
import uuid as _uuid
import urllib.request
import urllib.error
import zipfile
from ctypes import wintypes
from pathlib import Path

try:  # optional, only used to resolve exe paths for fallback process rules
    import psutil
except ImportError:
    psutil = None

APP_NAME = "BortVPN"
AUTH_BASE_URL = "https://auth.bortmc.de"
SINGBOX_VERSION = "1.14.12"
SINGBOX_ZIP = f"sing-box-{SINGBOX_VERSION}-windows-amd64.zip"
SINGBOX_URL = (
    "https://github.com/SagerNet/sing-box/releases/"
    f"download/v{SINGBOX_VERSION}/{SINGBOX_ZIP}"
)
SOCKS_HOST, SOCKS_PORT = "127.0.0.1", 10808
TUN_NAME = "BortVPN"

# Friendly name -> exe names. Mirrors POPULAR in bortvpn_preview.py, plus
# helper processes those apps commonly spawn (Electron/Chromium children
# share the main exe name on Windows, so this mostly matters for Steam).
APP_EXE_MAP: dict[str, list[str]] = {
    "google chrome": ["chrome.exe"],
    "microsoft edge": ["msedge.exe"],
    "firefox": ["firefox.exe"],
    "brave": ["brave.exe"],
    "opera": ["opera.exe", "opera_gx.exe"],
    "discord": ["discord.exe"],
    "spotify": ["spotify.exe"],
    "steam": ["steam.exe", "steamwebhelper.exe"],
    "java / minecraft": ["javaw.exe", "java.exe"],
    "minecraft": ["minecraft.windows.exe", "javaw.exe"],
    "roblox": ["robloxplayerbeta.exe"],
    "epic games": ["epicgameslauncher.exe"],
    "whatsapp": ["whatsapp.exe", "whatsapp.root.exe"],
    "telegram": ["telegram.exe"],
    "teams": ["ms-teams.exe"],
    "microsoft teams": ["ms-teams.exe"],
    "zoom": ["zoom.exe"],
    "obs studio": ["obs64.exe"],
}


class BortError(RuntimeError):
    """User-facing error with a message the UI can show as-is."""


def data_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(base) / APP_NAME


def _norm(name: str) -> str:
    return re.sub(r"\s+", " ", name.strip().lower())


def resolve_exes(apps) -> tuple[list[str], list[str]]:
    """Accept friendly names / exe names / full paths -> (exe_names, paths)."""
    exes: set[str] = set()
    paths: set[str] = set()
    for app in apps or []:
        if not app:
            continue
        text = str(app).strip().strip('"')
        low = _norm(text)
        if "\\" in text or "/" in text:  # full path
            paths.add(text)
            exes.add(Path(text).name.lower())
        elif low in APP_EXE_MAP:
            exes.update(APP_EXE_MAP[low])
        elif low.endswith(".exe"):  # raw exe name
            exes.add(low)
        elif _norm(low.removesuffix(".exe")) in APP_EXE_MAP:
            exes.update(APP_EXE_MAP[_norm(low.removesuffix(".exe"))])
        else:  # unknown bare name: assume it is an exe without extension
            exes.add(low if low.endswith(".exe") else low + ".exe")
    return sorted(exes), sorted(paths)


def _running_paths(exe_names: list[str]) -> list[str]:
    """Best-effort exe paths of running processes (fallback process rules)."""
    wanted = {e.lower() for e in exe_names}
    found: set[str] = set()
    if psutil is not None:
        for proc in psutil.process_iter(["name", "exe"]):
            try:
                if (proc.info.get("name") or "").lower() in wanted and proc.info.get("exe"):
                    found.add(proc.info["exe"])
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
    return sorted(found)


SS_METHOD = "2022-blake3-aes-128-gcm"


def build_client_config(
    *,
    password: str,
    host: str,
    port: int = 443,
    apps=(),
    paths=(),
    tun: bool = True,
    log_file: str = "",
    stack: str = "system",
) -> dict:
    """Pure function: the sing-box client config. Unit-tested, no I/O."""
    exes, extra_paths = resolve_exes(apps)
    all_paths = sorted(set(paths) | set(extra_paths))

    rules: list[dict] = [
        # The core's own outbound connections must never loop back into TUN.
        {"process_name": ["sing-box.exe"], "outbound": "direct"},
    ]
    if exes:
        # QUIC (UDP/443) over a TCP tunnel = one TCP stream per UDP flow,
        # browsers retry-flood it and melt the path. Reject it so they
        # fall back to TCP/TLS immediately.
        rules.append({"process_name": exes, "network": "udp", "port": 443,
                      "action": "reject"})
        rules.append({"process_name": exes, "outbound": "bort-de"})
    if all_paths:
        rules.append({"process_path": all_paths, "outbound": "bort-de"})
    rules.append({"ip_is_private": True, "outbound": "direct"})

    inbounds: list[dict] = [
        {
            "type": "socks",
            "tag": "socks-in",
            "listen": SOCKS_HOST,
            "listen_port": SOCKS_PORT,
        }
    ]
    if tun:
        inbounds.insert(0, {
            "type": "tun",
            "tag": "tun-in",
            "interface_name": TUN_NAME,
            "address": ["172.19.0.1/30", "fdfe:dcba:9876::1/126"],
            "auto_route": True,
            "strict_route": False,
            "stack": stack,
        })

    return {
        "log": {"level": "warn", "output": log_file or "", "timestamp": True},
        "dns": {
            "servers": [
                {
                    "type": "https",
                    "tag": "remote-dns",
                    "server": "https://1.1.1.1/dns-query",
                    "detour": "bort-de",
                },
                {"type": "local", "tag": "local-dns"},
            ],
            "rules": (
                [{"process_name": exes, "server": "remote-dns"}] if exes else []
            ),
            "final": "local-dns",
        },
        "inbounds": inbounds,
        "outbounds": [
            {
                # Shadowsocks 2022, not VLESS+Reality: live diagnosis showed
                # Reality's handshake read breaks when the TUN layer delivers
                # the ClientHello in fragments (browser TLS resets via TUN
                # while the same destinations worked via SOCKS, on both gVisor
                # and system stacks, with and without Vision flow). SS2022
                # reads headers with full-read loops — fragmentation-proof.
                "type": "shadowsocks",
                "tag": "bort-de",
                "server": host,
                "server_port": port,
                "method": SS_METHOD,
                "password": password,
                "domain_resolver": "local-dns",
            },
            {"type": "direct", "tag": "direct", "domain_resolver": "local-dns"},
        ],
        "route": {
            "rules": rules,
            "final": "direct",
            "auto_detect_interface": True,
            "default_domain_resolver": "local-dns",
        },
    }


class BortEngine:
    def __init__(self, auth_base: str = AUTH_BASE_URL, core_path: str | None = None):
        self.dir = data_dir()
        self.dir.mkdir(parents=True, exist_ok=True)
        self.config_path = self.dir / "config.json"
        self.account_path = self.dir / "account.json"
        self.auth_base = auth_base.rstrip("/")
        self._core_override = core_path
        self.codes_path = self.dir / "login_codes.json"
        self._proc: subprocess.Popen | None = None
        self._pid: int | None = None
        self._apps: list[str] = []
        self.ensure_bundled_defaults()
        self._account: dict | None = self._load_account()

    def ensure_bundled_defaults(self) -> None:
        """First-run setup for shipped builds: if the bundle carries a
        defaults/ folder (login_codes.json / account.json /
        login_endpoint.json), copy missing files into the data dir.
        Existing user files are never overwritten. Public releases ship
        no defaults/ (no embedded credentials); private friend builds
        can include them for a zero-config double-click start."""
        here = Path(__file__).resolve().parent
        candidates = [here / "defaults"]
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            candidates.append(Path(meipass) / "defaults")
        if getattr(sys, "frozen", False):
            candidates.append(Path(sys.executable).resolve().parent / "defaults")
            candidates.append(Path(sys.executable).resolve().parent
                              / "_internal" / "defaults")
        src = next((c for c in candidates if c.is_dir()), None)
        if src is None:
            return
        for name in ("login_codes.json", "account.json", "login_endpoint.json"):
            dst = self.dir / name
            if not dst.exists() and (src / name).is_file():
                shutil.copyfile(src / name, dst)

    # -- core binary ------------------------------------------------------
    def core_path(self) -> str | None:
        """Bundled core wins, then %LOCALAPPDATA%, then PATH."""
        candidates = []
        if self._core_override:
            candidates.append(self._core_override)
        here = Path(__file__).resolve().parent
        candidates += [here / "bin" / "sing-box.exe", here / "sing-box.exe"]
        if getattr(sys, "frozen", False):
            exe_dir = Path(sys.executable).resolve().parent
            candidates += [exe_dir / "bin" / "sing-box.exe", exe_dir / "sing-box.exe"]
            meipass = getattr(sys, "_MEIPASS", None)  # PyInstaller onefile bundle
            if meipass:
                candidates += [Path(meipass) / "bin" / "sing-box.exe",
                               Path(meipass) / "sing-box.exe"]
        candidates += [self.dir / "bin" / "sing-box.exe"]
        for cand in candidates:
            if cand and Path(cand).is_file():
                return str(cand)
        found = shutil.which("sing-box") or shutil.which("sing-box.exe")
        return found

    def ensure_core(self) -> str:
        core = self.core_path()
        if core:
            return core
        zip_path = self.dir / SINGBOX_ZIP
        target_dir = self.dir / "bin"
        target_dir.mkdir(parents=True, exist_ok=True)
        try:
            with urllib.request.urlopen(SINGBOX_URL, timeout=120) as fh:
                zip_path.write_bytes(fh.read())
        except Exception as exc:  # network down, proxy, etc.
            raise BortError(f"Could not download the BortVPN core: {exc}") from exc
        with zipfile.ZipFile(zip_path) as zf:
            member = next(n for n in zf.namelist() if n.endswith("sing-box.exe"))
            payload = zf.read(member)
        target = target_dir / "sing-box.exe"
        target.write_bytes(payload)
        zip_path.unlink(missing_ok=True)
        return str(target)

    def check_config(self, cfg: dict | None = None) -> tuple[bool, str]:
        self.config_path.write_text(
            json.dumps(cfg or self._current_config(), indent=2), encoding="utf-8"
        )
        core = self.ensure_core()
        run = subprocess.run(
            [core, "check", "-c", str(self.config_path)],
            capture_output=True, text=True, timeout=30,
        )
        return run.returncode == 0, (run.stdout + run.stderr).strip()

    # -- account (Cloudflare Worker control plane) ------------------------
    def _load_account(self) -> dict | None:
        try:
            return json.loads(self.account_path.read_text(encoding="utf-8"))
        except Exception:
            return None

    def _save_account(self, account: dict) -> None:
        self._account = account
        self.account_path.write_text(json.dumps(account, indent=2), encoding="utf-8")

    def _auth_post(self, route: str, payload: dict) -> dict:
        req = urllib.request.Request(
            f"{self.auth_base}/{route}",
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                return json.loads(resp.read().decode())
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                detail = json.loads(exc.read().decode()).get("error", "")
            except Exception:
                pass
            raise BortError(detail or f"Bort ID server error ({exc.code})") from exc
        except Exception as exc:
            raise BortError(
                "Cannot reach the Bort ID server (auth.bortmc.de). "
                f"Is the Cloudflare Worker deployed? ({exc})"
            ) from exc

    def register(self, username: str, password: str) -> dict:
        data = self._auth_post("register", {"username": username, "password": password})
        self._save_account({"username": username, **data})
        return data

    def login(self, username: str, password: str) -> dict:
        data = self._auth_post("login", {"username": username, "password": password})
        self._save_account({"username": username, **data})
        return data

    @staticmethod
    def _valid_ss_password(password: str) -> bool:
        # SS2022 2022-blake3-aes-128-gcm key: base64 of 16 bytes (24 chars)
        return bool(re.fullmatch(r"[A-Za-z0-9+/]{22}==", password or ""))

    def configure_direct(self, uuid: str, host: str, password: str,
                         port: int = 443, username: str = "manual") -> dict:
        """Bypass the Worker: paste values from the server installer output."""
        account = {
            "username": username,
            "uuid": uuid,
            "server": {"host": host, "port": port, "password": password},
        }
        self._save_account(account)
        return account

    # -- login codes (10-digit, hashed at rest) ------------------------------
    # Codes are shown in plaintext exactly once, when generated. On disk we
    # keep only PBKDF2-HMAC-SHA256 hashes (600k rounds, per-code salt) plus
    # the pre-seeded VPN UUID each code maps to. Each code redeems once.
    # NOTE: this store is local to this machine. Before handing the app to
    # strangers, move the same hashes into the Cloudflare Worker (D1) and
    # redeem server-side — a purely client-side check can be patched out.
    _CODE_ITERATIONS = 600_000

    @classmethod
    def _hash_code(cls, code: str, salt: bytes) -> str:
        return hashlib.pbkdf2_hmac(
            "sha256", code.encode(), salt, cls._CODE_ITERATIONS
        ).hex()

    def _load_codes(self, path: Path) -> list[dict]:
        if not path.exists():
            return []
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return list(data.get("codes", []))
        except Exception as exc:
            raise BortError(f"Login-code store is unreadable: {path}") from exc

    def _matches_existing(self, code: str, entries: list[dict]) -> bool:
        for entry in entries:
            candidate = self._hash_code(code, bytes.fromhex(entry["salt"]))
            if hmac.compare_digest(candidate, entry["hash"]):
                return True
        return False

    def generate_login_codes(self, count: int = 5,
                             store_path: str | Path | None = None) -> list[str]:
        """Create `count` fresh 10-digit codes. Returns the plaintext codes
        (the only time they are ever visible); only hashes are stored."""
        path = Path(store_path) if store_path else self.codes_path
        entries = self._load_codes(path)
        codes: list[str] = []
        while len(codes) < count:
            code = f"{secrets.randbelow(10 ** 10):010d}"
            if code in codes or self._matches_existing(code, entries):
                continue
            salt = secrets.token_bytes(16)
            entries.append({
                "salt": salt.hex(),
                "hash": self._hash_code(code, salt),
                "uuid": str(_uuid.uuid4()),
                "created_at": int(time.time()),
                "used_at": None,
            })
            codes.append(code)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"codes": entries}, indent=2), encoding="utf-8")
        return codes

    def redeem_login_code(self, code: str, store_path: str | Path | None = None,
                          save_account: bool = True) -> dict:
        """Redeem a 10-digit code once. Returns (and by default saves) the
        account it maps to: {username: 'code:<last4>', uuid, server}."""
        code = re.sub(r"[\s-]", "", str(code or ""))
        if not re.fullmatch(r"\d{10}", code):
            raise BortError("Login codes are exactly 10 digits.")
        path = Path(store_path) if store_path else self.codes_path
        entries = self._load_codes(path)
        for entry in entries:
            if entry.get("used_at"):
                continue
            candidate = self._hash_code(code, bytes.fromhex(entry["salt"]))
            if hmac.compare_digest(candidate, entry["hash"]):
                entry["used_at"] = int(time.time())
                path.write_text(
                    json.dumps({"codes": entries}, indent=2), encoding="utf-8"
                )
                server = ((self._account or {}).get("server") or {})
                account = {
                    "username": f"code:{code[-4:]}",
                    "uuid": entry["uuid"],
                    "server": server,
                }
                if save_account:
                    self._save_account(account)
                return account
        raise BortError("Invalid or already-used code.")

    def generate_login_number(self, store_path: str | Path | None = None) -> str:
        """Create THE one login number, replacing any previous codes.

        Returns the plaintext number (visible only now); the store keeps
        only its salted hash. The number is reusable — it is the login,
        there is no username and no password."""
        path = Path(store_path) if store_path else self.codes_path
        code = f"{secrets.randbelow(10 ** 10):010d}"
        salt = secrets.token_bytes(16)
        entry = {
            "salt": salt.hex(),
            "hash": self._hash_code(code, salt),
            "uuid": str(_uuid.uuid4()),
            "master": True,
            "created_at": int(time.time()),
            "last_login_at": None,
        }
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"codes": [entry]}, indent=2), encoding="utf-8")
        return code

    def _device_info(self) -> dict:
        """Stable per-PC device identity (created once, kept in data dir)."""
        path = self.dir / "device.json"
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            info = {"id": str(_uuid.uuid4()),
                    "name": platform.node() or "windows-pc"}
            self.dir.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(info, indent=2), encoding="utf-8")
            return info

    def configure_login(self, url: str, pin: str = "") -> dict:
        """Attach the login service (server/login_service.py on the Ubuntu
        box, reached e.g. via its own playit tunnel). After this, login
        is single-device: a login elsewhere rotates the tunnel password
        and kicks this device out."""
        url = str(url or "").rstrip("/")
        if not (url.startswith("https://") or url.startswith("http://")):
            raise BortError("Login URL must start with https:// or http://")
        endpoint = {"url": url, "pin": pin or ""}
        self.dir.mkdir(parents=True, exist_ok=True)
        (self.dir / "login_endpoint.json").write_text(
            json.dumps(endpoint, indent=2), encoding="utf-8")
        return endpoint

    def _login_endpoint(self):
        try:
            data = json.loads((self.dir / "login_endpoint.json")
                              .read_text(encoding="utf-8"))
            return data["url"], data.get("pin", "")
        except Exception:
            server = ((self._account or {}).get("server") or {})
            if server.get("login_url"):
                return server["login_url"], server.get("pin", "")
            return None

    def _post_json(self, url: str, pin: str, path: str, payload: dict):
        parsed = urllib.parse.urlparse(url)
        body = json.dumps(payload).encode()
        conn = None
        try:
            if parsed.scheme == "https":
                ctx = ssl._create_unverified_context()
                conn = http.client.HTTPSConnection(
                    parsed.hostname, parsed.port or 443, context=ctx, timeout=15)
            else:
                conn = http.client.HTTPConnection(
                    parsed.hostname, parsed.port or 80, timeout=15)
            conn.request("POST", path, body, {"Content-Type": "application/json"})
            # capture the peer cert NOW: after resp.read() the socket may
            # already be closed (HTTP/1.0 close) and getpeercert unavailable
            wire_der = b""
            if parsed.scheme == "https" and pin and conn.sock is not None:
                wire_der = conn.sock.getpeercert(binary_form=True) or b""
            resp = conn.getresponse()
            data = resp.read()
            if parsed.scheme == "https" and pin:
                actual = base64.b64encode(hashlib.sha256(wire_der).digest()).decode()
                if not wire_der or not hmac.compare_digest(actual, pin):
                    raise BortError(
                        "Login server identity (certificate pin) mismatch — "
                        "refusing to send your login number.")
            return resp.status, json.loads(data.decode() or "{}")
        except BortError:
            raise
        except Exception as exc:
            raise BortError(
                f"Cannot reach the BortVPN login service at {url} ({exc})"
            ) from exc
        finally:
            if conn is not None:
                conn.close()

    def heartbeat_once(self) -> bool:
        """True if this device still owns the login session. Local mode
        (no login service) always True; transient network errors are
        also True so a blip doesn't kick the user."""
        account = self._account or {}
        server = account.get("server") or {}
        url, token = server.get("login_url"), account.get("session_token")
        if not url or not token:
            return True
        try:
            status, _ = self._post_json(url, server.get("pin", ""), "/heartbeat",
                                        {"device_id": account.get("device_id", ""),
                                         "token": token})
        except BortError:
            return True
        return status == 200

    def login_with_number(self, code: str, store_path: str | Path | None = None,
                          save_account: bool = True) -> dict:
        """Log in with just the 10-digit login number. No username, no
        password. Reusable: the same number logs in every time.
        Returns (and by default saves) the account it maps to.
        If a login service is configured (configure_login), the login is
        remote and single-device: the server rotates the tunnel password,
        superseding any other device."""
        code = re.sub(r"[\s-]", "", str(code or ""))
        if not re.fullmatch(r"\d{10}", code):
            raise BortError("Login number must be exactly 10 digits.")
        endpoint = self._login_endpoint() if store_path is None else None
        if endpoint:
            url, pin = endpoint
            dev = self._device_info()
            status, resp = self._post_json(
                url, pin, "/login",
                {"number": code, "device_id": dev["id"],
                 "device_name": dev["name"]})
            if status == 401:
                raise BortError("Wrong login number.")
            if status != 200:
                raise BortError(resp.get("error") or f"Login service error ({status})")
            existing = self._account or {}
            account = {
                "username": "",
                "uuid": existing.get("uuid") or str(_uuid.uuid4()),
                "server": {"login_url": url, "pin": pin,
                           "host": resp.get("host", ""), "port": int(resp.get("port", 443)),
                           "password": resp.get("password", "")},
                "session_token": resp.get("token", ""),
                "device_id": dev["id"],
            }
            if save_account:
                self._save_account(account)
            else:
                self._account = account
            return account
        path = Path(store_path) if store_path else self.codes_path
        entries = self._load_codes(path)
        for entry in entries:
            candidate = self._hash_code(code, bytes.fromhex(entry["salt"]))
            if hmac.compare_digest(candidate, entry["hash"]):
                entry["last_login_at"] = int(time.time())
                path.write_text(
                    json.dumps({"codes": entries}, indent=2), encoding="utf-8"
                )
                account = {
                    "username": "",
                    "uuid": entry["uuid"],
                    "server": ((self._account or {}).get("server") or {}),
                }
                if save_account:
                    self._save_account(account)
                return account
        raise BortError("Wrong login number.")

    def configure_server(self, password: str, host: str = "de.bortmc.de",
                         port: int = 443) -> dict:
        """Attach the server's SS2022 password/host/port to the current
        account (keeps the login number's UUID). Values are printed by
        the server installer on the Ubuntu box."""
        if not self._account or not self._account.get("uuid"):
            raise BortError("Log in with your login number first.")
        if not self._valid_ss_password(password):
            raise BortError(
                "That password doesn't look right: BortVPN server "
                "passwords are 24-character base64 (16-byte key). Copy "
                "it exactly from the installer CLIENT VALUES output."
            )
        self._account["server"] = {
            "host": host, "port": port, "password": password,
        }
        self._save_account(self._account)
        return self._account

    # -- apps / config ------------------------------------------------------
    def set_apps(self, apps) -> list[str]:
        """Store selections. Friendly names, exe names and paths all work."""
        self._apps = [str(a) for a in (apps or []) if str(a).strip()]
        return self._apps

    def _current_config(self, tun: bool = True) -> dict:
        if not self._account or not self._account.get("uuid"):
            raise BortError(
                "No Bort ID yet. Register or log in first "
                "(or use configure_direct() with your server values)."
            )
        server = self._account.get("server") or {}
        if not server.get("password"):
            raise BortError(
                "No BortVPN server attached yet. Run the installer on "
                "your Ubuntu box (it prints a configure command), then "
                "run that command here: "
                "BortVPN.exe configure <PASSWORD> [host] [port]"
            )
        if not self._valid_ss_password(server["password"]):
            raise BortError(
                "The attached server password looks invalid (expected "
                "24-character base64). Re-copy it from the installer "
                "output and run: BortVPN.exe configure <PASSWORD> [host] [port]"
            )
        exes, paths = resolve_exes(self._apps)
        all_paths = sorted(set(paths) | set(_running_paths(exes)))
        return build_client_config(
            password=server["password"],
            host=server.get("host", "de.bortmc.de"),
            port=int(server.get("port", 443)),
            apps=self._apps,
            paths=all_paths,
            tun=tun,
            log_file=str(self.dir / "client.log"),
        )

    # -- connect / disconnect ----------------------------------------------
    @staticmethod
    def _is_admin() -> bool:
        try:
            return ctypes.windll.shell32.IsUserAnAdmin() != 0
        except Exception:
            return False

    def _elevated(self, args: list[str]) -> bool:
        """ShellExecuteW runas — shows the UAC prompt, returns success."""
        params = " ".join(f'"{a}"' for a in args)
        rc = ctypes.windll.shell32.ShellExecuteW(
            None, "runas", args[0], params, str(self.dir), 1
        )
        return rc > 32

    def _find_core_pid(self, since: float) -> int | None:
        if psutil is None:
            return None
        for proc in psutil.process_iter(["name", "cmdline", "create_time"]):
            try:
                info = proc.info
                cmd = " ".join(info.get("cmdline") or [])
                if (info.get("name") or "").lower() == "sing-box.exe" \
                        and str(self.config_path) in cmd \
                        and (info.get("create_time") or 0) >= since - 2:
                    return proc.pid
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        return None

    def connect(self, tun: bool = True) -> dict:
        if self.is_connected():
            raise BortError("BortVPN is already connected.")
        cfg = self._current_config(tun=tun)
        ok, output = self.check_config(cfg)
        if not ok:
            raise BortError(f"Config rejected by the core:\n{output[:400]}")
        core = self.ensure_core()
        args = [core, "run", "-c", str(self.config_path)]

        if tun and not self._is_admin():
            started = time.time()
            if not self._elevated(args):
                raise BortError("Administrator approval was declined — "
                                "the TUN interface needs admin rights.")
            for _ in range(40):  # wait for the elevated core to appear
                self._pid = self._find_core_pid(started)
                if self._pid:
                    break
                time.sleep(0.25)
            if not self._pid:
                raise BortError("Core started elevated but could not be found. "
                                "Check client.log in " + str(self.dir))
        else:
            self._proc = subprocess.Popen(
                args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            self._pid = self._proc.pid
            time.sleep(1.5)
            if self._proc.poll() is not None:
                raise BortError("Core exited immediately — see client.log in "
                                + str(self.dir))
        return self.status()

    def _find_any_core_pid(self) -> int | None:
        """Find a core from an earlier invocation (CLI connect in one
        process, disconnect in another) by its config path."""
        if psutil is None:
            return None
        for proc in psutil.process_iter(["name", "cmdline"]):
            try:
                cmd = " ".join(proc.info.get("cmdline") or [])
                if (proc.info.get("name") or "").lower() == "sing-box.exe" \
                        and str(self.config_path) in cmd:
                    return proc.pid
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        return None

    def disconnect(self) -> dict:
        pid = self._pid or self._find_any_core_pid()
        stopped = False
        if self._proc is not None and self._proc.poll() is None:
            self._proc.terminate()
            stopped = True
        elif pid and psutil is not None:
            try:  # same-user core: plain terminate works, no UAC needed
                psutil.Process(pid).terminate()
                stopped = True
            except Exception:
                stopped = False
        if not stopped and pid:
            if self._is_admin():
                subprocess.run(["taskkill", "/PID", str(pid), "/F"],
                               capture_output=True)
            else:  # elevated core: killing it also needs elevation
                self._elevated(["taskkill", "/PID", str(pid), "/F"])
        self._proc = None
        self._pid = None
        return self.status()

    def is_connected(self) -> bool:
        if self._proc is not None:
            return self._proc.poll() is None
        if self._pid and psutil is not None:
            return psutil.pid_exists(self._pid)
        return False

    def status(self) -> dict:
        exes, paths = resolve_exes(self._apps)
        return {
            "connected": self.is_connected(),
            "pid": self._pid,
            "user": (self._account or {}).get("username"),
            "server": ((self._account or {}).get("server") or {}).get("host", "de.bortmc.de"),
            "apps": self._apps,
            "exes": exes,
            "paths": paths,
            "core": bool(self.core_path()),
            "admin": self._is_admin(),
            "socks": f"socks5://{SOCKS_HOST}:{SOCKS_PORT}",
        }

    # -- prove the exit IP ---------------------------------------------------
    def verify_exit_ip(self) -> str:
        """Fetch our public IP *through the tunnel* via the local SOCKS port.
        This is the one-button proof for the UI: it must show the German IP."""
        curl = shutil.which("curl") or shutil.which("curl.exe")
        if curl:
            run = subprocess.run(
                [curl, "-s", "--max-time", "15", "--socks5-hostname",
                 f"{SOCKS_HOST}:{SOCKS_PORT}", "https://api.ipify.org"],
                capture_output=True, text=True, timeout=20,
            )
            if run.returncode == 0 and run.stdout.strip():
                return run.stdout.strip()
        # Minimal SOCKS5 client (stdlib has none), HTTP instead of HTTPS
        # because we only need the IP string back.
        try:
            sock = socket.create_connection((SOCKS_HOST, SOCKS_PORT), timeout=15)
        except OSError as exc:
            raise BortError(
                "Nothing is listening on the local tunnel port — "
                "is BortVPN connected right now?") from exc
        with sock as s:
            s.sendall(b"\x05\x01\x00")
            if s.recv(2) != b"\x05\x00":
                raise BortError("Local SOCKS port did not answer.")
            host = b"api.ipify.org"
            s.sendall(b"\x05\x01\x00\x03" + bytes([len(host)]) + host
                      + (80).to_bytes(2, "big"))
            head = s.recv(10)
            if head[1] != 0x00:
                raise BortError("Tunnel refused the connection (check server).")
            s.sendall(b"GET / HTTP/1.0\r\nHost: api.ipify.org\r\n\r\n")
            body = b""
            while True:
                chunk = s.recv(4096)
                if not chunk:
                    break
                body += chunk
        ip = body.decode(errors="ignore").strip()
        if not re.fullmatch(r"[0-9a-fA-F:.]+", ip):
            raise BortError(f"Unexpected reply through tunnel: {ip[:80]!r}")
        return ip
