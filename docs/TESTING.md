# Running the tests

```powershell
cd C:\Users\dimay\Lucy\Lucy_Core
python -m pytest
```

Settings are in `pytest.ini` and `tests/conftest.py`.

## Temp files

Everything a test run writes to the temp folder goes into **one folder per run**:
`%TEMP%\lucy-pytest\run-<date>-<time>-<pid>`. It is deleted when the run ends. If a run crashes or you stop it,
the next run deletes the leftovers. pytest's own `tmp_path` folders live inside it too and are not kept.

Tests also never touch your real data: they work on a copy of the project with an empty `runtime\` (see the top of
`tests/conftest.py`).

### One-time cleanup of the old junk

Older test runs left folders directly in `%TEMP%` (`pytest-of-dimay`, `tmp...`, `lucy_test_root_...`). Either use
Windows Disk Cleanup ("Temporary files"), or delete everything in `%TEMP%` older than a day (files still in use are
skipped):

```powershell
Get-ChildItem $env:TEMP | Where-Object LastWriteTime -lt (Get-Date).AddDays(-1) |
    Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
```

## Why it is slow, and what helps

Each run prints its **25 slowest tests** at the end (`--durations=25` in `pytest.ini`). The same tests take about
1.5 minutes on Linux and about 30 minutes on Windows, so most of the time is Windows itself, not the test code:

1. **Microsoft Defender scans every file and process the tests create.** Excluding only the test temp folder usually
   helps the most. In an **administrator** PowerShell:
   ```powershell
   Add-MpPreference -ExclusionPath "$env:TEMP\lucy-pytest"
   ```
   (Only that folder: it holds nothing but throw-away test files. Undo with `Remove-MpPreference -ExclusionPath ...`.)
2. **Starting a process is slow on Windows** (many tests start a small python or powershell).
3. **Connecting to a port nobody listens on takes ~2 s on Windows** (instantly refused on Linux). Tests that check the
   model servers while they are off pay this.

Send the "slowest 25 durations" list to Claude to fix the worst tests one by one. Running tests in parallel
(pytest-xdist) is possible later, after the slow and port-sharing tests are known.

## Coverage and lint

- `.\lucy.ps1 coverage` runs the tests and lists, per module, how much code no test touches (needs
  `.venv\Scripts\python.exe -m pip install pytest-cov`). Full report: `runtime\coverage\index.html`.
- `.\lucy.ps1 lint` runs ruff with the settings in `ruff.toml` (needs `pip install ruff`).
