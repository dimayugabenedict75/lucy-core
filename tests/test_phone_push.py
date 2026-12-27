"""V8 P2: nothing is sent without the key, and the message text stays on the PC unless asked."""
from lucy import paths
from lucy.proactive import phone_push as P


def test_off_without_the_key_and_private_by_default(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "RUNTIME", tmp_path)
    assert not P.enabled() and P.send("Reminder", "x") == "no key file"
    body = lambda: P.message("Reminder", "take   the\nbins out")["message"]["notification"]["body"]
    assert "bins" not in body()
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "push_show_text").write_text("")
    assert body() == "take the bins out"


def test_a_broken_key_is_reported_not_raised(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "RUNTIME", tmp_path)
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "fcm_service_account.json").write_text("not json")
    assert P.send("t", "x")
