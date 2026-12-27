"""Plan V8 I1: how fast the loaded model writes, on copy-heavy and ordinary requests. Run it with the speed-up off,
then on (see docs/SPEC.md). Talks to the llama.cpp server Lucy started; changes nothing."""
import json
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
from lucy import ports  # noqa: E402

CODE = "\n".join(f"def price_{n}(amount):\n    total = amount * {n}\n    return round(total, 2)\n" for n in range(1, 13))
TEXT = " ".join(f"Rule {n}: the workshop opens at {n % 12 + 1} and every tool goes back on shelf {n}." for n in range(1, 25))
CASES = [
    ("rewrite code", "Repeat this whole file exactly, changing only one thing: price_6 rounds to 3 places:\n\n" + CODE),
    ("quote a text", "Quote rules 5 to 20 word for word:\n\n" + TEXT),
    ("normal chat", "Suggest how to spend a quiet rainy evening, in about 150 words."),
]


def alive(port):
    try:
        urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=3).close()
        return True
    except OSError:
        return False


def ask(port, prompt):
    body = json.dumps({"messages": [{"role": "user", "content": prompt}], "temperature": 0, "max_tokens": 700,
                       "cache_prompt": False, "chat_template_kwargs": {"enable_thinking": False}}).encode()
    req = urllib.request.Request(f"http://127.0.0.1:{port}/v1/chat/completions", body,
                                 {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=600) as r:
        return json.loads(r.read()).get("timings", {})


def main():
    port = next((p for p in (ports.LLM_12B, ports.LLM_4B) if alive(p)), None)
    if port is None:
        raise SystemExit("No model is loaded. Load one in Lucy first.")
    print(f"model server on port {port} | {'request':14} tok/s  tokens  guesses accepted")
    for name, prompt in CASES:
        t = ask(port, prompt)
        guessed = f"{t.get('draft_n_accepted', 0)}/{t['draft_n']}" if t.get("draft_n") else "none"
        print(f"{'':27}{name:14} {t.get('predicted_per_second', 0):5.1f}  {t.get('predicted_n', 0):6}  {guessed}")


if __name__ == "__main__":
    main()
