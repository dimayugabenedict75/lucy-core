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

## llama.cpp (plan V5 A6)

Lucy's chat models run in llama.cpp's llama-server. Newer builds go NEXT TO the old one, never over it:

1. `.\lucy.ps1 llama fetch`: downloads the newest Windows Vulkan release that is at least 14 days old into
   `%LOCALAPPDATA%\Lucy\llama.cpp\<tag>\` (or `fetch <tag>` for a specific one).
2. Close Lucy, then `.\lucy.ps1 llama bench`: llama-bench old vs new on the 4B (prompt reading pp2048, writing tg32,
   flash attention on/off, KV f16/q8_0). Report in `runtime\logs\llama_bench\`.
3. `.\lucy.ps1 llama use <tag>` writes `runtime\data\llama_exe.json`; restart Lucy. The startup self-check and the
   doctor show the version and flag any launch flag the new build does not know.
4. Use Lucy a while, then `.\lucy.ps1 llama speed` (prompt reading / writing speed inside Lucy, from the logs).
5. Anything wrong: `.\lucy.ps1 llama rollback` and restart.
