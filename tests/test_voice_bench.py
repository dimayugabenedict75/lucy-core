"""Voice benchmark (V5 A1): the player simulation, stream summary, join quality, engine log parsing, the
pipeline split, and a real SSE round trip against a tiny fake lucy_audio."""
import base64
import json
import math
import struct
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from lucy import voice_bench as vb


# -- player simulation ------------------------------------------------------------------------------------------
def test_simulate_playback_counts_a_stutter_when_the_queue_runs_dry():
    # 0.32 s first chunk, the next one 1.0 s later: with 0.3 s of pre-buffer the queue is empty at 0.62 s
    r = vb.simulate_playback([0.0, 1.0], [0.32, 1.28], prebuffer_s=0.3)
    assert r["underruns"] == 1 and r["stall_s"] > 0
    # with enough pre-buffer the same arrivals play through
    assert vb.simulate_playback([0.0, 1.0], [0.32, 1.28], prebuffer_s=0.8)["underruns"] == 0


def test_simulate_playback_steady_faster_than_real_time_never_stutters():
    arrivals = [i * 0.5 for i in range(20)]          # 0.64 s of audio every 0.5 s
    assert vb.simulate_playback(arrivals, [0.64] * 20, 0.0)["underruns"] == 0


def test_min_safe_prebuffer_finds_the_smallest_stutter_free_lead():
    p = vb.min_safe_prebuffer([0.0, 1.0], [0.32, 1.28])
    assert p == 700                                  # 0.32 + p >= 1.0 -> p >= 0.68 -> 700 in 50 ms steps
    assert vb.simulate_playback([0.0, 1.0], [0.32, 1.28], (p - 50) / 1000)["underruns"] == 1


# -- one stream's numbers ---------------------------------------------------------------------------------------
def test_summarize_reports_ttfb_first_chunk_and_speed():
    s = vb.Stream(label="16/12", text_chars=200, arrivals=[1.9, 2.9, 3.85],
                  samples=[int(0.32 * vb.RATE), int(1.28 * vb.RATE), int(1.28 * vb.RATE)], t_end=3.9)
    r = vb.summarize(s)
    assert r["ttfb_ms"] == 1900 and r["first_ms"] == 320 and r["second_gap_ms"] == 1000
    assert abs(r["rtf"] - 2.0 / 2.56) < 0.01        # 2.0 s of work for the 2.56 s after the first chunk
    assert r["underruns@300"] == 1 and r["underruns@800"] == 0


def test_summarize_error_stream():
    assert vb.summarize(vb.Stream(label="x", error="HTTP 500")) == {"label": "x", "error": "HTTP 500"}


# -- join quality -----------------------------------------------------------------------------------------------
def _pcm(values):
    return struct.pack(f"<{len(values)}h", *[max(-32768, min(32767, int(v * 32767))) for v in values])


def test_join_snr_is_high_for_identical_audio_and_drops_with_a_click():
    ref = [0.5 * math.sin(i / 7) for i in range(9600)]
    assert vb.join_snr_db(_pcm(ref), _pcm(ref), [4800]) == 99.0
    clicked = list(ref)
    for i in range(4790, 4810):
        clicked[i] = 0.0                              # a hole right at the join
    snr = vb.join_snr_db(_pcm(clicked), _pcm(ref), [4800])
    assert snr is not None and snr < 30


def test_join_snr_is_none_when_the_speech_differs():
    a = [0.5 * math.sin(i / 7) for i in range(9600)]
    b = [0.5 * math.sin(i / 3 + 1) for i in range(9600)]
    assert vb.join_snr_db(_pcm(a), _pcm(b), [4800]) is None
    assert vb.join_snr_db(_pcm(a), _pcm(a[:5000]), [2000]) is None   # different length


# -- engine log -------------------------------------------------------------------------------------------------
def test_parse_engine_timing_groups_lines_per_request():
    lines = [
        "[TRACE ts=1] cielvox_2_6.streaming.frames_per_event 16",
        "[TIMING ts=1] cielvox_2_6.generate.prompt_ms 41.5",
        "[TIMING ts=1] cielvox_2_6.speech_decoder.streaming_ms 120.2",
        "[TIMING ts=2] cielvox_2_6.speech_decoder.streaming_ms 33.0",
        "[TIMING ts=2] cielvox_2_6.ar.total_ms 1800.0",
        "[TIMING ts=2] cielvox_2_6.speech_decoder.streaming_total_ms 300",
        "[TIMING ts=2] session.wall_ms 2200",
        "[TIMING ts=3] cielvox_2_6.generate.prompt_ms 12",
        "garbage line",
    ]
    reqs = vb.parse_engine_timing(lines)
    assert len(reqs) == 2
    assert reqs[0]["prompt_ms"] == 41.5 and reqs[0]["decoder_event_ms"] == [120.2, 33.0]
    assert reqs[0]["ar.total_ms"] == 1800.0 and reqs[0]["session.wall_ms"] == 2200.0
    assert reqs[1]["decoder_event_ms"] == []


