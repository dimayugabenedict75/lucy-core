"""Lucy's own port block (2026-12-01): lucy/ports.py is the one place; old 80xx defaults in saved settings move over;
nothing else in the code hard-codes an old port."""
import json
import re
from pathlib import Path

from lucy import ports as P

ROOT = Path(__file__).resolve().parents[1]


def test_the_block():
    assert (P.CORE, P.LLM_12B, P.LLM_4B, P.STELLA, P.AUDIO, P.AVATAR) == (47820, 47821, 47822, 47823, 47824, 47825)
    assert len(set(P.ALL.values())) == len(P.ALL)
    assert all(47820 <= p <= 47829 for p in P.ALL.values())
    assert all(p < 49152 for p in P.ALL.values())                      # below Windows' dynamic range


def test_env_overrides_and_bad_values(monkeypatch):
    assert P._p("LUCY_PORT_X", 47826) == 47826
    monkeypatch.setenv("LUCY_PORT_X", "50001")
    assert P._p("LUCY_PORT_X", 47826) == 50001
    for bad in ("abc", "0", "70000", " "):
        monkeypatch.setenv("LUCY_PORT_X", bad)
        assert P._p("LUCY_PORT_X", 47826) == 47826


def test_old_defaults_migrate_and_others_stay():
    assert [P.migrate(p) for p in (8090, 8080, 8081, 8092, 8091)] == [47820, 47821, 47822, 47823, 47824]
    assert P.migrate(9999) == 9999 and P.migrate("x") == "x"


def test_saved_model_settings_move_to_the_new_ports(tmp_path):
    from lucy.server.llm_manager import DEFAULT_MODELS_CFG, LLMManager
    (tmp_path / "data").mkdir()
    old = json.loads(json.dumps(DEFAULT_MODELS_CFG))
    for m, port in zip(old["models"], (8080, 8081)):
        m["port"] = port
    (tmp_path / "data" / "llm_models.json").write_text(json.dumps(old))
    m = LLMManager(runtime=tmp_path)
    assert sorted(x["port"] for x in m.models.values()) == [47821, 47822]


def test_saved_stella_settings_move(tmp_path):
    from lucy.server.embed_manager import EmbedServer
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "embed.json").write_text(json.dumps({"port": 8092}))
    a = EmbedServer(runtime=tmp_path).build_argv()
    assert a[a.index("--port") + 1] == "47823"


def test_no_old_port_left_in_the_code():
    allowed = {"src/lucy/ports.py", "src/lucy/safety/policy.py", "src/lucy/selfdev/smoke.py"}
    pat = re.compile(r"(?<![\w.])(8080|8081|8090|8091|8092)(?![\w.])")
    bad = []
    for f in list((ROOT / "src").rglob("*.py")) + [ROOT / "ui" / "chat.js", ROOT / "ui" / "chat.html",
                                                    ROOT / "desktop_tauri" / "src" / "main.rs", ROOT / "start_lucy.ps1"]:
        rel = f.relative_to(ROOT).as_posix()
        if rel in allowed or "tools_user" in rel or not f.is_file():
            continue
        for no, line in enumerate(f.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            code = line.split("#", 1)[0] if f.suffix == ".py" else line
            if pat.search(code) and "was 80" not in line and '"""' not in line and "SSRF" not in line:
                bad.append(f"{rel}:{no}: {line.strip()[:90]}")
    assert not bad, bad


def test_lucys_own_api_on_the_new_port_still_asks():
    from lucy.safety import policy
    for cmd in ("curl http://127.0.0.1:47820/api/safety/mode", "irm http://localhost:47820/api/sessions"):
        assert any(m in cmd.lower() for m in policy.SAFETY_MARKERS), cmd
