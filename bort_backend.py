"""Adapter: plugs bort_engine.BortEngine into bortvpn_ui.VpnBackend.

The UI contract (see bortvpn_ui.py) is:
    connect(apps)    apps = {friendly name: [exe paths]}, runs on a worker
                     thread, raise on failure (the UI shows the message)
    disconnect()     must be safe when already disconnected
    set_apps(apps)   called when the selection changes while connected

Live app changes need a core restart (sing-box route rules are static).
When the GUI itself runs elevated (the shipped exe uses --uac-admin) that
restart is silent. When run un-elevated from Python, restarting would pop
a UAC prompt per toggle, so instead the new selection is stored and the
UI hint tells the user to reconnect — the stored selection applies then.
"""

import threading

from bort_engine import BortEngine, BortError
from bortvpn_ui import VpnBackend


class BortEngineBackend(VpnBackend):
    def __init__(self, tun: bool = True, engine: BortEngine | None = None):
        self.engine = engine or BortEngine()
        self.tun = tun
        self.session = None  # set by the login screen / check_login()
        self._stop = threading.Event()
        self._hb_thread = None

    def check_login(self, number: str):
        """Login-screen contract: verify the 10-digit number in the
        background. Returns the account dict (stored as backend.session
        by the UI) on success; raises BortError with a display-ready
        message on failure. No username, no password."""
        account = self.engine.login_with_number(str(number))
        self.session = account
        return account

    @staticmethod
    def _flatten(apps) -> list[str]:
        """{name: [paths]} -> [name, path, ...] (engine accepts all forms)."""
        flat: list[str] = []
        for name, paths in (apps or {}).items():
            flat.append(name)
            flat.extend(p for p in (paths or []) if p)
        return flat

    def connect(self, apps):
        if self.session is not None and not self.engine.heartbeat_once():
            self.session = None
            raise BortError(
                "This login number is now active on another device. "
                "Sign in again on this device to use it here instead.")
        self.engine.set_apps(self._flatten(apps))
        result = self.engine.connect(tun=self.tun)
        self._start_heartbeat()
        return result

    def _start_heartbeat(self):
        self._stop.clear()

        def loop():
            while not self._stop.wait(60):
                if not self.engine.heartbeat_once():
                    try:
                        self.engine.disconnect()
                    finally:
                        self.session = None
                    break

        self._hb_thread = threading.Thread(target=loop, daemon=True)
        self._hb_thread.start()

    def disconnect(self):
        self._stop.set()
        self.engine.disconnect()

    def set_apps(self, apps):
        self.engine.set_apps(self._flatten(apps))  # pending selection saved
        if not self.engine.is_connected():
            return
        if BortEngine._is_admin():  # elevated GUI: restart core live
            self.engine.disconnect()
            self.engine.connect(tun=self.tun)
            return
        raise BortError("Reconnect to apply app changes.")

    def exit_ip(self) -> str:
        """Public IP seen through the tunnel (proof for a future UI label)."""
        return self.engine.verify_exit_ip()
