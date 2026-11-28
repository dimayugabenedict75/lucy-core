# Network and sign-in

How Lucy Core decides who may use it. Code: `src/lucy/server/netguard.py`, `src/lucy/server/pages.py`,
the page routes in `src/lucy/server/api.py`. Tests: `tests/test_netguard.py`, `tests/test_pages.py`,
`tests/test_login_flow.py`, `tests/test_safety_pin.py`, `tests/test_route_auth.py`.

## In short

- Lucy needs a **strong API key** in the environment variable `DEV_API_KEY` (24 characters or more, not `dev-harness`).
- **Without one, Lucy only answers on this PC.** The phone, other PCs and Tailscale get a "this PC only" message.
- **No page contains the key any more.** Browsers sign in once and get a cookie (`lucy_session`, 14 days):
  - a browser on this PC (and the desktop app) is signed in automatically;
  - any other device sees a sign-in page and you type the key once.
- Scripts send the key in the header `X-API-Key: <key>`. **`?api_key=` in URLs no longer works** (keys in URLs end up
  in logs and browser history). Update any bookmark or script that still has it.
- Optional **approval PIN**: a second secret for approving tools and changing safety settings.

## Set the key (once)

In PowerShell on the PC. This makes a random 64-character key and saves it for your Windows user without
printing it on screen:

```powershell
$k = & "$env:USERPROFILE\venvs\agents-harness\Scripts\python.exe" -c "import secrets; print(secrets.token_hex(32))"
[Environment]::SetEnvironmentVariable("DEV_API_KEY", $k, "User")
[Environment]::SetEnvironmentVariable("LUCY_API_KEY", $k, "User")   # for the lucy CLI
Remove-Variable k
```

Then close and reopen terminals, the desktop app and Task Scheduler tasks (they read the environment when they start),
and restart Lucy Core.

To sign in on the phone you need the key once. Copy it to the clipboard (still not shown) and put it in your
password manager, then paste it on the phone's sign-in page:

```powershell
[Environment]::GetEnvironmentVariable("DEV_API_KEY", "User") | Set-Clipboard
```

Changing the key signs every browser out (their cookies stop working).

## Where Lucy listens

`python -m lucy.server.server` (used by the desktop app, `start_lucy_core.bat` and `start_lucy.ps1`):

| `LUCY_HOST` | strong key | weak or missing key |
|---|---|---|
| not set | `0.0.0.0` (all interfaces, Tailscale works) | `127.0.0.1` (this PC only) |
| `127.0.0.1` / `localhost` | this PC only | this PC only |
| any other address | that address | **refuses to start, exit code 2** |

`LUCY_PORT` changes the port (default 8090). Even if Lucy is started some other way (for example
`uvicorn ... --host 0.0.0.0` in `launch_server.bat`), it still serves only this PC while the key is weak.

## What the server checks on every request

1. **Host name** (stops "DNS rebinding" attacks from web pages): IP addresses, `localhost`, your PC's one-word name,
   `*.ts.net` (Tailscale), `*.local`. Anything else: add it to `LUCY_ALLOWED_HOSTS` (comma list, `*.example.com`
   allowed).
2. **Weak key**: only requests from this PC (loopback address and host name, no proxy headers).
3. **Writes from other web pages** (POST/PUT/PATCH/DELETE, websockets): if the browser says the request comes from a
   different site, it is refused. Scripts (no `Origin` header) are not affected.
4. **The key or a session**: the `X-API-Key` header, or the `lucy_session` cookie of a browser that is still signed in. Every route needs it unless it is
   listed in `PUBLIC` in `tests/test_route_auth.py` with a reason (the test fails otherwise).

## Pages and sign-in

- `/`, `/health-panel`, `/memory-panel`: shown if the browser has a valid cookie. Otherwise:
  - on this PC: signed in automatically (turn off with `LUCY_LOCAL_AUTOLOGIN=0`);
  - else: redirected to `/login`.
- `/login`: a form, no scripts. Five wrong keys in 10 minutes from one address: that address waits.
- `/logout`: signs this browser out on the server too (a copied cookie stops working) and removes the cookie.
- **Signed-in devices**: Settings > General lists every signed-in browser (device, address, last used). "Sign out"
  ends one, "Sign out all others" ends every other one. Changing `DEV_API_KEY` signs out all of them. The list lives
  in `runtime\auth_sessions.sqlite` (hashes only; not in backups, so a restore cannot undo a sign-out).
