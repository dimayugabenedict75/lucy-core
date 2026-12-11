"""Repo hygiene: R4 (dependency lock covers requirements.txt), C3 (only one memory hook module is used)."""
import re

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def test_requirements_lock_pins_every_requirement():
    lock = (ROOT / "requirements.lock").read_text(encoding="utf-8")
    pinned = {re.sub(r"[-_.]+", "-", ln.split("==")[0]).lower() for ln in lock.splitlines()
              if "==" in ln and not ln.startswith("#")}
    wanted = set()
    for ln in (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines():
        name = ln.split("#")[0].strip()
        if name:
            wanted.add(re.sub(r"[-_.]+", "-", re.split(r"[<>=!~\[ ]", name)[0]).lower())
    known_gaps = set()
    for ln in lock.splitlines():
        if ln.startswith("# NOT INSTALLED") and ":" in ln:
            known_gaps |= {re.sub(r"[-_.]+", "-", n.strip()).lower() for n in ln.split(":", 1)[1].split(",")}
    assert wanted and wanted <= pinned | known_gaps, wanted - pinned - known_gaps


def test_nothing_imports_the_duplicate_memory_hook():
    hits = []
    for p in (ROOT / "src" / "lucy").rglob("*.py"):
        if "tools_user" in p.parts:
            continue
        if re.search(r"lucy\.memory\.hook|from lucy\.memory import hook", p.read_text(encoding="utf-8", errors="replace")):
            hits.append(str(p))
    assert not hits, hits




def _undefined_names(path):
    """Names READ somewhere in the file but defined nowhere in it (and not builtins): a deleted function, a typo.
    Crude on purpose (no scopes), so it has no false alarms on this code base; pyflakes/ruff would be stricter."""
    import ast
    import builtins
    tree = ast.parse(path.read_text(encoding="utf-8"))
    defined = set(dir(builtins)) | {"__file__", "__name__", "__doc__", "__spec__", "__path__", "__builtins__"}
    for n in ast.walk(tree):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            defined.add(n.name)
        elif isinstance(n, ast.Name) and isinstance(n.ctx, (ast.Store, ast.Del)):
            defined.add(n.id)
        elif isinstance(n, ast.arg):
            defined.add(n.arg)
        elif isinstance(n, (ast.Import, ast.ImportFrom)):
            defined.update((a.asname or a.name).split(".")[0] for a in n.names)
        elif isinstance(n, ast.ExceptHandler) and n.name:
            defined.add(n.name)
        elif isinstance(n, (ast.Global, ast.Nonlocal)):
            defined.update(n.names)
        elif isinstance(n, ast.MatchAs) and n.name:
            defined.add(n.name)
    return sorted({f"{n.id} (line {n.lineno})" for n in ast.walk(tree)
                   if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load) and n.id not in defined})


def test_no_undefined_names_in_lucy_code():
    """2026-11-28: an edit deleted _shutdown_lucy_core_sequence and broke Stop and Restart; this catches that."""
    bad = {}
    for p in (ROOT / "src" / "lucy").rglob("*.py"):
        if "tools_user" not in p.parts:
            missing = _undefined_names(p)
            if missing:
                bad[str(p.relative_to(ROOT))] = missing[:5]
    assert not bad, bad


def test_no_class_defines_the_same_field_twice():
    """2026-11-28: a new TurnState field named `guard` was silently overwritten by an existing one (53 tests broke).
    In a dataclass the LAST definition wins without any warning, so catch it here."""
    import ast
    import collections
    bad = {}
    for p in (ROOT / "src" / "lucy").rglob("*.py"):
        if "tools_user" in p.parts:
            continue
        for node in ast.walk(ast.parse(p.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ClassDef):
                names = [s.target.id for s in node.body if isinstance(s, ast.AnnAssign) and isinstance(s.target, ast.Name)]
                names += [t.id for s in node.body if isinstance(s, ast.Assign) for t in s.targets if isinstance(t, ast.Name)]
                names += [s.name for s in node.body if isinstance(s, (ast.FunctionDef, ast.AsyncFunctionDef))]
                dup = [k for k, v in collections.Counter(names).items() if v > 1]
                if dup:
                    bad[f"{p.relative_to(ROOT)}:{node.name}"] = dup
    assert not bad, bad


def test_no_module_defines_the_same_top_level_name_twice():
    """The api.py `_current_session` clash (2026-11-27): a later def/assignment silently replaced an earlier one."""
    import ast
    import collections
    bad = {}
    for p in (ROOT / "src" / "lucy").rglob("*.py"):
        if "tools_user" in p.parts:
            continue
        tree = ast.parse(p.read_text(encoding="utf-8"))
        names = [n.name for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))]
        dup = [k for k, v in collections.Counter(names).items() if v > 1]
        if dup:
            bad[str(p.relative_to(ROOT))] = dup
    assert not bad, bad


def test_lucys_own_settings_always_ask_before_changes():
    """Phase 5 review (2026-11-29): runtime/data/llm_models.json names the program started as the model server; in
    Full-auto only ask_paths ask, so runtime/data must be one of them (and src, ui, .core stay there too)."""
    import yaml
    cfg = yaml.safe_load((ROOT / ".core" / "permissions.yaml").read_text(encoding="utf-8"))
    ask = cfg.get("ask_paths") or []
    for need in ("{LUCY_ROOT}/runtime/data", "{LUCY_ROOT}/src", "{LUCY_ROOT}/ui", "{LUCY_ROOT}/.core"):
        assert need in ask, need


# V6 A1: files the user deleted in session 7 are not mentioned as if they still existed (the plans and handovers are
# history and may name them).
DELETED_FILES = ("launch_server.bat", "HUB_TOOLS_README.md", "llama_pin.py", "install_proactive.py",
                 "fix_timestamps.py", "after_update.py")


def test_no_mentions_of_deleted_files():
    hits = []
    for top in ("src", "docs", "tools", "ui", "tests", "evals", ".core"):
        for p in (ROOT / top).rglob("*"):
            if not p.is_file() or p.suffix.lower() not in {".py", ".md", ".js", ".html", ".css", ".ps1", ".bat", ".yaml",
                                                          ".json", ".txt"}:
                continue
            if re.match(r"(LUCY_PLAN_V\d+|HANDOVER(_V\d+)?)\.md$", p.name) or "node_modules" in p.parts \
                    or p.name == "test_repo_hygiene.py" or "tools_user" in p.parts:
                continue
            text = p.read_text(encoding="utf-8", errors="replace")
            hits += [f"{p.relative_to(ROOT)}: {name}" for name in DELETED_FILES if name in text]
    for p in ROOT.glob("*"):
        if p.is_file() and p.suffix.lower() in {".md", ".ps1", ".bat", ".yaml", ".txt"}:
            text = p.read_text(encoding="utf-8", errors="replace")
            hits += [f"{p.name}: {name}" for name in DELETED_FILES if name in text]
    assert not hits, hits
