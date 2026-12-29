#!/usr/bin/env python3
"""BortVPN command-line client (routing engine front-end).

    BortVPN.exe register <username> <password>
    BortVPN.exe login    <username> <password>
    BortVPN.exe connect  [--apps Discord,Chrome] [--socks-only]
    BortVPN.exe disconnect | status | verify-ip | check

The GUI (bortvpn_preview.py) talks to bort_engine.BortEngine directly;
this CLI exists so the tunnel can be run/tested before the GUI is wired.
"""
import sys

from bort_engine import BortEngine, BortError


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    engine = BortEngine()
    if not argv:
        print(__doc__)
        return 2
    cmd, args = argv[0].lower(), argv[1:]
    try:
        if cmd == "register" and len(args) == 2:
            engine.register(args[0], args[1])
            print(f"Registered Bort ID '{args[0]}'. You can now connect.")
        elif cmd == "login" and len(args) == 2:
            engine.login(args[0], args[1])
            print(f"Logged in as '{args[0]}'.")
        elif cmd == "connect":
            apps, socks_only = [], "--socks-only" in args
            for a in args:
                if a.startswith("--apps="):
                    apps = [x for x in a.split("=", 1)[1].split(",") if x]
            if "--apps" in args:
                i = args.index("--apps")
                if i + 1 < len(args):
                    apps = [x for x in args[i + 1].split(",") if x]
            if apps:
                engine.set_apps(apps)
            engine.connect(tun=not socks_only)
            st = engine.status()
            print(f"Connected via {st['server']} for: {st['apps'] or 'no apps selected'}")
            print(f"Exit-IP check:  BortVPN.exe verify-ip")
        elif cmd in ("generate-codes", "codes"):
            count = int(args[0]) if args and args[0].isdigit() else 5
            for code in engine.generate_login_codes(count):
                print(code)
            print("(save these now — only hashes are stored)", file=sys.stderr)
        elif cmd == "redeem-code" and len(args) == 1:
            account = engine.redeem_login_code(args[0])
            print(f"Code redeemed for user '{account['username']}'.")
        elif cmd == "generate-login-number":
            print(engine.generate_login_number())
            print("(your one login number — only its hash is stored)",
                  file=sys.stderr)
        elif cmd == "login-number" and len(args) == 1:
            engine.login_with_number(args[0])
            print("Logged in with login number. No username needed.")
        elif cmd == "configure" and len(args) >= 1:
            # configure <password> [host] [port]
            host, port, rest = "de.bortmc.de", 443, list(args[1:])
            if rest and rest[0].isdigit():
                port = int(rest.pop(0))
            elif rest:
                host = rest.pop(0)
            if rest and rest[0].isdigit():
                port = int(rest.pop(0))
            engine.configure_server(args[0], host, port)
            print("Server attached to this login. Ready to connect.")
        elif cmd == "configure-login" and len(args) >= 1:
            engine.configure_login(args[0], args[1] if len(args) > 1 else "")
            print("Login service attached (single-device sessions on).")
        elif cmd == "disconnect":
            engine.disconnect()
            print("Disconnected.")
        elif cmd == "status":
            print(engine.status())
        elif cmd == "verify-ip":
            print("Exit IP (through tunnel):", engine.verify_exit_ip())
        elif cmd == "check":
            ok, out = engine.check_config()
            print("config OK" if ok else f"config INVALID:\n{out}")
            return 0 if ok else 1
        else:
            print(__doc__)
            return 2
    except BortError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
