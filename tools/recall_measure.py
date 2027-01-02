#!/usr/bin/env python3
"""Plan V9 J: measure recall on your own memories before fixing the gates.

Run it while Lucy is running:  python tools/recall_measure.py
Or ask about your own questions:  python tools/recall_measure.py "what is my favourite drink"
It asks Lucy which memories each of your last 40 messages would recall, and writes the scores to
runtime/recall_measure.txt. That file holds your messages and memories: read it before you send it to anyone.
Changes nothing.
"""
import json
import os
import sqlite3
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
from lucy import ports  # noqa: E402
from lucy.memory import journal  # noqa: E402

URL = os.environ.get("LUCY_URL", f"http://127.0.0.1:{ports.CORE}")
KEY = os.environ.get("DEV_API_KEY", "dev-harness")


def explain(text: str) -> dict:
    request = urllib.request.Request(f"{URL}/api/memory/explain?q={urllib.parse.quote(text[:500])}",
                                     headers={"X-API-Key": KEY})
    with urllib.request.urlopen(request, timeout=20) as answer:       # noqa: S310 - our own server
        return json.load(answer)


def main() -> None:
    if sys.argv[1:]:
        messages = [{"content": question} for question in sys.argv[1:]]
    else:
        db = sqlite3.connect(f"file:{(ROOT / 'runtime' / 'sessions.sqlite').as_posix()}?mode=ro", uri=True)
        messages = [m for m in journal.read(db, role="user", limit=200) if len(m["content"].split()) >= 3][-40:]
    out = []
    for m in messages:
        try:
            result = explain(m["content"])
        except urllib.error.HTTPError as e:
            if e.code in (401, 403):
                sys.exit("Lucy refused the key. Set DEV_API_KEY in this window to the key she was started with.")
            raise
        except urllib.error.URLError as e:
            sys.exit(f"Lucy did not answer at {URL} ({e.reason}). Start Lucy first, or set LUCY_URL.")
        out.append(f"\n## {' '.join(m['content'].split())[:160]}\n   ({result['mode']}, gate {result['floor']})")
        for row in [r for r in result["rows"] if r["score"] is not None][:6]:
            out.append(f"   {row['score']:.3f} {'pinned ' if row['pinned'] else ''}{row['text'][:110]}")
    target = ROOT / "runtime" / "recall_measure.txt"
    target.write_text("\n".join(out), encoding="utf-8")
    print("\n".join(out) if sys.argv[1:] else f"{len(messages)} messages measured: {target}")


if __name__ == "__main__":
    main()
