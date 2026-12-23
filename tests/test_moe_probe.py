"""`.\\lucy.ps1 moe probe`: asking the running MoE in a few ways and saying which Reasoning-off setup answers.
A fake llama-server plays the failure patterns the real model can show: healthy, loops on thought markers (the forced-budget pattern the 12B showed in the speech test),
answers only when the template says no thinking, spends all its tokens thinking, reads the prompt slowly. What could not be run here: the real MoE."""
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from lucy import moe_probe as P

LOOP = "<|channel>thought<channel|>" * 60
GOOD = "Hi, I'm Lucy. Nice to meet you."


def result(content="", reasoning="", finish="stop", seconds=1.0, **kw):
    return {"error": "", "seconds": seconds, "finish": finish, "content": content, "reasoning": reasoning, "completion_tokens": 10, "prompt_tokens": 30,
            "gen_tps": 20.0, "prompt_tps": 800.0, **kw}


# ------------------------------------------------------------------------------------------ classify
@pytest.mark.parametrize("r,expected", [
    (result(GOOD), "ok"),
    (result(GOOD, reasoning="a bit of thinking"), "ok"),
    (result(LOOP, finish="length"), "marker-loop"),
    (result("<|channel>thought<channel|><|channel>thought<channel|><|channel>thought<channel|><|channel>thought<channel|>"), "marker-loop"),
    (result(""), "empty"),
    (result("   \n"), "empty"),
    (result("<|channel>thought<channel|>"), "empty"),                                        # one empty thought and no answer
    (result("", reasoning="Let me think about this. " * 40, finish="length"), "only-thinking"),
    (result("Hello.", reasoning="Let me think about this. " * 80), "thinks-first"),
    ({"error": "boom", "seconds": 1}, "error"),
])
def test_classify(r, expected):
    assert P.classify(r) == expected


def test_a_real_answer_that_mentions_the_word_thought_is_fine():
    assert P.classify(result("I thought you would ask that. Here is a longer, honest answer about me and what I can do for you.")) == "ok"


def test_parse_result_reads_the_openai_answer_and_timings():
    post = {"ok": True, "json": {"choices": [{"finish_reason": "stop", "message": {"content": "Hi", "reasoning_content": "hm"}}], "usage": {"completion_tokens": 7, "prompt_tokens": 40},
                                 "timings": {"predicted_per_second": 21.34, "prompt_per_second": 612.5}}, "seconds": 2.34}
    r = P.parse_result(post)
    assert r["content"] == "Hi" and r["reasoning"] == "hm" and r["completion_tokens"] == 7 and r["gen_tps"] == 21.3 and r["prompt_tps"] == 612.5 and r["seconds"] == 2.3
    assert P.parse_result({"ok": False, "error": "HTTP 500", "seconds": 1})["error"] == "HTTP 500"
    assert "no choices" in P.parse_result({"ok": True, "json": {}, "seconds": 1})["error"]
    parts = P.parse_result({"ok": True, "json": {"choices": [{"message": {"content": [{"type": "text", "text": "a"}, {"type": "text", "text": "b"}]}}]}, "seconds": 1})
    assert parts["content"] == "a b"


def test_template_summary():
    t = P.summarize_template("{% if enable_thinking %}<|think|>{% endif %}<|channel>thought")
    assert t["enable_thinking"] and t["think_token"] and t["channel_tokens"] and t["present"]
    assert P.summarize_template(None)["present"] is False and P.summarize_template("plain")["enable_thinking"] is False


def test_prompt_text_has_about_the_asked_size():
    assert 15000 <= len(P.prompt_text(4000)) <= 16100 and len(P.prompt_text(1)) >= 1


# ------------------------------------------------------------------------------------------ verdict
def v(a, b, tps=1500.0, state=False):
    return P.verdict({"A": a, "B": b, "C": "ok"}, tps, state)


def test_verdict_template_only_works_through_the_template():
    r = v("marker-loop", "ok")
    assert r["recommend"] == "template" and "--off-mode template" in " ".join(r["lines"])
    assert v("empty", "ok")["recommend"] == "template" and v("only-thinking", "ok")["recommend"] == "template"


