# Phone over HTTPS (plan V7 I4)

**Why:** your phone opens Lucy at `http://100.x.x.x:47820` (the address bar shows a warning triangle). Browsers only
allow the **microphone** (and some audio features) on HTTPS or on the PC itself, so voice from the phone cannot work
over plain http. Tailscale can give Lucy a real HTTPS address inside your tailnet; nothing new to install.

## Once (type `powershell` first, on the PC)
1. In the Tailscale admin page (login.tailscale.com > DNS) switch on **MagicDNS** and **HTTPS certificates**.
2. `tailscale serve --bg 47820`
3. `tailscale serve status` shows the address, like `https://your-pc.tail1234.ts.net`.

On the phone open that https address (bookmark it). Lucy already accepts `*.ts.net` names; the first time you sign in
with your key like before. Undo: `tailscale serve --https=443 off`.

## Check
- The address bar shows a lock, no warning triangle.
- Voice tab on the phone: the browser asks for the microphone once.
- The desktop app and the PC browser keep working at `http://127.0.0.1:47820` as before.

Not checked by Claude (no Tailscale in the sandbox): that `tailscale serve` passes the sign-in cookie and the live
sync stream (`/api/events`) through; tell Claude if the phone keeps asking you to sign in.