# -- the reply as pieces ----------------------------------------------------------------------------------------
def test_split_like_pipeline_matches_lucys_speech_pipeline():
    pieces = vb.split_like_pipeline(vb.TEXTS["story"])
    assert len(pieces) >= 3
    assert pieces[0].endswith(".") and len(pieces[0]) < 200     # the first sentence alone (talks quickly)
    assert all(len(p) >= 200 for p in pieces[1:-1])             # later pieces gather sentences
    assert " ".join(pieces).split() == vb.TEXTS["story"].split()


def test_simulate_reply_sees_a_stutter_at_a_slow_piece_join():
    def st(ttfb, n, end):
        return vb.Stream(arrivals=[ttfb + i * 0.5 for i in range(n)], samples=[int(0.64 * vb.RATE)] * n, t_end=end)
    fast = [st(0.5, 4, 2.0), st(0.5, 4, 2.0)]
    assert vb.simulate_reply(fast, 0.8)["underruns"] == 0
    slow_join = [st(0.5, 2, 1.0), st(3.0, 4, 5.0)]               # piece 2 needs 3 s for its first sound
    r = vb.simulate_reply(slow_join, 0.8)
    assert r["underruns"] == 1 and r["underruns_at_joins"] == 1 and r["pieces"] == 2


# -- comparing runs ---------------------------------------------------------------------------------------------
def test_compare_lists_better_and_worse():
    old = {"streams": [{"label": "a", "text": "medium", "ttfb_ms": 1900, "rtf": 0.73, "underruns@800": 2}]}
    new = {"streams": [{"label": "a", "text": "medium", "ttfb_ms": 900, "rtf": 0.80, "underruns@800": 0}]}
    out = vb.compare(new, old)
    assert any("ttfb_ms 1900 -> 900 (better)" in x for x in out)
    assert any("rtf 0.73 -> 0.8 (worse)" in x for x in out)


# -- a real SSE round trip --------------------------------------------------------------------------------------
class _FakeAudio(BaseHTTPRequestHandler):
    seen = []

    def log_message(self, *a):
        pass

    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"ok")

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        _FakeAudio.seen.append(body)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for n in (1920 * 4, 1920 * 16):
            ev = {"type": "speech.audio.delta", "audio": base64.b64encode(b"\x00\x01" * n).decode()}
            self.wfile.write(f"data: {json.dumps(ev)}\n\n".encode())
            self.wfile.flush()
        self.wfile.write(b'data: {"type":"speech.audio.done","timing":{}}\n\ndata: [DONE]\n\n')


def test_stream_tts_reads_sse_events_and_sends_the_options():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _FakeAudio)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        s = vb.stream_tts("127.0.0.1", srv.server_address[1], "Hello there.", vb._opts(16, 2), label="16/2",
                          keep_pcm=True)
        assert not s.error and s.samples == [1920 * 4, 1920 * 16] and len(s.pcm) == 1920 * 20 * 2
        assert s.t_end >= s.arrivals[-1] >= s.arrivals[0] >= 0
        body = _FakeAudio.seen[-1]
        assert body["options"] == {"stream_frames_per_event": 16, "stream_lookahead_margin": 2}
        assert body["stream_format"] == "sse" and body["response_format"] == "pcm"
        assert vb._port_alive(srv.server_address[1])
        # no options at all for the engine default (so the bench measures what Lucy got before V5)
        vb.stream_tts("127.0.0.1", srv.server_address[1], "Hi.", vb._opts(None, None))
        assert "options" not in _FakeAudio.seen[-1]
    finally:
        srv.shutdown()


def test_stream_tts_reports_a_dead_server():
    s = vb.stream_tts("127.0.0.1", 1, "Hi.", timeout=2)
    assert s.error and not s.arrivals


def test_markdown_report_has_the_table_and_reply_section():
    rep = {"when": "now", "mode": "quick", "gpu": "", "streams": [
        {"text": "medium", **vb.summarize(vb.Stream(label="16/2", arrivals=[0.9, 1.5], samples=[19200, 38400],
                                                     t_end=1.6))}],
        "reply": [{"setting": "16/2", "piece_chars": [30, 260], "piece_ttfb_ms": [900, 950],
                   **{f"@{p}": {"underruns": 0, "underruns_at_joins": 0, "stall_s": 0.0, "min_safe_prebuffer_ms": 300}
                      for p in (500, 800, 1200)}}]}
    md = vb._md(rep)
    assert "| medium | 16/2 | 900 |" in md and "Whole 60 s reply" in md


def test_cli_dispatches_voice_bench(monkeypatch):
    import lucy.__main__ as M
    seen = []
    monkeypatch.setattr(vb, "main", lambda a: seen.append(list(a)) or 0)
    assert M.main(["voice-bench", "--quick"]) == 0 and seen == [["--quick"]]