def test_verdict_both_looping_points_at_the_forced_budget():
    r = v("marker-loop", "marker-loop")
    assert r["recommend"] == "flag-only" and "reasoning-budget 0" in " ".join(r["lines"]) and "--off-mode flag-only" in " ".join(r["lines"])
    assert v("marker-loop", "empty")["recommend"] == "flag-only"


def test_verdict_both_only_thinking_suggests_a_cap_not_a_flag():
    r = v("only-thinking", "only-thinking")
    assert r["recommend"] is None and "--on-budget 512" in " ".join(r["lines"])


def test_verdict_when_both_answer_the_problem_is_not_the_flag():
    r = v("ok", "ok")
    assert r["recommend"] is None and "not a thinking-flag problem" in " ".join(r["lines"])
    r = v("ok", "marker-loop")
    assert r["recommend"] is None and "Keep the current setup" in " ".join(r["lines"])


def test_verdict_thinks_first_with_reasoning_off_points_at_the_template():
    r = v("thinks-first", "ok", state=False)
    assert r["recommend"] == "template"
    assert v("thinks-first", "ok", state=True)["recommend"] is None                           # Reasoning ON: thinking is expected


def test_verdict_slow_reading_explains_the_reading_message():
    r = v("ok", "ok", tps=250.0)
    text = " ".join(r["lines"])
    assert "250 tokens/s" in text and "32 s" in text and "64 s" in text and "Reading..." in text and "--n-cpu-moe" in text
    assert "not the delay" in " ".join(v("ok", "ok", tps=1500.0)["lines"])
    assert "Reading speed" not in " ".join(v("ok", "ok", tps=0.0)["lines"])


def test_verdict_when_nothing_answers_says_to_check_the_model():
    r = P.verdict({"A": "error", "B": "error", "C": "error"}, 0, None)
    assert r["recommend"] is None and "did not answer" in r["lines"][0]


# ------------------------------------------------------------------------------------------ against a fake llama-server
class Fake:
    def __init__(self, behavior, props=None, tps=1500.0, health=200):
        self.behavior, self.props, self.tps, self.health, self.posts, self.gets = behavior, props if props is not None else {"chat_template": "x enable_thinking y"}, tps, health, [], []
        fake = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, code, obj):
                data = json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                fake.gets.append(self.path)
                if self.path == "/health":
                    return self._send(fake.health, {"status": "ok"})
                if self.path == "/props":
                    return self._send(200, fake.props)
                self._send(404, {})

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                fake.posts.append((self.path, body))
                out = fake.behavior(body)
                if isinstance(out, int):
                    return self._send(out, {"error": "nope"})
                return self._send(200, {"choices": [{"finish_reason": out.get("finish", "stop"), "message": {"content": out.get("content", ""), "reasoning_content": out.get("reasoning", "")}}],
                                        "usage": {"completion_tokens": 12, "prompt_tokens": out.get("prompt_tokens", 30)},
                                        "timings": {"predicted_per_second": 21.5, "prompt_per_second": fake.tps}})
        self.server = HTTPServer(("127.0.0.1", 0), H)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def kwargs_off(body):
    return (body.get("chat_template_kwargs") or {}).get("enable_thinking") is False


@pytest.fixture
def fake_factory():
    made = []

    def make(*a, **k):
        f = Fake(*a, **k)
        made.append(f)
        return f
    yield make
    for f in made:
        f.close()


def test_a_healthy_server_gets_no_recommendation(fake_factory):
    f = fake_factory(lambda body: {"content": GOOD, "prompt_tokens": 4000 if body.get("max_tokens") == 1 else 30})
    rep = P.run_probe(f.port, timeout=10)
    assert rep["up"] and rep["classes"] == {"A": "ok", "B": "ok", "C": "ok"} and rep["speed_tps"] == 1500.0
    text, ver = P.render(rep, False)
    assert ver["recommend"] is None and "Suggested:" not in text and "A as Lucy sends it" in text and "OK" in text


