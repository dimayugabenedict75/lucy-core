"""K8 (user's choice a): in Full-auto, shell commands still ask unless they only read."""
import pytest

from _safety_helpers import Env  # noqa: E402
from lucy.safety import ASK, AUTO  # noqa: E402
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


@pytest.mark.parametrize("cmd", READ_ONLY)
def test_read_only_commands(cmd):
    assert read_only_command(cmd), cmd


@pytest.mark.parametrize("cmd", CHANGES)
def test_commands_that_change_things(cmd):
    assert not read_only_command(cmd), cmd


def test_full_auto_asks_for_changing_commands_only(monkeypatch):
    e = Env("full_auto", monkeypatch)
    try:
        assert e.layer.decide("run_shell_command", "exec", {"command": "git status"}, "s1").level == AUTO
        d = e.layer.decide("run_shell_command", "exec", {"command": "del notes.txt"}, "s1")
        assert d.level == ASK and "Full-auto" in d.reason
        assert e.layer.decide("write_local_file", "write", {"file_path": e.p("work/a.txt"), "content": "x"}, "s1").level == AUTO
    finally:
        e.close()
