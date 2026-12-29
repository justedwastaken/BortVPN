#!/usr/bin/env python3
"""Launch BortVPN: login screen (bortvpn_login.py) -> main window.

Dev:   py run_bortvpn.py              number login, then the UI
       py run_bortvpn.py --no-login   straight into the UI (dev shortcut)
Exe:   dist\\BortVPN-UI\\BortVPN-UI.exe   (--uac-admin, seamless restarts)

Both UI files are the author's, unmodified; this launcher only wires
bort_backend.BortEngineBackend into their contracts.
"""
import sys

from bort_backend import BortEngineBackend


def main() -> None:
    backend = BortEngineBackend()
    if "--no-login" in sys.argv:
        from bortvpn_ui import run
        run(backend)
    else:
        from bortvpn_login import run
        run(backend.check_login, backend)


if __name__ == "__main__":
    main()
