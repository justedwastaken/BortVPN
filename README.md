# BortVPN — per-app split-tunnel VPN (Windows client, German exit)

Pick Discord / your browser → that traffic exits in Germany.
Everything else (games included) stays on your own connection, untouched.

## How the routing works

```
 selected app (Discord.exe) ─┐
                             ├─► TUN interface ─► sing-box route rule
                             │     (process_name / process_path match)
                             │         └─► Shadowsocks 2022 ─► de.bortmc.de:443 (Germany) ─► internet
 everything else ────────────┘   route.final = "direct"  ─► your normal connection
```

- Client core: **sing-box 1.14.12** (bundled in `bin\`, downloaded on demand
  if missing). TUN mode needs a one-time Windows **UAC/admin prompt** per
  connect. `--socks-only` mode needs no admin but only covers apps you
  point at `socks5://127.0.0.1:10808`.
- Tunnel: **Shadowsocks 2022 (`2022-blake3-aes-128-gcm`) on TCP 443**
  (selected apps only; QUIC/UDP-443 is rejected so browsers fall back
  to TCP). Development note: this started as VLESS+Reality, but live
  testing showed Reality's handshake breaks when the TUN layer delivers
  the ClientHello in fragments (browser TLS resets via TUN while the
  same destinations worked via SOCKS). SS2022's full-read header parsing
  is immune to that, and it works unchanged through a playit.gg tunnel
  when port forwarding isn't available.
- Accounts ("register a Bort ID, ID gives access"): a **Cloudflare Worker**
  at `auth.bortmc.de` backed by D1. Register/login returns that user's VPN
  UUID + the German server settings. Passwords are PBKDF2-SHA256 hashed.
- No logging: the server config sets `"log": {"disabled": true}` — the
  German node keeps no connection logs at all.
- Cloudflare's role is split on purpose:
  - `auth.bortmc.de` → Worker, **proxied (orange cloud) is correct**.
  - `de.bortmc.de` → your VPS, **DNS-only (grey cloud)**. The tunnel is
    raw TCP, not HTTP — Cloudflare's proxy would break it.

## What you need (one-time)

1. **A German VPS** — e.g. Hetzner Falkenstein/Nuremberg, 1–2 vCPU is
   plenty. Debian or Ubuntu, root SSH access.
2. **Cloudflare DNS**: `de.bortmc.de` A record → VPS IPv4, proxy OFF.

```bash
# on the VPS (from this repo's server/ folder)
sudo bash install-de.sh
# -> prints a `BortVPN.exe configure <PASSWORD> ...` line (keep the password private!)
# -> creates users.json template if none exists yet
```

3. **Cloudflare Worker** (Bort ID server) — commands are in
   `cloudflare/wrangler.toml`. Short version:

```bash
cd cloudflare/
npx wrangler d1 create bortvpn-users        # paste database_id into wrangler.toml
npx wrangler d1 execute bortvpn-users --remote --file=./schema.sql
npx wrangler secret put SS_PASSWORD         # from install-de.sh output
npx wrangler secret put ADMIN_TOKEN         # long random string
npx wrangler deploy
# dashboard: Workers -> bortvpn-auth -> add route auth.bortmc.de (proxied)
```

4. **Provision users on the VPS** (after each registration):

```bash
sudo WORKERS_URL=https://auth.bortmc.de ADMIN_TOKEN=<token> bash server/refresh-users.sh
```

### No VPS? Your own Ubuntu box (free, recommended here)

Your gaming PC stays a pure client; an Ubuntu machine you already
control (e.g. via `ubuntu.bortmc.de`) hosts the exit node:

```bash
# build the single-file installer on the gaming PC (embeds users.json):
py server\build_single_installer.py        # -> server\install-bortvpn-ubuntu.sh
# get that one file onto the Ubuntu box however you normally reach it
# (scp on LAN, your remote-access file transfer, ...), then on Ubuntu:
sudo bash install-bortvpn-ubuntu.sh
```

Then: router forward **TCP 443 → Ubuntu box** (only if it's behind a
home router; skip if it has its own public IP), Cloudflare A record
`de.bortmc.de` → the box's public IPv4 with **proxy OFF**, and run the
`BortVPN.exe configure …` command the installer prints. The Windows
`server\home_server.py` remains as an alternative for a spare Windows
box — not the gaming PC.

## Client usage

GUI (your `bortvpn_ui.py` design, unmodified — copied verbatim into this
folder and glued to the engine via `bort_backend.py`):

```powershell
py run_bortvpn.py                                   # dev launch
.\dist\BortVPN-UI\BortVPN-UI.exe                    # built --uac-admin:
                                                    # UAC once at launch, then
                                                    # app toggles apply live
```

Standalone CLI exe (same engine, handy for register/login):

```powershell
.\dist\BortVPN.exe register <username> <password>     # first time only
.\dist\BortVPN.exe login    <username> <password>
.\dist\BortVPN.exe generate-login-number              # THE one login number (no username)
.\dist\BortVPN.exe login-number <10 digits>           # log in with just that number
.\dist\BortVPN.exe configure <PASSWORD> [host] [port]  # after server deploy
.\dist\BortVPN.exe connect --apps Discord,Chrome    # UAC prompt appears
.\dist\BortVPN.exe verify-ip                        # must show a German IP
.\dist\BortVPN.exe disconnect
```

No Worker yet? Test against your own VPS directly:

```python
from bort_engine import BortEngine
e = BortEngine()
e.configure_direct(uuid="...", host="de.bortmc.de",
                   public_key="...", short_id="...")  # values from install-de.sh
```

### How the GUI is wired (`bort_backend.py`)

Your UI already had a clean backend contract, so nothing in the design
changed. The adapter implements it over `BortEngine`:

- power toggle → `connect()` on the UI's worker thread; errors surface in
  the UI's red hint (e.g. "No Bort ID yet…")
- app toggles / favorites / search → selection is stored as
  `{friendly name: [exe paths]}` and flattened for the engine
- toggling apps *while connected* → live core restart when the GUI is
  elevated (the exe is); from un-elevated `py run_bortvpn.py` it stores
  the change and shows "Reconnect to apply app changes." instead of
  UAC-prompting on every toggle
- sign-in is your `bortvpn_login.py` screen (also verbatim): the launcher
  passes `backend.check_login`, which verifies just the 10-digit login
  number via `engine.login_with_number()` — no username, no password.
  Success stores the account as `backend.session`; failures surface in
  the screen's red message. `--no-login` skips it for dev.
- `backend.exit_ip()` is exposed for whenever you want an exit-IP label

## Tests

```powershell
python tests\test_engine.py   # name resolution, split-tunnel invariants,
                              # real sing-box check on generated configs
python tests\test_backend.py  # GUI contract -> engine (connect/disconnect/set_apps)
```

## Honest limitations

- **Not yet end-to-end tested against a live German server** — there is no
  VPS/Worker deployed yet. Configs are validated by the real sing-box
  binary (`tests/test_engine.py`), the tunnel itself needs step 1–4 above.
- TUN connect needs admin (UAC). Everything else is user-mode.
- Selecting an app affects its *new* connections; restart the app after
  connecting if it was already running with open sockets.
- Discord Go Live (screenshare) over a Brazil→Germany path will work but
  adds roughly 150–200 ms RTT — fine for watching/sharing, which is the
  point; your games stay direct and unaffected either way.
- The Worker is an MVP control plane: put a rate-limit rule on `/login`
  in Cloudflare's WAF before sharing it, and the login response includes
  the user's VPN UUID — treat Bort IDs like passwords.
