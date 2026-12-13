# Working on Lucy Core (read before changing code)

Rules for any coding session (Claude or human). Where things stand: `docs/HANDOVER_V8.md`; V7's plan and log:
`docs/LUCY_PLAN_V7.md` (the V8 plan is written at the start of V8; older plans in `docs/` are history).

## Never
- Paste, print or commit secrets: `runtime/` (incl. `runtime/secrets/`), `.env`, `google_client_secret.json`,
  `runtime/approval_pin.json`, `DEV_API_KEY`. The pre-commit hook (`python tools/install_hooks.py`) refuses them.
  New secrets go through `lucy/secret_store.py` (DPAPI), never into a plain file or a table (docs/SECRETS.md).
- Replace a slice of a file between two anchors. Edit exact strings only; a slice edit deleted
  `_shutdown_lucy_core_sequence` once and broke Stop/Restart.
- Add a module-level name to `api.py` or a field to a class without grepping the whole file for it first. Two
  silent clashes happened (`_current_session` in api.py, `guard` in TurnState). `tests/test_repo_hygiene.py` now
  catches duplicate and undefined names.

## Files
- Line endings: `ui/chat.html`, `ui/chat.js`, `ui/chat.css`, `*.ps1` use CRLF; most Python is LF but check each
  file (`src/lucy/server/stt.py` is CRLF). Edit with Python `open(p, newline="")`.
- Sealed files (changing one makes Lucy refuse tools until `seal.bat`): `src/lucy/safety/*.py`,
  `tools/registry.py`, `tools/_common.py`, `server/file_guard.py`, `src/lucy/broker/`, `src/lucy/selfdev/`,
  `.core/permissions.yaml`, `.core/mcp.json`, `.core/personas/lucy.md`, `.core/sandbox.yaml`. Say so when you touch one.
- New server logic goes in new modules (`server/netguard.py`, `server/pages.py`, `server/turn_guards.py`), not
  in `api.py` (about 2,700 lines after the C1 split). Routes live in `server/routes_*.py` (pages, admin, sessions,
  skills, extras, safety, memory): `router = APIRouter()`, shared things as `_api.<name>` at call time, included at
  the end of api.py, which re-exports the route functions. Never import a routes_* module before api.py.
- Tools: schema + handler + tier through `tools/registry.py`; never inline tool code in `api.py`.
- `lucy_avatar/` is Rust (no toolchain in Claude's sandbox): keep Rust changes small and list them; the user runs
  `.\lucy.ps1 avatar build`. Never ship `lucy_avatar/target`, `web/vendor/*.js` (Live2D's licensed files) or models.
- Test files are named after the feature they test (`tests/test_chat_search.py`), never after a phase or session.
- Programs started by code tools go through `lucy/winbox.py` (`winbox.popen(argv, kind, ...)`, Job Object on Windows;
  kinds shell / python / tests / tools / laneb, limits in `.core/sandbox.yaml`, docs/SANDBOX.md). Don't call `subprocess.Popen`
  directly for model-written code.

## Security rules
- Every route: `Depends(verify_api_key)`, or an entry with a reason in `PUBLIC` in `tests/test_route_auth.py`.
- Auth: `X-API-Key` header for scripts, the `lucy_session` cookie for browsers. No `?api_key=`, no key in pages.
- UI: model/tool/file/server text only through `escapeHtml()` / `textContent`; markdown through
  `renderMarkdown()` (always DOMPurify). No inline `on*=""` handlers (CSP `script-src-attr 'none'`): use
  `data-click` + `UI_ACTIONS` in chat.js, or `addEventListener`. Nothing loaded from other sites.
- Untrusted text (web, MCP, Drive, GitHub, Downloads) is framed by `safety/taint.py`; add new attack strings to
  `tests/injection_corpus.py`. Text from the PC the user did not type (screen notes, window titles, device names, her
  self-started task goals) goes through `lucy/untrusted.py` (V7 I1): one clean line, marked `[seen]` in prompts,
  screen text into the shared injection pool.
- Anything new that rides in the prompt goes LATE (on the user's message, like facts, skills and V7 D's side-thoughts)
  or at a fixed point (V7 A's compaction summary), never in the stable start (prompt cache, V6 B2).
- An endless stream (SSE) route must be in `tests/test_api_smoke.py` SKIP (V7: `/api/events` hung the whole run).
- Send Claude code with `.\lucy.ps1 share-zip` (source only; V7 G6), never a zip of the whole folder.
- Long-running streams (SSE) are async generators that check `request.is_disconnected()` (`server/log_follow.py`,
  `proactive/web.py`); never a sync generator with `time.sleep` (V7 G1: it leaked a pool thread per viewer).
- Tool results pass `lucy/secret_scan.mask()` before the model sees them.

## Commands
- `.\lucy.ps1 help` lists them: doctor, secrets, backup, disk, db, pin, status, scrub-logs, test, coverage, lint.
  (Plain `python -m lucy...` needs `$env:PYTHONPATH = "<Lucy_Core>\src"` first.)

## Tests
- `python -m pytest tests -q` (~30 min, prints the 25 slowest). Quick: `tools\check.ps1 -Fast`.
- `tests/conftest.py`: tests run on a throw-away mirror of the project (never the real `runtime/`), with a strong
  test key, and all temp files under `%TEMP%\lucy-pytest\run-*`, deleted at the end.
- Every new behaviour gets a test. JS: `tests/js/` (needs `npm install` + `npx playwright install chromium`).
- Check the setup: `.\lucy.ps1 doctor`. Disk: `.\lucy.ps1 disk`. Backups: `docs/BACKUP.md`.
