"""Desktop notifications, the speed-up switch and check-ins to the phone."""
from types import SimpleNamespace

from lucy.proactive import desktop_toast, phone_push
from lucy.proactive.engine import ProactiveEngine
from lucy.server.llm_manager import LLMManager


def test_tests_never_raise_a_real_notification(monkeypatch):
    monkeypatch.setattr(desktop_toast.subprocess, "Popen", lambda *a, **k: (_ for _ in ()).throw(AssertionError("ran")))
    desktop_toast.show("Reminder", "x")


def test_only_check_ins_count_the_phone_as_a_screen(monkeypatch):
    me = SimpleNamespace(ui_clients=lambda: 0)
    monkeypatch.setattr(phone_push, "enabled", lambda: True)
    assert ProactiveEngine._reachable(me, "checkin")
    assert not ProactiveEngine._reachable(me, "greeting") and not ProactiveEngine._reachable(me, "notice")
    monkeypatch.setattr(phone_push, "enabled", lambda: False)
    assert not ProactiveEngine._reachable(me, "checkin")


def test_the_speed_up_switch_writes_the_file_and_reloads(tmp_path):
    import threading
    me = SimpleNamespace(data_dir=tmp_path, _lock=threading.RLock(), state={"active": "a"}, models={"a": {}})
    me._spec_args = lambda: LLMManager._spec_args(me)
    me._save = me.touch = me._remember_model_settings = lambda *a: None
    assert LLMManager.update(me, {"speedup": "on"}) == ["restart"] and me._spec_args()
    assert LLMManager.update(me, {"speedup": "on"}) == []
    assert LLMManager.update(me, {"speedup": "off"}) == ["restart"] and not (tmp_path / "spec.txt").exists()


def test_toasts_are_hers_and_open_their_chat(monkeypatch):
    launched = {}
    monkeypatch.setattr(desktop_toast, "enabled", lambda: True)
    monkeypatch.setattr(desktop_toast, "_register", lambda: True)
    monkeypatch.setattr(desktop_toast.subprocess, "Popen", lambda cmd, env, **k: launched.update(env))
    desktop_toast.show("Reminder", "tea", "abc-123")
    assert launched["LUCY_TOAST_APP"] == "LucyCore.Lucy" and launched["LUCY_TOAST_LAUNCH"] == "lucy-chat:abc-123"
    assert desktop_toast.launch_for('x" --evil') == "" and desktop_toast.launch_for(None) == ""
    names = desktop_toast.registry_entries()
    assert "Lucy" in names.values() and not any("PowerShell" in v for v in names.values())
