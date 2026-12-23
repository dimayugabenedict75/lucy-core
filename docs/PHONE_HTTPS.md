# Phone over HTTPS (plan V7 I4, V8 B)

**Why:** your phone opens Lucy at `http://100.x.x.x:47820` (the address bar shows a warning triangle). Browsers only
allow the **microphone** (and some audio features) on HTTPS or on the PC itself, so voice from the phone cannot work
over plain http. Tailscale can give Lucy a real HTTPS address inside your tailnet; nothing new to install.

## Easiest: Lucy's Phone link (V8 B)
1. In the Tailscale admin page (login.tailscale.com > DNS) switch on **MagicDNS** and **HTTPS certificates**. Those two
   switches, and signing in to Tailscale, always stay with you.
2. In Lucy on the PC: **Settings > General > Phone link**. It shows what is ready and what is missing, with one plain next step.
3. Press **Switch on**. If Tailscale asks you to allow Serve on your tailnet, Lucy shows a login.tailscale.com link: open it,
   approve, press Switch on again.
4. Scan the QR code with the phone (the phone needs the Tailscale app, signed in to the same account), sign in to Lucy there
   as usual, bookmark the page. **Switch off** undoes it. `.\lucy.ps1 doctor` shows the same state ("Phone link").

What Lucy does and does not do: it only runs `tailscale status` and `tailscale serve` (on / off, for Lucy's own port). It never
switches Serve on by itself, never uses Funnel (the public internet; if Funnel is already on, the page and the doctor warn
you), never replaces a Serve setup that is not hers, and never reads or stores a Tailscale login. The QR holds only the
address, no key. The model has no tool for any of this. If Lucy cannot find Tailscale, set `LUCY_TAILSCALE` to the full path of `tailscale.exe`.

## By hand (same result; type `powershell` first, on the PC)
1. MagicDNS and HTTPS certificates on, as above.
2. `tailscale serve --bg 47820`
3. `tailscale serve status` shows the address, like `https://your-pc.tail1234.ts.net`.

On the phone open that https address (bookmark it). Lucy already accepts `*.ts.net` names; the first time you sign in
with your key like before. Undo: `tailscale serve --https=443 off` (or `tailscale serve reset` if that is all you use Serve for).

## Check
- The address bar shows a lock, no warning triangle.
- Voice tab on the phone: the browser asks for the microphone once.
- The desktop app and the PC browser keep working at `http://127.0.0.1:47820` as before.
- On the phone, if you are still on the http address, the mic message now names the https address to open instead.

Not checked by Claude (no Tailscale in the sandbox): the wording of the real `tailscale` commands on your version (Lucy reads
`status --json` and `serve status --json`, with a text fallback for older versions), that `tailscale serve` passes the sign-in
cookie and the live sync stream (`/api/events`) through; tell Claude if the phone keeps asking you to sign in.