def test_bench_reads_the_per_part_frame_timing():
    lines = ["[TIMING ts=1] cielvox_2_6.generate.prompt_ms 40",
             "[TIMING ts=2] cielvox_2_6.lucy.frames 149",
             "[TIMING ts=2] cielvox_2_6.lucy.depth_decode_ms 4470",
             "[TIMING ts=2] cielvox_2_6.lucy.sample_ms 300"]
    r = vb.parse_engine_timing(lines)[0]
    assert r["lucy.frames"] == 149 and r["lucy.depth_decode_ms"] == 4470 and r["lucy.sample_ms"] == 300
    md = vb._md({"when": "x", "mode": "full", "streams": [], "engine": {"16/2+10": r}})
    assert "per 80 ms frame: depth steps 30.0 ms, sampling 2.0 ms" in md


def test_lucy_setting_carries_the_first_event_size():
    label, fpe, la, first = vb.lucy_setting()
    assert (label, fpe, la, first) == ("16/0+12", 16, 0, 12)
    assert vb._setting_opts(vb.lucy_setting()) == {"stream_frames_per_event": 16, "stream_lookahead_margin": 0,
                                                   "stream_first_frames_per_event": 12}
    assert vb._setting_opts(("16/4", 16, 4)) == {"stream_frames_per_event": 16, "stream_lookahead_margin": 4}
    names = [n for n, _ in vb.SPEEDUP_VARIANTS]
    assert names == ["off", "on, normal GPU priority", "on"] and vb.SPEEDUPS_OFF["LUCY_AUDIO_DEPTH_SINGLE"] == "0"
    assert vb.SPEEDUPS_OFF["LUCY_AUDIO_GPU_PRIORITY"] == "normal"


def test_old_reports_are_trimmed(tmp_path):
    for i in range(14):
        for ext in (".json", ".md"):
            (tmp_path / f"20261205-10{i:02d}00{ext}").write_text("{}")
    for i in range(3):
        (tmp_path / f"stt-20261205-10{i:02d}00.json").write_text("{}")
    removed = vb.trim_reports(tmp_path, keep=10)
    assert removed == 8                                           # 4 oldest bench reports x (.json + .md)
    left = sorted(f.name for f in tmp_path.glob("2026*.json"))
    assert len(left) == 10 and left[0] == "20261205-100400.json"  # the newest 10 stay
    assert len(list(tmp_path.glob("stt-*.json"))) == 3            # speech-to-text reports counted separately
    assert vb.trim_reports(tmp_path / "missing") == 0


def test_the_report_says_when_the_chat_busy_part_was_skipped():
    md = vb._md({"when": "x", "mode": "full", "streams": [], "chat_note": "no chat model was loaded"})
    assert "**Note:** no chat model was loaded." in md


def test_xennas_setting_is_measured_idle_and_while_the_chat_model_writes():
    """V6 C0: the cielvox author runs fixed 6-frame chunks with lookahead 12; the user hears her first word cut off
    only while the model is still writing text, so the busy run must include it."""
    from lucy import voice_bench as VB
    assert VB.XENNA == ("6/12 (Xenna)", 6, 12)
    assert VB.XENNA in VB.SETTINGS_FULL and VB.XENNA in VB.SETTINGS_QUICK
    assert VB._setting_opts(VB.XENNA) == {"stream_frames_per_event": 6, "stream_lookahead_margin": 12} or \
        {k: v for k, v in VB._setting_opts(VB.XENNA).items() if k.startswith("stream_")} == \
        {"stream_frames_per_event": 6, "stream_lookahead_margin": 12}
    src = open(VB.__file__, encoding="utf-8").read()
    busy = src[src.index("busy_settings = []"):src.index('report["under_load"], report["chat_port"]')]
    assert "XENNA" in busy and "for st in busy_settings:" in busy and "busy_check(" in busy


def test_a_busy_row_says_whether_the_chat_model_was_really_writing():
    """Session 8: 173 tokens in the whole busy run; the first row ran at RTF 3.7 (the model writing), the next two
    looked idle (the load had stopped). Each row now carries its own tokens/s and a valid flag."""
    from lucy import voice_bench as VB
    assert VB.busy_check(700, 10.0) == {"chat_tokens_during": 700, "chat_tps_during": 70.0, "busy_valid": True}
    assert VB.busy_check(20, 10.0)["busy_valid"] is False
    assert VB.busy_check(0, 0)["busy_valid"] is False


def test_the_chat_load_reports_refused_requests_instead_of_looping():
    import http.server
    import threading
    from lucy import voice_bench as VB

    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            body = b'{"error": "slot busy"}'
            self.send_response(503)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    import time
    with VB.ChatLoad(srv.server_address[1]) as load:
        time.sleep(1.6)
    srv.shutdown()
    assert load.failed >= 1 and "503" in load.error and load.tokens == 0
    assert load.requests <= 3                                   # waits a second between refusals: no tight loop
