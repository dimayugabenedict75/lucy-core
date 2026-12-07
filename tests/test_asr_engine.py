"""The optional speech-to-text engine "asr" (V5 A6): a dedicated ASR GGUF in its own llama-server on port 47826.
Setup checks, the launch command, Qwen3-ASR output cleaning, a transcription against a fake llama-server, the
round-trip helpers (16 kHz WAV, word error rate) and the STT route wiring."""
import base64
import json
import math
import struct
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from lucy import asr_server as A

ROOT = Path(__file__).resolve().parents[1]


def test_problems_explain_what_is_missing(tmp_path):
    assert "asr.json is missing" in A.problems({})[0]
    gguf = tmp_path / "asr.gguf"
    gguf.write_bytes(b"GGUF")
    assert A.problems({"gguf": str(gguf)}) == ['asr.json has no "mmproj"']
    assert "mmproj not found" in A.problems({"gguf": str(gguf), "mmproj": str(tmp_path / "nope.gguf")})[0]
    mm = tmp_path / "mm.gguf"
    mm.write_bytes(b"GGUF")
    assert A.problems({"gguf": str(gguf), "mmproj": str(mm)}) == []


def test_config_reads_runtime_asr_json_even_with_a_bom(tmp_path, monkeypatch):
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "asr.json").write_bytes(b"\xef\xbb\xbf" + json.dumps({"gguf": "a", "mmproj": "b"}).encode())
    monkeypatch.setattr(A, "_runtime", lambda: tmp_path)
    assert A.config() == {"gguf": "a", "mmproj": "b"}          # PowerShell's Set-Content -Encoding UTF8 writes a BOM


def test_argv_is_a_local_single_slot_llama_server():
    a = A.argv({"gguf": "m.gguf", "mmproj": "p.gguf"}, "llama-server.exe", 47826)
    assert a[0] == "llama-server.exe" and a[a.index("-m") + 1] == "m.gguf" and a[a.index("--mmproj") + 1] == "p.gguf"
    assert a[a.index("--host") + 1] == "127.0.0.1" and a[a.index("--port") + 1] == "47826"
    assert a[a.index("--parallel") + 1] == "1" and a[a.index("-ngl") + 1] == "999"


@pytest.mark.parametrize("raw,want", [
    ("language English<asr_text>Open the second report.", "Open the second report."),
    ("<|en|><|transcribe|> hello   there ", "hello there"),
    ('"Play something calm."', "Play something calm."),
    ("language English<asr_text></asr_text>", ""),
    ("Just text.", "Just text."),
    ("en<asr_text>Hi.", "Hi."),                       # anything before the marker goes
])
def test_clean_strips_asr_markers(raw, want):
    assert A.clean(raw) == want


def test_payload_sends_the_audio_as_input_audio():
    p = A.payload(b"RIFF....WAVE", "Transcribe.")
    parts = p["messages"][0]["content"]
    assert parts[0]["type"] == "input_audio" and base64.b64decode(parts[0]["input_audio"]["data"]) == b"RIFF....WAVE"
    assert parts[1] == {"type": "text", "text": "Transcribe."} and p["temperature"] == 0
    assert len(A.payload(b"x")["messages"][0]["content"]) == 1      # no prompt: audio only


class _FakeLlama(BaseHTTPRequestHandler):
    seen = []

    def log_message(self, *a):
        pass

    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'{"status":"ok"}')

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        _FakeLlama.seen.append(body)
        reply = {"choices": [{"message": {"content": "language English<asr_text>Hello there."}}]}
        data = json.dumps(reply).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def test_transcribe_against_a_fake_llama_server(monkeypatch, tmp_path):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _FakeLlama)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        monkeypatch.setattr(A, "port", lambda: srv.server_address[1])
        monkeypatch.setattr(A, "_runtime", lambda: tmp_path)           # no asr.json: fine, the server already runs
        assert A.running()
        assert A.transcribe(b"RIFFxxxxWAVE") == "Hello there."
        assert _FakeLlama.seen[-1]["messages"][0]["content"][0]["type"] == "input_audio"
    finally:
        srv.shutdown()


def test_ensure_running_refuses_without_setup(monkeypatch, tmp_path):
    monkeypatch.setattr(A, "port", lambda: 1)                          # nothing answers there
    monkeypatch.setattr(A, "_runtime", lambda: tmp_path)
    with pytest.raises(RuntimeError):
        A.ensure_running(timeout_s=1)
    assert A.stop() is False


def test_wav_16k_makes_a_mic_like_wav():
    pcm = struct.pack("<2400h", *[int(8000 * math.sin(i / 5)) for i in range(2400)])   # 0.1 s at 24 kHz
    wav = A.wav_16k(pcm)
    assert wav[:4] == b"RIFF" and wav[8:12] == b"WAVE"
    rate = struct.unpack("<I", wav[24:28])[0]
    n = struct.unpack("<I", wav[40:44])[0] // 2
    assert rate == 16000 and n == 1600


def test_word_error_rate():
    assert A.wer("Open the second report.", "open the second report") == 0.0
    assert A.wer("open the second report", "open the report") == 0.25          # one word missing
    assert A.wer("play calm music", "play some calm music") == round(1 / 3, 3)    # one word added
    assert A.wer("", "") == 0.0


def test_bench_rows_summarize_each_engine():
    from lucy import voice_bench as vb
    rows = vb.stt_rows({"llm": [("open the report", "open the report", 1.2), ("play music", "play some music", 0.8)],
                        "asr": [("x", "connection refused")]})
    llm = next(r for r in rows if r["engine"] == "llm")
    assert llm["sentences"] == 2 and llm["median_ms"] == 1000 and llm["wer"] == 0.25
    assert llm["worst"] == {"said": "play music", "heard": "play some music"}
    assert next(r for r in rows if r["engine"] == "asr")["error"] == "connection refused"


def test_stt_route_knows_the_asr_engine():
    src = (ROOT / "src/lucy/server/stt.py").read_text(encoding="utf-8")
    assert 'STT_ENGINE in ("llm", "audio", "asr")' in src
    assert "text = await _transcribe_with_asr(data)" in src
    assert "asyncio.to_thread(asr_server.transcribe, wav)" in src


def test_shutdown_stops_the_asr_server():
    src = (ROOT / "src/lucy/server/api.py").read_text(encoding="utf-8")
    assert "if asr_server.stop():" in src


def test_asr_port_is_reserved_and_unique():
    from lucy import ports
    assert ports.ASR == 47826 and ports.ALL["asr"] == ports.ASR
    assert len(set(ports.ALL.values())) == len(ports.ALL)
