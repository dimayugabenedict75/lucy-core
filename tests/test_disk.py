"""G6: the runtime disk report (reads only)."""
from lucy import disk


def test_report_sizes_folders_files_and_logs(tmp_path):
    (tmp_path / "logs").mkdir()
    (tmp_path / "logs" / "agent_trace.jsonl").write_bytes(b"x" * 3000)
    (tmp_path / "uploads").mkdir()
    (tmp_path / "uploads" / "big.bin").write_bytes(b"x" * 5000)
    (tmp_path / "lucy_core.log").write_bytes(b"x" * 1000)
    r = disk.report(tmp_path, top=2)
    assert r["total_bytes"] == 9000 and r["logs_bytes"] == 4000
    assert [d["name"] for d in r["folders"]] == ["uploads", "logs", "(top level)"]
    assert [f["path"] for f in r["biggest"]] == ["uploads/big.bin", "logs/agent_trace.jsonl"]
    assert disk.report(tmp_path / "missing")["total_bytes"] == 0


def test_cli_runs(capsys):
    assert disk.main([]) == 0 and "Folders:" in capsys.readouterr().out
    assert disk.main(["--json"]) == 0 and '"total_bytes"' in capsys.readouterr().out
