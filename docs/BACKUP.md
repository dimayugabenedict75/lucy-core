# Backups of Lucy's data

Git keeps the **code**. This keeps what git does not have: chats, memories, persona, skills, settings, the audit
log, learned notes (everything Lucy keeps in `runtime\` and `.core\`). Code: `src/lucy/backup.py`.
Tests: `tests/test_backup.py`.

## Daily backup (set up once)

1. Choose where backups go. Default: `E:\LucyBackups` if you have an E: drive, else `%USERPROFILE%\LucyBackups`.
   Another place (best: a different drive than Lucy):
   ```powershell
   [Environment]::SetEnvironmentVariable("LUCY_BACKUP_DIR", "E:\LucyBackups", "User")
   ```
2. Try it by hand (Lucy may be running):
   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File C:\Users\dimay\Lucy\Lucy_Core\tools\backup_lucy.ps1
   ```
   It prints `Backup OK: ...zip (N files, X MB)`. Every database inside was opened and checked.
3. Run it every day at 03:00:
   ```powershell
   schtasks /Create /TN "Lucy Backup" /SC DAILY /ST 03:00 /TR "powershell.exe -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File C:\Users\dimay\Lucy\Lucy_Core\tools\backup_lucy.ps1"
   ```
   If the PC is often off at 03:00, open Task Scheduler > Lucy Backup > Properties > Settings and tick
   "Run task as soon as possible after a scheduled start is missed".

Log of every run: `runtime\logs\backup.log`.

## What is kept

The newest backup of each of the last 7 days and of each of the last 4 weeks (change with `LUCY_BACKUP_KEEP_DAILY`,
`LUCY_BACKUP_KEEP_WEEKLY`). Backups made just before a restore (`...-pre-restore.zip`) are never deleted
automatically.

## What is in a backup

- Every SQLite database (chats `sessions.sqlite`, memory `knowledge.sqlite`, proactive, jobs, library, desk...),
  copied with SQLite's own online backup, so a copy made while Lucy writes is still whole.
- The other files in `runtime\` and `.core\` (persona, skills, settings, notes, audit log).
- **Not**: logs, caches, the safety layer's file backups, self-dev scratch copies, and secrets (Google token,
  approval PIN, `.env`, files with secret/token/credential/password in the name). **Connector tokens in the chat
  database are blanked** in the copy.

## Look, check, restore

```powershell
.\tools\backup_lucy.ps1 list
.\tools\backup_lucy.ps1 verify latest
.\tools\backup_lucy.ps1 restore latest          # or a name from "list", for example 20261127-030000
```

Restore:
1. Stop Lucy Core first (it refuses while something answers on port 47820).
2. It first makes a `pre-restore` backup of how things are now, so a restore can be undone the same way.
3. It puts back the files that are in the backup. Files not in the backup (secrets, logs, caches) are left alone,
   and your **current** connector tokens are kept.
4. Start Lucy again.
