#!/usr/bin/env python3
"""Adapter tests: UI contract -> engine calls, with a stub engine.
Run: python tests/test_backend.py
"""
import sys
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from bort_backend import BortEngineBackend  # noqa: E402
from bort_engine import BortEngine, BortError  # noqa: E402

failures = []


def check(label, cond, extra=""):
    print(f"{'PASS' if cond else 'FAIL'}  {label} {extra if not cond else ''}")
    if not cond:
        failures.append(label)


class FakeEngine:
    def __init__(self):
        self.apps, self.connected, self.calls = None, False, []

    def set_apps(self, apps):
        self.apps = list(apps)
        self.calls.append(("set_apps", list(apps)))

    def connect(self, tun=True):
        self.connected = True
        self.calls.append(("connect", tun))
        return {"connected": True}

    def disconnect(self):
        self.connected = False
        self.calls.append(("disconnect",))
        return {"connected": False}

    def is_connected(self):
        return self.connected

    def login_with_number(self, number):
        self.calls.append(("login_with_number", number))
        if number == "0123456789":
            return {"username": "", "uuid": "fake-uuid", "server": {}}
        raise BortError("Wrong login number.")


fake = FakeEngine()
backend = BortEngineBackend(engine=fake)

# connect(): UI dict {name: [paths]} must reach the engine flattened
backend.connect({"Discord": [r"C:\Apps\Discord\Discord.exe"], "Google Chrome": []})
check("connect flattens names+paths",
      fake.apps == ["Discord", r"C:\Apps\Discord\Discord.exe", "Google Chrome"], fake.apps)
check("connect reached engine", fake.connected and fake.calls[-1] == ("connect", True))

# set_apps while connected, GUI not elevated -> stored + clear UI message
with patch.object(BortEngine, "_is_admin", staticmethod(lambda: False)):
    try:
        backend.set_apps({"Discord": []})
        check("un-elevated live toggle asks for reconnect", False)
    except BortError as exc:
        check("un-elevated live toggle asks for reconnect",
              "Reconnect to apply" in str(exc), str(exc))
check("pending selection still stored", fake.apps == ["Discord"], fake.apps)

# set_apps while connected, GUI elevated -> silent live restart
fake.calls.clear()
with patch.object(BortEngine, "_is_admin", staticmethod(lambda: True)):
    backend.set_apps({"Firefox": [r"C:\Apps\firefox.exe"]})
check("elevated live toggle restarts core",
      ("disconnect",) in fake.calls and fake.calls[-1] == ("connect", True), fake.calls)

# disconnect when already off must not raise (UI close() relies on this)
fake.connected = False
try:
    backend.disconnect()
    check("disconnect-when-off is safe", True)
except Exception as exc:
    check("disconnect-when-off is safe", False, repr(exc))

# login screen contract: check_login(number) -> truthy session / BortError
session = backend.check_login("0123456789")
check("check_login returns session", bool(session) and session["uuid"] == "fake-uuid", session)
check("check_login stores backend.session", backend.session is session)
try:
    backend.check_login("0000000000")
    check("wrong number raises for the UI message", False)
except BortError as exc:
    check("wrong number raises for the UI message", "Wrong login number" in str(exc), str(exc))

# launcher + login screen import cleanly (no window is created by importing)
import run_bortvpn  # noqa: E402,F401
check("run_bortvpn imports", callable(run_bortvpn.main))
import bortvpn_login  # noqa: E402,F401
check("bortvpn_login imports", hasattr(bortvpn_login, "LoginScreen"))

print()
print("FAILURES:", failures if failures else "none — all green")
sys.exit(1 if failures else 0)
