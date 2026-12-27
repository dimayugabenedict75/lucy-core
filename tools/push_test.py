"""Send one test notification to the phone app (plan V8 P2)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
from lucy.proactive import phone_push  # noqa: E402

problem = phone_push.send("Lucy", "Test: if you can read this, I can reach you.")
print("Sent. Close the app first, then look at your phone." if not problem else f"Not sent: {problem}")