- Cookie: `HttpOnly`, `SameSite=Lax`, `Secure` when the page is https (Tailscale Serve). Length: `LUCY_SESSION_DAYS`
  (default 14).
- Pages get a strict Content-Security-Policy: scripts only from Lucy itself (`/chat.js`, `/vendor/...`,
  `/proactive.js`) or inline with a random per-page nonce, **no inline event handlers** (`script-src-attr 'none'`;
  buttons use `data-click` etc., wired up in chat.js), and nothing from other sites at all.
- Vendored libraries are in `ui/vendor/` (see its README): DOMPurify, marked, highlight.js, the mic AudioWorklet.
- **Fonts**: run `python tools\vendor_fonts.py` once (needs internet), then commit `ui\vendor\fonts\`. Until then the
  page uses system fonts (it no longer loads them from cdn.jsdelivr.net).
- `/docs`, `/redoc` and `/openapi.json` are switched off.
- `/api/health/fast` (runs the model once) is free only from this PC; from the network it needs the key or a session.

## Approval PIN (optional)

```powershell
python -m lucy.server.netguard set-pin      # asks twice, stores only a salted hash (runtime\approval_pin.json)
python -m lucy.server.netguard clear-pin
python -m lucy.server.netguard status       # key strength, PIN, session length, extra hosts
```

The PIN file (and the signed-in devices list) are in `denied_paths` in `.core\permissions.yaml`, so Lucy's file
tools cannot read or replace them. **After updating, run `seal.bat` once** (that file is sealed). Lucy's shell could
still reach the file; running Lucy under a separate Windows account (plan item Y7) would close that.

With a PIN set, these need it (the chat page asks and remembers it for 2 minutes): Approve / Always allow on an
approval card, changing the safety mode, resuming after a pause, Seal, restoring a backup. Deny and Pause never need
it. Five wrong PINs in 5 minutes: wait. Run these commands with the same environment as Lucy (`LUCY_ROOT`), or set
`LUCY_PIN_FILE` to choose the file.

## Old logs

Before this change the key was in the page URLs, so old log files contain it many times. Clean them, and if logs
were ever shared, change the key:

```powershell
python -m lucy.server.netguard scrub-logs
```

New log lines are cleaned automatically (`api_key=***`).

## Start automatically: start_lucy.ps1

`start_lucy.ps1` refuses a weak key, listens on all interfaces, and restarts Lucy when it crashes or when you press
Restart (exit code 75). Exit code 0 (Stop) or 2 (refused) ends the loop. Log: `runtime\logs\start_lucy.log`.
Try it by hand first, then register it to run at log on:

```powershell
schtasks /Create /TN "Lucy Core" /SC ONLOGON /TR "powershell.exe -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File C:\Users\dimay\Lucy\Lucy_Core\start_lucy.ps1"
```

Use either this or the desktop app, not both (the script will not start a second Lucy on a busy port).

## Desktop app (desktop/)

It loads `http://127.0.0.1:8090`, so it is signed in automatically. Its Stop/Restart calls send the key in the
`X-API-Key` header (read from `DEV_API_KEY`). It starts `python -m lucy.server.server` with `LUCY_SUPERVISED=1`, so the
table above applies: with a strong key the phone can reach the same server.

## Tailscale Serve (https, needed for the mic on the phone)

`tailscale serve` connects to Lucy from 127.0.0.1 but adds forwarding headers, so those requests count as remote:
the phone signs in with the key. Host names under `*.ts.net` are allowed. The cookie gets `Secure` automatically.

## Troubleshooting

| You see | Why | Fix |
|---|---|---|
| "only answers on this PC" | `DEV_API_KEY` missing or weak | set the key, restart Lucy |
| "Host not allowed" | the address you typed is not in the allowlist | use the IP / Tailscale name, or `LUCY_ALLOWED_HOSTS` |
| "Cross-origin request refused" | a write came from another site (or a browser extension) | open Lucy directly |
| sign-in page every time | cookie blocked, or the key changed | allow cookies for the Lucy address; sign in again |
| server exits with code 2 | `LUCY_HOST` is a network address and the key is weak | set the key or use `127.0.0.1` |
| PIN prompt keeps coming back | wrong PIN, or a different `runtime\` | `python -m lucy.server.netguard status` |
