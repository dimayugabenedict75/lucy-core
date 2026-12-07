"""Speech-to-text route (V5 B6: it had no tests): transcript clean-up, the WAV checks, and engine choice."""
import pytest

WAV = b"RIFF" + b"\x24\x00\x00\x00" + b"WAVEfmt " + b"\x00" * 24


@pytest.fixture
def stt():
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from lucy.server import stt as S
    return S


@pytest.fixture
def client(stt):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    app = FastAPI()
    app.include_router(stt.router)
    return TestClient(app)


@pytest.mark.parametrize("raw,want", [
    ('"Open the second report."', "Open the second report."),
    ("Transcript: play something calm", "play something calm"),
    ("Here is the transcription - hello   there", "hello there"),
    ("[no speech]", ""),
    ("(silence)", ""),
    ("Nothing to add here", "Nothing to add here"),
])
def test_clean_transcript(stt, raw, want):
    assert stt._clean_transcript(raw) == want


def test_only_real_wav_recordings_are_accepted(client):
    assert client.post("/api/stt", files={"file": ("a.wav", b"", "audio/wav")}).status_code == 400
    assert client.post("/api/stt", files={"file": ("a.mp3", b"ID3....", "audio/mpeg")}).status_code == 415


def test_each_engine_is_used_when_chosen(stt, client, monkeypatch):
    seen = []

    async def llm(wav):
        seen.append("llm")
        return "from the chat model"

    async def asr(wav):
        seen.append("asr")
        return "from the asr server"

    async def audio(wav, language):
        seen.append(("audio", language))
        return "from lucy_audio"
    monkeypatch.setattr(stt, "_transcribe_with_llm", llm)
    monkeypatch.setattr(stt, "_transcribe_with_asr", asr)
    monkeypatch.setattr(stt, "_transcribe_with_audio_server", audio)
    for engine, text in (("llm", "from the chat model"), ("asr", "from the asr server"), ("audio", "from lucy_audio"),
                         ("nonsense", "from the chat model")):
        monkeypatch.setattr(stt, "STT_ENGINE", engine)
        r = client.post("/api/stt", files={"file": ("a.wav", WAV, "audio/wav")}, data={"language": "en"})
        assert r.status_code == 200 and r.json()["text"] == text
        assert client.get("/api/stt/status").json()["engine"] == (engine if engine != "nonsense" else "llm")
    assert seen == ["llm", "asr", ("audio", "en"), "llm"]


def test_asr_engine_not_set_up_is_a_clear_503(stt, client, monkeypatch, tmp_path):
    from lucy import asr_server
    monkeypatch.setattr(asr_server, "port", lambda: 1)
    monkeypatch.setattr(asr_server, "_runtime", lambda: tmp_path)
    monkeypatch.setattr(stt, "STT_ENGINE", "asr")
    r = client.post("/api/stt", files={"file": ("a.wav", WAV, "audio/wav")})
    assert r.status_code == 503 and "asr.json is missing" in r.json()["detail"]
