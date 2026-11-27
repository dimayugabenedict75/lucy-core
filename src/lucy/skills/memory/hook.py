"""
Memory Hook Skill for Lucy Core.

Watches user messages for memory-worthy patterns. The server then sends a
{"memory_prompt": {fact, session}} SSE event after the reply; the chat UI shows
"Save to memory? [Yes] [No]" (renderMemoryPrompt in ui/chat.js) and only saves
on an explicit click (POST /api/memory/save, API key required).

Triggers (configurable):
  - "my name is"
  - "call me"
  - "i like"
  - "i prefer"
  - "i always want"
  - "remember that"
  - "i use"
"""

import re
import json
from pathlib import Path

# --- Configurable trigger phrases ---
DEFAULT_TRIGGERS = [
    r"my name is",
    r"call me",
    r"\bi like\b",
    r"\bi prefer\b",
    r"\bi always want\b",
    r"remember that",
    r"\bi use\b",
]

_TRIGGER_PATTERNS = [re.compile(p, re.IGNORECASE) for p in DEFAULT_TRIGGERS]

# Where this skill lives
SKILL_DIR = Path(__file__).parent
TRIGGER_FILE = SKILL_DIR / "triggers.yaml"


def _load_triggers():
    """Load trigger patterns from file, fallback to defaults."""
    if TRIGGER_FILE.exists():
        try:
            import yaml
            with open(TRIGGER_FILE) as f:
                cfg = yaml.safe_load(f) or {}
            patterns = cfg.get("triggers", DEFAULT_TRIGGERS)
            return [re.compile(p, re.IGNORECASE) for p in patterns]
        except Exception:
            pass
    return _TRIGGER_PATTERNS


def detect_memory_candidate(text: str) -> str | None:
    """
    Check if the user message contains a memory-worthy fact.
    Returns the matched phrase + sentence if found, None otherwise.
    """
    patterns = _load_triggers()
    for pattern in patterns:
        if match := pattern.search(text):
            # Return the sentence containing the match
            sentences = re.split(r'[.!?]+', text)
            for sent in sentences:
                if pattern.search(sent):
                    return sent.strip()
            return text.strip()
    return None
