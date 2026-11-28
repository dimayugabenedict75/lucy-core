# Lucy Core: user guide

The short version of how to run, use and look after Lucy. Details live in the other docs (linked below).

## Starting and stopping

- **Desktop app**: opens Lucy and signs you in by itself. Settings > Restart / Stop.
- **Without the app**: `start_lucy.ps1` (keeps Lucy running, restarts her after a crash or a Restart click). To start
  at log on, see `docs/NETWORK_AND_LOGIN.md`, "Start automatically".
- **Phone**: open the Tailscale address (use the `https` one for the mic), sign in once with your key, and the browser
  remembers you for 14 days. Settings > General > Signed-in devices lists every device; "Sign out" removes one.

## The two models

- **Lucy 4B**: chatty, human-like, good for conversation, reminders, quick questions and simple tools.
- **Lucy 12B**: the careful one for coding and multi-step work (reading code, editing files, running tests).
- Pick the model in Settings > Model. When a game fills the graphics card while the 12B is loaded, Lucy switches to
  the 4B and back later (game mode); after a while without chatting both models unload by themselves.

## Safety modes (Settings > Safety)

- **Ask for risky** (default): reading is free; changes on drive C:, risky commands and Lucy's own files ask first.
- **Full auto**: most things run by themselves, but shell commands that change things, Lucy's own files and settings,
  and anything copied from a web page still ask.
- **Approval PIN**: if you set one (`.\lucy.ps1 pin set`), approving a request, changing the mode, resuming and sealing
  ask for it. Deny and Pause never do.
- **Seal**: if you change Lucy's safety files yourself, Lucy refuses tools until you seal (`seal.bat` or Settings >
  Safety > Seal). If you did NOT change anything and Lucy asks you to seal, something else did: do not seal, ask.
- After 10 deletes or moves in one reply Lucy stops and asks before changing more.

## Everyday commands (PowerShell, in the Lucy_Core folder)

| Command | What it does |
|---|---|
| `.\lucy.ps1 doctor` | checks the whole setup; every line says PASS, WARN or FAIL with a fix |
| `.\lucy.ps1 backup` | a backup right now (`.\lucy.ps1 backup list`, `backup restore latest`) |
| `.\lucy.ps1 secrets` | the encrypted store for the Google sign-in and connector tokens |
| `.\lucy.ps1 skills` | changes to skills and self-written tools since you last approved them |
| `.\lucy.ps1 db` / `db --fix` | database health / tidy up (fix: with Lucy stopped) |
| `.\lucy.ps1 disk` | what takes space in `runtime\` |
| `.\lucy.ps1 evals` | behaviour tests against the running Lucy (switch the model first) |
| `.\lucy.ps1 test` | the full test suite (about 4 minutes) |
| `.\lucy.ps1 help` | everything else |

## Looking after her

- **Backups**: daily at 03:00 once the task is set up (`docs/BACKUP.md`). Restore needs Lucy stopped.
- **Health panel** (the heartbeat icon): servers, graphics memory, setup check, disk, model speed, tool success rates.
- **Alerts**: Lucy tells you in chat when a model fails, the disk runs low, backups stop, a database is damaged, the
  audit log was edited, safety files or skills changed.
- **Keys and secrets**: the API key is the `DEV_API_KEY` Windows setting (it does not rotate by itself; how to change
  it: `docs/NETWORK_AND_LOGIN.md`). Google sign-in and tokens: `docs/SECRETS.md`. Never paste keys into chats.
- **Sharing code**: use `tools\phase1_finish.ps1` (step 4) to make a clean zip; never share `runtime\`, `.venv\`,
  `google_client_secret.json`.

## More

`docs/NETWORK_AND_LOGIN.md` (sign-in, phone, PIN), `docs/SECRETS.md`, `docs/BACKUP.md`, `docs/TESTING.md`,
`docs/ARCHITECTURE.md` (how the code fits together), `CLAUDE.md` (rules for changing code), `LUCY_PLAN_V2.md`
(what was done and why).
