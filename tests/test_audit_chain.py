"""O4: the audit log is a hash chain; edits and deletions in the middle are detected, old lines are tolerated."""
import json

from lucy.safety import audit as A


def _lines(p):
    return p.read_text(encoding="utf-8").splitlines()


def test_chain_verifies_and_continues_after_reopen(tmp_path):
    p = tmp_path / "audit.jsonl"
    log = A.AuditLog(p)
    for i in range(3):
        log.write(tool="t", n=i, args={"password": "x", "q": "ok"})
    A.AuditLog(p).write(tool="t", n=3)                                   # a new process continues the same chain
    v = A.verify(p)
    assert v == {"ok": True, "chained": 4, "legacy": 0, "problem": None, "line": None}
    rows = [json.loads(x) for x in _lines(p)]
    assert rows[0]["prev"] == "" and all(rows[i]["prev"] == rows[i - 1]["h"] for i in range(1, 4))
    assert rows[0]["args"]["password"] == "***"                          # redaction still applies


def test_edited_line_is_detected(tmp_path):
    p = tmp_path / "audit.jsonl"
    log = A.AuditLog(p)
    for i in range(4):
        log.write(tool="run_shell_command", decision="denied", n=i)
    lines = _lines(p)
    lines[1] = lines[1].replace('"denied"', '"approved"')
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    v = A.verify(p)
    assert not v["ok"] and v["line"] == 2 and "changed" in v["problem"]


def test_deleted_line_is_detected(tmp_path):
    p = tmp_path / "audit.jsonl"
    log = A.AuditLog(p)
    for i in range(4):
        log.write(tool="t", n=i)
    lines = _lines(p)
    del lines[1]
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    v = A.verify(p)
    assert not v["ok"] and v["line"] == 2 and "broken" in v["problem"]


def test_old_unchained_lines_are_tolerated_but_not_after_the_chain(tmp_path):
    p = tmp_path / "audit.jsonl"
    p.write_text('{"ts": "old", "tool": "x"}\n{"ts": "old", "tool": "y"}\n', encoding="utf-8")
    A.AuditLog(p).write(tool="t")
    assert A.verify(p)["ok"] and A.verify(p)["legacy"] == 2
    with open(p, "a", encoding="utf-8") as f:
        f.write('{"ts": "sneaky", "tool": "z"}\n')
    assert not A.verify(p)["ok"]
    assert A.verify(tmp_path / "missing.jsonl")["ok"]


def test_garbage_line_is_reported(tmp_path):
    p = tmp_path / "audit.jsonl"
    A.AuditLog(p).write(tool="t")
    with open(p, "a", encoding="utf-8") as f:
        f.write("not json\n")
    v = A.verify(p)
    assert not v["ok"] and v["line"] == 2
