# Updating Lucy safely

`.\lucy.ps1 update <zip>` puts an update from Claude (or anyone) in place without the risk of a half-broken Lucy.

1. Stop Lucy (Settings > Stop, or the tray).
2. `.\lucy.ps1 update C:\Users\dimay\Downloads\Lucy_Core_phaseE.zip --dry-run` shows what would change. Look at the
   "SEALED" line: if it lists files, you run `seal.bat` afterwards.
3. `.\lucy.ps1 update C:\Users\dimay\Downloads\Lucy_Core_phaseE.zip` does it: a data backup, a snapshot of every file it
   replaces, the files, then the quick tests (about a minute). If a test fails, everything is put back by itself and the
   output is printed: send it to Claude.
4. Start Lucy. Database changes (if any) happen on that start, with their own backup.

Other commands: `--tests full` (the whole suite, about 5 minutes), `--tests none`, `.\lucy.ps1 update list`,
`.\lucy.ps1 update rollback` (undo the last update by hand), `.\lucy.ps1 update rollback update-20261201-101500`.

The zip may carry `lucy-update.json` with `{"delete": ["tests/test_old_name.py"]}` for files that were renamed; they are
backed up and removed. Zips that try to write into runtime/, .venv/, models/ or secret files are refused as a whole.