def test_the_probe_sends_exactly_four_small_requests_and_two_reads(fake_factory):
    f = fake_factory(lambda body: {"content": GOOD})
    P.run_probe(f.port, timeout=10, extras={"cache_prompt": True, "custom": 1})
    assert f.gets == ["/health", "/props"] and len(f.posts) == 4 and {p for p, _ in f.posts} == {"/v1/chat/completions"}
    a, b, c, speed = (body for _, body in f.posts)
    assert a["cache_prompt"] is True and a["custom"] == 1 and "chat_template_kwargs" not in a and a["stream"] is False and a["max_tokens"] == 200
    assert b["chat_template_kwargs"] == {"enable_thinking": False} and c["chat_template_kwargs"] == {"enable_thinking": True} and c["max_tokens"] == 300
    assert speed["max_tokens"] == 1 and speed["cache_prompt"] is False and len(speed["messages"][0]["content"]) >= 15000
    assert a["messages"][1]["content"] == P.QUESTION and "tools" not in a                                # no tools, no file access: a plain question


def test_template_only_model_is_recognised(fake_factory):
    f = fake_factory(lambda body: {"content": GOOD} if kwargs_off(body) or body.get("max_tokens") == 1 else {"content": LOOP, "finish": "length"})
    rep = P.run_probe(f.port, timeout=10)
    assert rep["classes"]["A"] == "marker-loop" and rep["classes"]["B"] == "ok"
    text, ver = P.render(rep, False)
    assert ver["recommend"] == "template" and "Suggested: .\\lucy.ps1 moe on --off-mode template" in text and "MARKER-LOOP" in text


def test_a_model_that_loops_whatever_is_asked_gets_the_flag_only_advice(fake_factory):
    f = fake_factory(lambda body: {"content": LOOP, "finish": "length"})
    text, ver = P.render(P.run_probe(f.port, timeout=10), False)
    assert ver["recommend"] == "flag-only" and "--off-mode flag-only" in text


def test_a_model_that_only_thinks(fake_factory):
    f = fake_factory(lambda body: {"content": "", "reasoning": "hmm " * 400, "finish": "length"})
    text, ver = P.render(P.run_probe(f.port, timeout=10), True)
    assert ver["recommend"] is None and "ONLY-THINKING" in text and "--on-budget" in text


def test_slow_reading_is_reported_with_the_waiting_time(fake_factory):
    f = fake_factory(lambda body: {"content": GOOD}, tps=300.0)
    text, _ = P.render(P.run_probe(f.port, timeout=10), False, lucy_prompt_tokens=12000)
    assert "300 tokens/s" in text and "40 s" in text and "80 s" in text


def test_server_errors_are_shown_not_raised(fake_factory):
    f = fake_factory(lambda body: 500)
    rep = P.run_probe(f.port, timeout=10)
    assert rep["classes"] == {"A": "error", "B": "error", "C": "error"}
    text, ver = P.render(rep, None)
    assert "ERROR" in text and "did not answer" in " ".join(ver["lines"])


def test_a_model_that_is_not_loaded_says_what_to_do(fake_factory, capsys):
    rep = P.run_probe(1, timeout=1)                                                       # nothing listens on port 1
    assert rep["up"] is False
    text, _ = P.render(rep, None)
    assert "say hello" in text and "Start Lucy Core" in text
    f = fake_factory(lambda body: {"content": GOOD}, health=503)                           # loading: /health answers 503
    assert P.run_probe(f.port, timeout=5)["up"] is False


def test_the_command_line_exit_codes_and_output(fake_factory, capsys):
    f = fake_factory(lambda body: {"content": GOOD})
    assert P.main(["--port", str(f.port), "--timeout", "10"]) == 0
    out = capsys.readouterr().out
    assert "MoE probe" in out and "Verdict:" in out
    assert P.main(["--port", "1", "--timeout", "1"]) == 2
    assert "No model answers" in capsys.readouterr().out


def test_the_probe_only_talks_to_the_local_machine():
    import inspect
    src = inspect.getsource(P)
    assert "127.0.0.1" in src and "https://" not in src and "http://" not in src.replace('http://127.0.0.1:{port}', "")
