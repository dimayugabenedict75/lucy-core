from fastapi import FastAPI, HTTPException, Request, UploadFile, File, Form
from fastapi.responses import StreamingResponse, HTMLResponse, FileResponse, JSONResponse, Response, RedirectResponse
from urllib.parse import quote
from pydantic import BaseModel
from typing import List, Dict, Optional, Any, Iterator, Iterable
import httpx
import asyncio
import logging
import time
import json
import os
import subprocess
import zlib
from pathlib import Path

# --- Lucy Core Imports ---
import re
import sys
# Put THIS project's src/ first so another install of `lucy` (e.g. the Hermes
# venv's editable agents-harness) can't shadow it. Derived from this file's
# location rather than a hardcoded user path.
_SRC_DIR = str(Path(__file__).resolve().parents[2])
if _SRC_DIR in sys.path:
    sys.path.remove(_SRC_DIR)
sys.path.insert(0, _SRC_DIR)

from lucy.memory.manager import MemoryManager
from lucy import persona as _persona_mod
from lucy.skills.memory.hook import detect_memory_candidate
from lucy.skills.skills_manager import SkillsManager
from lucy.server.voice_control import router as voice_router
from lucy import paths as _paths
from contextvars import ContextVar
from lucy.server.llm_manager import llm                      # model switching, temperature, reasoning, KV cache
from lucy.server.embed_manager import embed_server           # Stella embed server (port 47823): starts lazily, stops when idle
from lucy.server.supervisor import Supervisor                # idle unload (games), crash restart
from lucy.server import health as _health, db_migrate as _db_migrate
from lucy.memory.semantic import SemanticIndex               # search past chats / files by meaning
from lucy.server.agent_loop import AgentLoop, LoopConfig     # reliable tool-calling loop (retries, validation, ...)
from lucy.server.tts_filter import TTSStreamFilter, clean_for_speech   # only speakable words reach the voice
from lucy.server import file_guard                           # path resolution, tolerant edits, syntax checks, backups
from lucy.server.stickers_tool import StickerLibrary, send_sticker as _send_sticker
from lucy.server import library as _library_mod            # persistent file/image cache + Library view
from lucy.server.harness_info import build_harness_digest   # accurate map of Lucy Core for the agent
from lucy import proactive as _proactive                    # reminders, follow-ups, greetings (Lucy can speak first)
from lucy import autonomy as _autonomy                      # P8: persistent job queue (tasks, schedules, budgets, parked approvals)
from lucy import safety as _safety                          # P1: permissions, approvals, audit, undo, constitution lock
from lucy import pc_state as _pc_state                      # E4: battery / full-screen game -> background work waits
from lucy import mcp as _mcp                                # P4: MCP servers (tools found with tool_search, never all in the prompt)
from lucy import desk as _desk                              # P9: projects, edit/branch, @files, plan mode, rewind, citations, research
from lucy.desk import web as _desk_web                      # P9: its HTTP routes
from lucy.server import netguard as _netguard              # key strength, Host/Origin guard, login sessions, PIN
from lucy.server import pages as _pages                    # CSP, security headers, login page
import base64

# Persona is loaded from file
PERSONA_PATH = str(_paths.PERSONA_PATH)

# Startup/shutdown hooks run by one lifespan handler (FastAPI deprecated @app.on_event). Register with @_on_startup /
# @_on_shutdown; they run in registration order, async or not; a failing shutdown hook is logged and the rest still run.
import contextlib as _contextlib
import inspect as _inspect
_startup_hooks: list = []
_shutdown_hooks: list = []


def _on_startup(fn):
    _startup_hooks.append(fn)
    return fn


def _on_shutdown(fn):
    _shutdown_hooks.append(fn)
    return fn


@_contextlib.asynccontextmanager
async def _lifespan(_app):
    for fn in _startup_hooks:
        r = fn()
        if _inspect.isawaitable(r):
            await r
    try:
        yield
    finally:
        for fn in _shutdown_hooks:
            try:
                r = fn()
                if _inspect.isawaitable(r):
                    await r
            except Exception as e:                                   # noqa: BLE001 - keep shutting down
                logging.getLogger("lucy.core.api").warning(f"shutdown hook {fn.__name__} failed: {e}")


# F3: no /docs, /redoc or /openapi.json on the network (app.openapi() still works for tests and tools).
app = FastAPI(title="Lucy Core API", docs_url=None, redoc_url=None, openapi_url=None, lifespan=_lifespan)

logger = logging.getLogger("lucy.core.api")
logging.basicConfig(level=logging.INFO)

# --- Log file (read by GET /api/logs and the LOGS button in the chat UI) ---
# Previously nothing wrote this file, so /api/logs always returned an empty list.
LOG_PATH = str(_paths.RUNTIME / "lucy_core.log")


def _setup_file_logging():
    from logging.handlers import RotatingFileHandler
    root_logger = logging.getLogger()
    # Idempotent: uvicorn --reload re-imports this module on every restart.
    if any(getattr(h, "_lucy_log_file", False) for h in root_logger.handlers):
        return
    try:
        Path(LOG_PATH).parent.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(LOG_PATH, maxBytes=2_000_000, backupCount=3, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        handler._lucy_log_file = True
        root_logger.addHandler(handler)
        # uvicorn's loggers don't propagate to root, so attach there too
        # (request lines, startup/shutdown messages). "uvicorn.error" is
        # deliberately omitted: it propagates into "uvicorn", so adding it
        # as well would write every line twice.
        for name in ("uvicorn", "uvicorn.access"):
            logging.getLogger(name).addHandler(handler)
    except Exception as e:  # never let logging setup stop the server from starting
        logging.getLogger("lucy.core.api").warning(f"File logging disabled: {e}")


_setup_file_logging()


# --- API Key Dependency ---
from fastapi import Depends, Security
from fastapi.security import APIKeyHeader

# Declared as a security scheme so every protected route lists it in app.openapi();
# tests/test_route_auth.py uses that to fail on any route that has no auth (and is not in its PUBLIC list).
_api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)


def _header_key_ok(header_key: str | None) -> bool:
    return bool(header_key) and secrets.compare_digest(header_key.encode(), DEV_API_KEY.encode())


def _browser_session(request: Request) -> str | None:
    """The browser's session id if its lucy_session cookie is valid and not signed out (F4)."""
    sid = _netguard.session_id(DEV_API_KEY, request.cookies.get(_netguard.SESSION_COOKIE))
    if sid and _auth_store.is_active(sid):
        _auth_store.touch(sid, ip=_client_id(request))
        return sid
    return None


async def verify_api_key(request: Request, header_key: str | None = Security(_api_key_header)):
    """Scripts send the X-API-Key header; browsers have the lucy_session cookie. (The old ?api_key= query
    parameter is gone (F6): keys in URLs end up in logs and browser history.)"""
    # Allow /api/health to be public (it has its own handler, but this is a backup)
    if request.url.path == "/api/health":
        return True
    if _header_key_ok(header_key):
        return True
    if _browser_session(request):
        return True
    raise HTTPException(status_code=401, detail="Invalid or missing API key")

# --- Core Configuration ---
# LLM endpoint / model / temperature are live values owned by lucy.server.llm_manager (`llm`):
#   Lucy 12B -> :47821, Lucy 4B -> :47822, chosen in Settings > Model (all ports: lucy/ports.py).
from lucy import ports as _ports                            # noqa: E402
LUCY_AUDIO_TTS_URL = f"http://127.0.0.1:{_ports.AUDIO}/v1/audio/speech"
LUCY_AUDIO_MODEL = "cielvox26"
# Playback of the TTS delta stream:
#   "directsound" - the server plays the PCM itself through ONE persistent Windows DirectSound
#                   stream (jitter buffer + prebuffer, no gaps between sentences). Plays on the
#                   PC running Lucy Core. Falls back to "browser" if sounddevice is missing.
#   "browser"     - old path: PCM chunk files are sent to the web UI and played with Web Audio
#                   (use this when you chat from a phone/another device).
LUCY_AUDIO_PLAYBACK = os.environ.get("LUCY_AUDIO_PLAYBACK", "directsound").lower()
LUCY_AUDIO_PREBUFFER_MS = int(os.environ.get("LUCY_AUDIO_PREBUFFER_MS", "1000"))  # lead before the first sound
# (V6 C3: 1000 like the browser player; the voice bench found 800 one stutter short for a whole reply)
LUCY_AUDIO_RESUME_MS = int(os.environ.get("LUCY_AUDIO_RESUME_MS", "600"))         # lead after a real underrun
# (the player's own default is 200: a 200 ms refill after a dry spell means another dry spell right away)
LUCY_AUDIO_SAMPLE_RATE = 24000
MAX_CONTEXT_MESSAGES = 400     # V7 A: only a safety ceiling now; compaction keeps long chats inside the context
# (V7 G5: MAX_CONTEXT_TOKENS / COMPRESSION_THRESHOLD / SUMMARY_RESERVE_TOKENS were never read and are gone: the real
#  limits are server/compaction.py (TRIGGER / TARGET / SAFETY) and the loop's ctx_safety, from the model's -c.)
DEFAULT_TEMPERATURE = 0.5
MAX_TOOL_ROUNDS = int(os.environ.get("LUCY_MAX_TOOL_ROUNDS", "0"))    # safety ceiling on tool rounds per turn; 0 = none (a task runs until it is done or you stop it)
LUCY_MAX_TOKENS = int(os.environ.get("LUCY_MAX_TOKENS", "4096"))      # per model call (big tool args need room)
LUCY_TOOL_TIMEOUT = float(os.environ.get("LUCY_TOOL_TIMEOUT", "120")) # seconds before a hung tool is abandoned
# Timeout for llama-server streaming requests (seconds)
# Bumps the default 120s to 600s for training/code-generation tasks.
LUCY_TIMEOUT = float(os.environ.get("LUCY_TIMEOUT", "600.0"))

# Sandbox root for file operations
SAFE_ROOT = _paths.SAFE_ROOT
_HOME = SAFE_ROOT.as_posix()              # shown to the model in tool descriptions
_ROOT_POSIX = _paths.ROOT.as_posix()

# --- API Key Auth ---
# DEV_API_KEY defaults to 'dev-harness' if not set. The /api/health endpoint
# is public; all other /api/* routes require X-API-Key header or ?api_key= query param.
import secrets


def _load_token_encoder():
    """gpt2 BPE from tiktoken, or None (R1). tiktoken downloads its vocab on first use and caches it in the temp
    folder; with that cache cleaned and no network, get_encoding() raises - which used to stop the server from
    starting at all. Now the token budget falls back to ~4 characters per token instead."""
    try:
        import tiktoken
        return tiktoken.get_encoding("gpt2")
    except Exception as e:                                      # noqa: BLE001 - offline, not installed, broken cache
        logging.getLogger("lucy.core.api").warning(f"tiktoken unavailable ({e}); token counts are estimated")
        return None


# Use the gpt2 tokenizer as a lightweight, dependency-light BPE approximation.
# The exact token count will differ from the model's native tokenizer, but it's
# accurate enough for budgeting decisions. Calibration constant below is tuned
# for typical English chat text on Qwen/Llama 2-style tokenizers.
_TOKEN_ENCODER = _load_token_encoder()
# Empirical multiplier to adjust gpt2 tokens → model-native tokens for
# Qwen-style tokenizers (roughly 1:1.3). Tweak if budget feels off.
_TOKEN_SCALE = 1.0

def _count_tokens(text: str) -> int:
    """Estimate token count for a string using the gpt2 BPE tokenizer.

    Returns model-native token estimate (not raw BPE count).
    """
    if _TOKEN_ENCODER is None:
        return max(1, len(text) // 4)
    try:
        return max(1, int(len(_TOKEN_ENCODER.encode(text)) * _TOKEN_SCALE))
    except Exception:
        # Fallback: ~4 chars per token (very rough)
        return max(1, len(text) // 4)

def _count_message_tokens(messages: list) -> int:
    """Rough token estimate for a list of OpenAI-format messages."""
    total = 0
    for msg in messages:
        # Every message has role + content
        total += 4  # overhead per message
        role = msg.get("role", "")
        content = msg.get("content", "")
        if isinstance(content, str):
            total += _count_tokens(role) + _count_tokens(content)
        elif isinstance(content, list):
            # Multimodal content — estimate text tokens only
            for part in content:
                if isinstance(part, dict) and part.get("type") == "text":
                    total += _count_tokens(part.get("text", ""))
    return total

DEV_API_KEY = os.environ.get("DEV_API_KEY", "dev-harness")
API_KEY_QUERY_PARAM = "api_key"          # no longer accepted (F6); kept for the log scrubber and old imports
# Signed-in browsers (F4). Not in backups (lucy/backup.py skips it), so a restore cannot bring back a sign-out.
_auth_store = _netguard.SessionStore(_paths.RUNTIME / "auth_sessions.sqlite")
try:
    _auth_store.prune()
except Exception as _e:                                          # noqa: BLE001
    logging.getLogger("lucy.core.api").warning(f"auth session prune failed: {_e}")

# --- Network guard (src/lucy/server/netguard.py, docs/NETWORK_AND_LOGIN.md) ---
# Host allowlist, same-origin check for writes, and "this PC only" while the key is weak. The key is read at
# request time, so tests can change DEV_API_KEY. The log scrubber keeps the key out of log files.
app.add_middleware(_netguard.HostOriginGuard, get_key=lambda: DEV_API_KEY)
_netguard.install_log_scrubber(lambda: DEV_API_KEY,
                               handlers=[h for h in logging.getLogger().handlers if getattr(h, "_lucy_log_file", False)])
if _netguard.key_is_weak(DEV_API_KEY):
    logger.warning("DEV_API_KEY is missing or weak: Lucy Core only answers requests from this PC. "
                   "See docs/NETWORK_AND_LOGIN.md to set a strong key.")
LOCAL_AUTOLOGIN = os.environ.get("LUCY_LOCAL_AUTOLOGIN", "1") != "0"   # browsers on this PC are signed in automatically
_login_limiter = _netguard.FailureLimiter(max_failures=5, window=600)
_pin_limiter = _netguard.FailureLimiter(max_failures=5, window=300)


def _client_id(request: Request) -> str:
    """Address used for rate limits. Behind Tailscale Serve every request comes from 127.0.0.1, so use the
    first X-Forwarded-For address when the direct client is loopback."""
    host = request.client.host if request.client else "?"
    fwd = request.headers.get("x-forwarded-for")
    if fwd and host in ("127.0.0.1", "::1"):
        return fwd.split(",")[0].strip() or host
    return host


async def _require_pin(request: Request) -> None:
    """If an approval PIN is set (python -m lucy.server.netguard set-pin), the request must carry it in the
    X-Approval-Pin header. 403 'pin_required' / 'pin_wrong' tell the UI to ask (fetchWithPin in chat.js)."""
    if not _netguard.pin_is_set():
        return
    who = _client_id(request)
    if _pin_limiter.blocked(who):
        raise HTTPException(status_code=429, detail="Too many wrong PINs. Wait a few minutes.")
    pin = request.headers.get(_netguard.PIN_HEADER)
    if not pin:
        raise HTTPException(status_code=403, detail="pin_required")
    if not await asyncio.to_thread(_netguard.check_pin, pin):
        _pin_limiter.fail(who)
        raise HTTPException(status_code=403, detail="pin_wrong")
    _pin_limiter.reset(who)

# --- CUA Backend (Win32 API) ---
# Import lucy_cua for direct desktop control — real OS cursor/mouse/keyboard
from lucy.cua.lucy_cua import (
    get_cursor_pos,
    set_cursor_pos,
    mouse_click,
    mouse_drag,
    key_combo,
    type_text,
    minimize_all,
)

# Voice control (Lucy Audio Server) — /api/voice/start, /stop, /status.
# Protected the same way as the other /api/* routes.
app.include_router(voice_router, dependencies=[Depends(verify_api_key)])

# Speech-to-text for the chat UI's microphone button: POST /api/stt (see stt.py).
from lucy.server.stt import router as stt_router
app.include_router(stt_router, dependencies=[Depends(verify_api_key)])

# Emoji/sticker picker: lists and serves PNGs from assets/stickers/User (see stickers.py)
try:
    from lucy.server.stickers import router as stickers_router
    app.include_router(stickers_router, dependencies=[Depends(verify_api_key)])
except Exception as _e:  # a missing/broken stickers.py must not stop the whole server
    logger.error(f"Sticker routes not loaded: {_e}")

import sqlite3
import threading

# --- Session Storage (SQLite persisted) ---
_DB_PATH = str(_paths.RUNTIME / "sessions.sqlite")
_PATH = Path(_DB_PATH)
_PATH.parent.mkdir(parents=True, exist_ok=True)

from lucy.server.timed_lock import TimedRLock  # noqa: E402
_db_lock = TimedRLock("db")       # V7 G4: an RLock that reports holds longer than 250 ms (measure first)
_conn = sqlite3.connect(_DB_PATH, check_same_thread=False)
_conn.row_factory = sqlite3.Row


def _get_tz_modifier():
    """SQLite time modifier: stored times are this PC's own local clock (Windows date / time / timezone)."""
    return "localtime"


# Sessions and messages (timestamps default to the PC local clock)
_tz_mod = _get_tz_modifier()
_conn.execute(f"""
    CREATE TABLE IF NOT EXISTS sessions (
        session_id TEXT PRIMARY KEY,
        title      TEXT NOT NULL DEFAULT 'New Session',
        updated_at TEXT DEFAULT (strftime('%Y-%m-%d %H:%M:%S', 'now', '{_tz_mod}'))
    )
""")
_conn.execute(f"""
    CREATE TABLE IF NOT EXISTS messages (
        id          INTEGER PRIMARY KEY,                -- V5 B1: permanent (= rowid, never renumbered by VACUUM)
        session_id  TEXT NOT NULL,
        role        TEXT NOT NULL,
        content     TEXT NOT NULL,
        created_at  TEXT DEFAULT (strftime('%Y-%m-%d %H:%M:%S', 'now', '{_tz_mod}'))
    )
""")
_conn.execute(f"""
    CREATE TABLE IF NOT EXISTS summaries (
        session_id  TEXT NOT NULL,
        summary     TEXT NOT NULL,
        msg_count   INTEGER NOT NULL,
        token_count INTEGER NOT NULL,
        created_at  TEXT DEFAULT (strftime('%Y-%m-%d %H:%M:%S', 'now', '{_tz_mod}'))
    )
""")
_conn.execute("""
    CREATE TABLE IF NOT EXISTS connectors (
        connector_id  INTEGER PRIMARY KEY AUTOINCREMENT,
        name          TEXT NOT NULL UNIQUE,
        token         TEXT,
        created_at    TEXT DEFAULT (strftime('%Y-%m-%d %H:%M:%S', 'now', 'localtime')),
        updated_at    TEXT DEFAULT (strftime('%Y-%m-%d %H:%M:%S', 'now', 'localtime'))
    )
""")
_conn.commit()

# The hub tools (github, git_remote, hf, hub_admin) read their tokens from these two rows on every call
# (lucy/tools/_creds.py), so a token pasted in Settings > Connectors works immediately. Seeded empty so the rows
# are there to Edit; INSERT OR IGNORE never touches a token that is already saved.
for _hub_connector in ("github", "huggingface"):
    _conn.execute("INSERT OR IGNORE INTO connectors (name, token) VALUES (?, '')", (_hub_connector,))
_conn.commit()
# G5: connector tokens live encrypted in lucy.secret_store; the table keeps a reference. Old plain tokens move now.
from lucy import secret_store as _secret_store              # noqa: E402
try:
    _moved = _secret_store.migrate_connectors(_conn)
    if _moved:
        logging.getLogger("lucy.core.api").info(f"moved {_moved} connector token(s) into encrypted storage")
except Exception as _e:                                      # noqa: BLE001 - keep plain tokens working if this fails
    logging.getLogger("lucy.core.api").warning(f"connector tokens not moved to encrypted storage: {_e}")

# --- Attachments + Library (see lucy/server/library.py) ---
try:
    _conn.execute("ALTER TABLE messages ADD COLUMN attachments TEXT")     # JSON list of files/images on a message
except sqlite3.OperationalError:
    pass                                                                  # column already exists
_conn.execute("CREATE INDEX IF NOT EXISTS idx_messages_session ON messages(session_id)")
_conn.execute("CREATE INDEX IF NOT EXISTS idx_sessions_updated ON sessions(updated_at)")      # V5: chat list order
_conn.execute("CREATE INDEX IF NOT EXISTS idx_summaries_session ON summaries(session_id)")   # V5: summary lookup
_conn.commit()
_MIGRATION_REPORT = _db_migrate.run(_conn, _db_lock, _PATH)      # numbered schema upgrades; copies the database first
from lucy.server import compaction as _compaction  # noqa: E402  (V7 A: long chats fold into a running summary)
from lucy import thoughts as _thoughts  # noqa: E402  (V7 D: her private side-thoughts, rules only)
from lucy import friction as _friction  # noqa: E402  (V7 F4: optional work follows the PC's load)
from lucy.server import events as _events  # noqa: E402  (V7 C3: realtime sync between screens)
_compaction.ensure_schema(_conn, _db_lock)        # not a numbered migration: it must work even if an older one failed
_health.install_log_capture()
_STARTED_AT = time.time()


def _now_str() -> str:
    with _db_lock:
        row = _conn.execute("SELECT strftime('%Y-%m-%d %H:%M:%S', 'now', ?) AS now", (_get_tz_modifier(),)).fetchone()
    return row["now"] if row else time.strftime("%Y-%m-%d %H:%M:%S")


_library = _library_mod.Library(_paths.CACHE_DIR, _conn, _db_lock, _paths.ROOT / "assets" / "stickers", _now_str)
try:
    # Sessions that were created but never used (old behaviour created one per click / per refresh)
    with _db_lock:
        _conn.execute(
            "DELETE FROM sessions WHERE session_id NOT IN (SELECT DISTINCT session_id FROM messages) "
            "AND updated_at < strftime('%Y-%m-%d %H:%M:%S', 'now', ?, '-1 hour')", (_get_tz_modifier(),))
        _conn.commit()
    _library.reconcile()
    _library.enforce_cap()                                                # P9: keep the cache under its size cap
except Exception as _e:                                                   # housekeeping must never block startup
    logger.warning(f"Library housekeeping skipped: {_e}")
app.include_router(_library_mod.build_router(lambda: _library), dependencies=[Depends(verify_api_key)])

# P9 desk features: tables + logic live in lucy/desk/ (hooks and routes are wired at the bottom of this file)
_desk_ctx = _desk.init(_conn, _db_lock, _library, backups_fn=lambda: _safety.get().backups,
                       roots_fn=lambda: [SAFE_ROOT], now_fn=_now_str)


def _mask_token(token: str) -> str:
    """Mask a token for display: show last 4 chars, rest as asterisks."""
    if not token or len(token) < 4:
        return "****"
    return "*" * (len(token) - 4) + token[-4:]


# Session DB helpers (create, list, read, append, delete, titles) live in sessions_db.py (A4 slice 1).
from lucy.server import sessions_db as _sessions_db  # noqa: E402  (uses _conn, _db_lock, _library above at call time)
from lucy.server.sessions_db import (_session_exists, _ensure_session, _fallback_session_title,  # noqa: E402,F401
                                     _generate_session_title, _llm_title_from_query, _get_messages,
                                     _get_messages_full, _get_history_after, _append_message, _list_sessions_db, _delete_session_db,
                                     _search_messages, _update_session, _import_session,
                                     _is_temp_session, _purge_temp_sessions, TEMP_PREFIX)

# --- Instantiating Core Systems ---
_memory_manager = MemoryManager()
_semantic = SemanticIndex(_paths.RUNTIME / "data" / "semantic_index.sqlite", _memory_manager.conductor.neural,
                          _conn, _db_lock, library=_library)
_skills_manager = SkillsManager()

# --- Persona (P6): CORE = .core/personas/lucy.md (human-owned, hash-locked) + SELF = lucy_self.md (written by Lucy via
# update_self and the reflection job). Both are re-read when the files change: no restart needed.
_persona = _persona_mod.get_loader()


def _persona_text() -> str:
    return _persona.prompt()

# --- Tool Definitions ---
# These match the function names from agents-harness/tools.py so the model
# can use the same tool vocabulary whether running in the SDK harness or
# via this API server.
TOOLS = [
    # --- Persistent memory (the agent decides what to keep) ---
    {
        "type": "function",
        "function": {
            "name": "remember",
            "description": (
                "Save something to your persistent long-term memory so you still know it in future "
                "conversations. Call this on your own initiative, without being asked, when the user "
                "reveals a lasting preference, a fact about themselves / their setup / projects, a "
                "decision, a correction, or a standing instruction ('from now on', 'always', 'never'). "
                "Write ONE short, self-contained sentence (e.g. 'Benny prefers concise answers'). "
                "Do NOT save one-off requests, small talk, temporary details, or secrets (passwords, "
                "tokens, API keys). If an existing memory is outdated or contradicted, pass its id in "
                "replaces_id instead of adding a second, conflicting one."),
            "parameters": {
                "type": "object",
                "properties": {
                    "content": {"type": "string", "description": "The memory: one short self-contained sentence."},
                    "category": {"type": "string",
                                 "enum": ["preference", "instruction", "fact", "person", "project", "other"],
                                 "description": "preference/instruction are always loaded into every conversation."},
                    "importance": {"type": "integer",
                                   "description": "1-5. 5 = must never forget, 3 = normal, 1 = minor detail."},
                    "replaces_id": {"type": "integer",
                                    "description": "Id of an outdated memory this one replaces (see recall_memory)."}
                },
                "required": ["content"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "recall_memory",
            "description": (
                "Look up your persistent memory. Pass a query to find memories about a topic, or leave "
                "it empty to list everything you remember. Each result has an id (needed by forget / "
                "remember's replaces_id). The most relevant memories are already shown to you at the "
                "start of each conversation; use this to dig deeper."),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "What to look for (empty = list all)."},
                    "limit": {"type": "integer", "description": "Max results (default 8)."}
                },
                "required": []
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "forget",
            "description": ("Delete one memory by id (get ids from recall_memory). Use when the user asks "
                            "you to forget something or a memory is wrong."),
            "parameters": {
                "type": "object",
                "properties": {"memory_id": {"type": "integer", "description": "Id of the memory to delete."}},
                "required": ["memory_id"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "search_conversations",
            "description": (
                "Search the user's PAST conversations (other sessions, not the current one). Use it "
                "whenever the user refers to an earlier chat ('last time', 'we talked about', 'what did I "
                "say about'), or when you need background you don't have, BEFORE answering from guesswork. "
                "Returns matching message snippets with dates and session ids. To read more of one "
                "conversation, call again with that session_id and an empty query."),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Words to look for (empty only with session_id)."},
                    "session_id": {"type": "string", "description": "Limit to / read one session."},
                    "days": {"type": "integer", "description": "Only look at the last N days."},
                    "limit": {"type": "integer", "description": "Max results (default 5, max 15)."}
                },
                "required": []
            }
        }
    }
]

_MEMORY_TOOLS = ("remember", "recall_memory", "forget", "search_conversations")
TOOLS.extend(_proactive.TOOL_DEFS)       # set_reminder, schedule_task, manage_reminders, proactive_control
TOOLS.extend(_autonomy.TOOL_DEFS)        # task (P8)

# Tools living in src/lucy/tools/ (one file per tool, auto-discovered). A registry tool replaces an old inline
# schema of the same name in place; new ones are appended.
from lucy.tools import registry as _tool_registry
from lucy.tools import routing as _routing
from lucy.server import tool_sets as _tool_sets          # V6 B2: one stable tool list per chat
_tool_registry.default.discover()
for _spec in _tool_registry.default.all_specs():
    _idx = next((i for i, t in enumerate(TOOLS) if t["function"]["name"] == _spec.name), None)
    if _idx is None:
        TOOLS.append(_spec.schema)
    else:
        TOOLS[_idx] = _spec.schema

# --- Tool Registry (lookup by name for dynamic skill-tool mapping) ---
TOOL_REGISTRY: Dict[str, dict] = {
    tool_def["function"]["name"]: tool_def for tool_def in TOOLS
}

def _resolve_skills_to_tools(skill_list: list[dict]) -> list[dict]:
    """Aggregate unique tool definitions from a list of skills.
    
    Each skill has a 'tools' field (list of tool name strings).
    Returns the full OpenAI-format tool definitions from TOOL_REGISTRY.
    Falls back to ALL tools if no skills specify tools (backward compat).

    Note: write_local_file and edit_local_file and read_local_file are ALWAYS 
    included (never skill-gated) so the model can reliably edit files without 
    skill-matching confusion.
    """
    tool_names = set()
    for skill in skill_list:
        tools = skill.get("tools", [])
        if isinstance(tools, list):
            for t in tools:
                if isinstance(t, str) and t in TOOL_REGISTRY:
                    tool_names.add(t)
    # Always include file I/O tools (Fix 1: stop file I/O from being skill-gated)
    tool_names.add("write_local_file")
    tool_names.add("edit_local_file")
    tool_names.add("read_local_file")
    tool_names.update(_MEMORY_TOOLS)          # memory + past-chat search are always available
    tool_names.update(_proactive.TOOL_NAMES)  # reminders / follow-ups are always available
    # (send_sticker is no longer added here: stickers are optional, V5 B9; routing / tool_search bring it in)
    if tool_names:
        return [TOOL_REGISTRY[name] for name in sorted(tool_names)]
    return TOOLS  # fallback: all tools available


# --- Tool Execution ---

def _resolve_path(file_path: str) -> Path:
    """Resolve what the model typed to a real path under SAFE_ROOT (None if outside).

    Relative paths resolve from the Lucy Core folder first; "Lucy_Core/src/..." style guesses are understood.
    See lucy.server.file_guard.resolve_path."""
    return file_guard.resolve_path(file_path, SAFE_ROOT, _paths.ROOT)


def _outside_root(file_path: str) -> str:
    return file_guard.outside_root_message(file_path, SAFE_ROOT, _paths.ROOT)


_STICKERS = StickerLibrary(_paths.ROOT, SAFE_ROOT)

# The chat UI sends a sticker as the text "[sticker: 7.png]" plus the PNG itself (so the model can see it).
_STICKER_TEXT_RE = re.compile(r"^\s*\[sticker:\s*[^\]\n]+?\.png\s*\]\s*$", re.IGNORECASE)


def _ingest_generated_media(media_path: str, voice_mode: bool = False) -> dict | None:
    """A file Lucy delivered to the chat (MEDIA: event) -> attachment record for the message history.

    * stickers are NOT cached (they live in assets/stickers): a light path reference is stored instead
    * streaming-TTS chunks (.pcm) and voice-mode speech are not files the user wants in the Library
    * everything else is snapshotted into cache/ as it is right now
    """
    if not media_path or media_path.lower().endswith(".pcm"):
        return None
    target = _resolve_path(media_path)
    if target is None or not target.is_file():
        return None
    if _library.is_sticker_path(target):
        return {"kind": "sticker", "name": target.name, "path": media_path}
    if voice_mode:
        try:
            target.resolve().relative_to((_paths.HERMES_HOME / "cache" / "audio").resolve())
            return None
        except ValueError:
            pass
    return _library.ingest_path(target, "assistant")


def _refresh_sticker_tool() -> None:
    """Re-read assets/stickers so a newly added <Emotion>.png can be used right away (no restart)."""
    try:
        emotions = _STICKERS.all_emotions()
        for t in TOOLS:
            if t["function"]["name"] == "send_sticker":
                t["function"]["parameters"]["properties"]["emotion"]["enum"] = emotions
    except Exception as e:                       # noqa: BLE001 - never break a chat over this
        logger.warning(f"Could not refresh sticker emotions: {e}")


# -- Lucy Audio streaming TTS client (SSE delta stream) --
# This replaces the batch send_tts approach: instead of waiting for the full
# WAV file, we get s16LE PCM chunks as they're generated by the model.
# Each chunk is yielded as a MEDIA: event for immediate playback — true streaming TTS.

_NATIVE_PLAYER = None
_NATIVE_PLAYER_TRIED = False
_CHUNK_LOG_PATH = _paths.RUNTIME / "logs" / "deltastream_chunks.log"


def _get_native_player():
    """Process-wide DirectSound player (created once, kept open across sentences), or None."""
    global _NATIVE_PLAYER, _NATIVE_PLAYER_TRIED
    if LUCY_AUDIO_PLAYBACK != "directsound":
        return None
    if _NATIVE_PLAYER is not None or _NATIVE_PLAYER_TRIED:
        return _NATIVE_PLAYER
    _NATIVE_PLAYER_TRIED = True
    try:
        _audio_dir = str(_paths.ROOT / "lucy_audio")
        if _audio_dir not in sys.path:
            sys.path.insert(0, _audio_dir)
        from lucy_player import DirectSoundPlayer, directsound_available
        if not directsound_available():
            logger.warning("DirectSound playback unavailable (needs Windows + 'pip install sounddevice'); "
                           "falling back to browser playback")
            return None
        _NATIVE_PLAYER = DirectSoundPlayer(LUCY_AUDIO_SAMPLE_RATE, 1, prebuffer_ms=LUCY_AUDIO_PREBUFFER_MS,
                                           resume_ms=LUCY_AUDIO_RESUME_MS)
        _NATIVE_PLAYER.on_event = lambda ev: logger.info(f"DirectSound: {ev}")
    except Exception as e:
        logger.warning(f"DirectSound player init failed ({e}); falling back to browser playback")
    return _NATIVE_PLAYER


# E1 barge-in: POST /api/tts/hush bumps this; speech that started before the bump stops (the rest of that reply is
# silent, its text still arrives). The browser calls it when you press the mic while Lucy talks.
_TTS_HUSH = {"seq": 0}


def _hush_player(player) -> None:
    """Drop what the DirectSound player still has queued, if it can (lucy_player API: first method that exists)."""
    for name in ("stop", "flush", "clear", "abort", "reset"):
        fn = getattr(player, name, None)
        if callable(fn):
            try:
                fn()
                return
            except Exception as e:                                       # noqa: BLE001
                logger.debug(f"player.{name}() failed: {e}")


def _end_speech() -> None:
    """The reply has nothing more to say: the DirectSound player plays out its queue and goes idle (voice pipeline)."""
    player = _NATIVE_PLAYER if "_NATIVE_PLAYER" in globals() else None
    if player is not None:
        player.end_of_stream()


# Streaming knobs for Lucy Audio, always sent (V5 A2). The engine's own default was 16 / 12, not the 8 / 8 its spec
# file advertised: a 0.32 s first chunk, then ~1.3 s of nothing = a stutter after the first words. The voice bench
# (.\lucy.ps1 voice-bench, 2026-12-05) measured 16 / 4 best on the RX 9060 XT: 0 stutters with 0.5 s of lead on a 50 s
# story; 8 / x runs at 1.6x real time (too slow). Override with LUCY_TTS_FRAMES_PER_EVENT / LUCY_TTS_LOOKAHEAD.
from lucy.server.speech_pipeline import tts_stream_options as _tts_stream_options  # noqa: E402
_TTS_STREAM_OPTIONS = _tts_stream_options()

# V6 C2: short phrases play from a disk cache (server/phrase_cache.py); the key changes with the voice build/config.
from lucy.server import phrase_cache as _phrase_cache   # noqa: E402
_PHRASES = _phrase_cache.PhraseCache(_paths.RUNTIME / "cache" / "tts")


def _voice_signature() -> str:
    """The voice server's identity for the phrase cache: model, exe build, server.json (holds the voice), options."""
    from lucy.server import voice_control as _vc
    return _phrase_cache.signature("", LUCY_AUDIO_MODEL, _vc.LUCY_AUDIO_EXE, _vc.LUCY_AUDIO_CONFIG, _TTS_STREAM_OPTIONS)
_TTS_FIRST_REFUSED = {"refused": False}   # set once if the running lucy_audio rejects the first-event option


async def _stream_tts_to_sse(text: str, voice: str = "frieren", end: bool = True,
                             browser: bool = False) -> Iterator[str]:
    """Connect to Lucy Audio's SSE streaming endpoint and play / yield the PCM deltas.

    DirectSound mode: every delta goes straight into the persistent DirectSound player and this
    generator yields nothing. Browser mode: each delta is yielded as "PCM:<base64 s16LE>" and goes to the page inside
    the chat's own event stream (V5 A2: no file per chunk, no extra request per chunk). Both modes log every delta to
    runtime/logs/deltastream_chunks.log (arrival gap, lead over real time, starvation, TTFB, RTF).
    """
    import httpx

    # browser=True (chat replies, V5 A2: always): the PAGE plays the voice, on the device you chat on, and the avatar's
    # mouth follows exactly what is heard. browser=False: the PC-speaker player (proactive reminders).
    player = None if browser else _get_native_player()
    hush0, hushed = _TTS_HUSH["seq"], False
    try:
        from lucy_player import ChunkLog
    except ImportError:
        _audio_dir = str(_paths.ROOT / "lucy_audio")
        if _audio_dir not in sys.path:
            sys.path.insert(0, _audio_dir)
        from lucy_player import ChunkLog
    clog = ChunkLog(text, LUCY_AUDIO_SAMPLE_RATE, source="server", path=_CHUNK_LOG_PATH, player=player,
                    playback="directsound" if player else "browser", voice=voice)
    if player is not None:
        player.on_event = clog.player_event      # underruns etc. land in the same log
        # Opening the device takes tens of ms: do it off the event loop.
        await asyncio.get_running_loop().run_in_executor(None, player.open)

    request_body = {
        "model": LUCY_AUDIO_MODEL,
        "input": text,
        "response_format": "pcm",
        "stream_format": "sse",
        "sample_rate": LUCY_AUDIO_SAMPLE_RATE,
    }
    if _TTS_STREAM_OPTIONS:
        request_body["options"] = dict(_TTS_STREAM_OPTIONS)
        if _TTS_FIRST_REFUSED["refused"]:
            request_body["options"].pop("stream_first_frames_per_event", None)

    try:
        async with httpx.AsyncClient(timeout=120.0) as client:
            async with client.stream(
                "POST", LUCY_AUDIO_TTS_URL,
                json=request_body,
                headers={"Accept": "text/event-stream"},
            ) as resp:
                if resp.status_code != 200:
                    err = await resp.aread()
                    if (resp.status_code < 500 or b"stream_first_frames_per_event" in err) and \
                            "stream_first_frames_per_event" in request_body.get("options", {}) and \
                            not _TTS_FIRST_REFUSED["refused"]:
                        # an older lucy_audio build does not know the first-event option: stop sending it and retry
                        _TTS_FIRST_REFUSED["refused"] = True
                        logger.warning("Lucy Audio refused stream_first_frames_per_event (old build?); retrying without it")
                        async for media in _stream_tts_to_sse(text, voice, end=end, browser=browser):
                            yield media
                        return
                    logger.error(f"Lucy Audio stream error: HTTP {resp.status_code}")
                    clog.error(f"HTTP {resp.status_code}: {err[:200]!r}")
                    return

                buffer = ""
                async for chunk in resp.aiter_text():
                    buffer += chunk.replace("\r\n", "\n")
                    # SSE: split on blank lines (event boundaries)
                    while "\n\n" in buffer:
                        event_data, buffer = buffer.split("\n\n", 1)
                        for line in event_data.split("\n"):
                            if line.startswith("data: "):
                                payload = line[6:]
                                if payload == "[DONE]":
                                    clog.done()
                                    return
                                try:
                                    ev = json.loads(payload)
                                except json.JSONDecodeError:
                                    continue
                                if _TTS_HUSH["seq"] != hush0:          # E1: you started talking
                                    hushed = True
                                    clog.error("hushed (barge-in)")
                                    return
                                if ev.get("type") == "speech.audio.delta":
                                    audio_b64 = ev.get("audio", "")
                                    if audio_b64:
                                        pcm_data = base64.b64decode(audio_b64)
                                        clog.chunk(len(pcm_data))
                                        if player is not None:
                                            player.feed(pcm_data)      # non-blocking
                                        else:
                                            yield f"PCM:{audio_b64}"   # straight to the page, as it came
                                elif ev.get("type") == "speech.audio.done":
                                    logger.debug("Lucy Audio stream done")
                                    clog.done(ev.get("timing"))
                                    return
                                elif ev.get("type") == "error":
                                    err_msg = ev.get("error", {})
                                    logger.error(f"Lucy Audio stream error: {err_msg}")
                                    clog.error(str(err_msg))
                                    return
    except httpx.ConnectError:
        logger.warning(f"Lucy Audio server not reachable on {_ports.AUDIO} — is voice mode on?")
        clog.error(f"connect error: Lucy Audio server not reachable on {_ports.AUDIO}")
    except Exception as e:
        logger.error(f"Lucy Audio stream exception: {e}")
        clog.error(repr(e))
    finally:
        clog.done()                    # no-op if a summary/error was already written
        if player is not None:
            if hushed or _TTS_HUSH["seq"] != hush0:
                _hush_player(player)   # barge-in: drop the queue instead of playing it out
                player.end_of_stream()
            elif end:
                player.end_of_stream() # play out whatever is queued, even if short or truncated
            # end=False (voice pipeline): more pieces follow; _end_speech() ends it once, so no re-buffering


# Which chat session the running reply belongs to (so search_conversations can skip it).
_current_session: ContextVar[str | None] = ContextVar("lucy_current_session", default=None)
# Sessions where the agent saved a memory during the current turn (suppresses the click-to-save prompt).
_agent_saved_turn: set = set()

_SECRET_RE = re.compile(
    r"(sk-[A-Za-z0-9_\-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}|xox[baprs]-[A-Za-z0-9\-]{10,}"
    r"|AIza[0-9A-Za-z_\-]{30,}|(?:password|passwd|pwd|secret|api[_ -]?key|token)\s*(?:is|=|:)\s*\S{4,})",
    re.IGNORECASE)


def _run_memory_tool(tool_name: str, args: dict) -> str:
    """remember / recall_memory / forget / search_conversations (blocking; run in a worker thread)."""
    from lucy.memory import history as _history
    from lucy import eval_memory as _eval_mem
    _sid0 = _current_session.get()
    if _eval_mem.is_eval_session(_sid0) and tool_name in ("remember", "recall_memory", "forget"):
        # V5 B10: an eval chat ("eval-...") never touches Lucy's real long-term memory
        if tool_name == "remember":
            content = str(args.get("content", "")).strip()
            if not content:
                return json.dumps({"status": "error", "error": "content is required"})
            _agent_saved_turn.add(_sid0)
            return json.dumps(_eval_mem.remember(_sid0, content, str(args.get("category") or "fact")), ensure_ascii=False)
        if tool_name == "forget":
            ok = _eval_mem.forget(_sid0, args.get("memory_id"))
            return json.dumps({"status": "forgotten" if ok else "not_found", "id": args.get("memory_id")})
        query = str(args.get("query", "")).strip()
        notes = _eval_mem.recall(_sid0, query)
        real = _memory_manager.recall(query, 8) if query else []
        docs = notes + [d for d in real if d not in notes]
        if not docs:
            return "No matching memories."
        return "\n".join(f"#{d['id']} [{d['category']}, importance {d['importance']}] {d['text']}" for d in docs)
    if tool_name == "remember":
        content = str(args.get("content", "")).strip()
        if not content:
            return json.dumps({"status": "error", "error": "content is required"})
        if _SECRET_RE.search(content):
            return json.dumps({"status": "refused",
                               "error": "That looks like a password/token/API key. Secrets are never stored in memory."})
        _sid = _current_session.get()
        _proj = _desk_ctx.projects.project_of(_sid) if _sid else None
        if _proj:                           # P9: inside a project, memories belong to the project (its own memory scope)
            try:
                note = _desk_ctx.projects.add_note(_proj["id"], content)
            except Exception as e:           # noqa: BLE001
                return json.dumps({"status": "error", "error": str(e)})
            _agent_saved_turn.add(_sid)
            return json.dumps({"status": "saved", "id": note["id"], "text": note["text"], "scope": f"project {_proj['name']}"})
        rid = args.get("replaces_id")
        result = _memory_manager.save_memory(
            content, category=str(args.get("category") or "fact"), importance=args.get("importance", 3),
            source="agent", replaces_id=rid if rid not in ("", None, 0) else None,
            session_id=_current_session.get())                     # C1: the review queue links back to this chat
        if result.get("status") in ("saved", "updated"):
            sid = _current_session.get()
            if sid:
                _agent_saved_turn.add(sid)
            logger.info(f"Memory {result['status']} (#{result['id']}): {result['text']}")
        return json.dumps(result, ensure_ascii=False)

    if tool_name == "recall_memory":
        query = str(args.get("query", "")).strip()
        try:
            limit = max(1, min(int(args.get("limit", 8)), 30))
        except (TypeError, ValueError):
            limit = 8
        docs = _memory_manager.recall(query, limit) if query else _memory_manager.list_all()[-limit:]
        if not docs:
            return "No matching memories." if query else "Your memory is empty."
        return "\n".join(f"#{d['id']} [{d['category']}, importance {d['importance']}] {d['text']}"
                         + (f" [{d['flag']}: check it, then fix it with replaces_id]" if d.get("flag") else "") for d in docs)

    if tool_name == "forget":
        ok = _memory_manager.forget(args.get("memory_id"))
        return json.dumps({"status": "forgotten" if ok else "not_found", "id": args.get("memory_id")})

    if tool_name == "search_conversations":
        query = str(args.get("query", "")).strip()
        sid = str(args.get("session_id") or "").strip() or None
        if not query and not sid:
            return "Give a query, or a session_id to read that conversation."
        current = _current_session.get()
        own = current if _is_temp_session(current) else None     # the avatar chat may look up its own old messages
        if _is_temp_session(sid) and sid != current:
            return "No messages found for that session."
        if not query:
            msgs = _history.read_session(_conn, _db_lock, sid)
            return _history.format_results(msgs, f"Latest messages of session {sid}:") or "No messages found for that session."
        res = _history.search_history(
            _conn, _db_lock, query, session_id=sid,
            exclude_session=None if sid or own else current,
            days=args.get("days"), limit=args.get("limit", 5), own_hidden=own)
        try:                                    # + matches by MEANING (chats, shared files) when Stella is available
            lim = max(1, min(int(args.get("limit", 5) or 5), 15))
            sem = _semantic.search(query, kinds=("msg", "file", "image"), limit=lim, session_id=sid,
                                   exclude_session=None if sid else _current_session.get(), days=args.get("days"))
            seen = {r["id"] for r in res if r.get("id") is not None}
            res = (res + [r for r in sem if r["id"] is None or r["id"] not in seen])[:lim]
        except Exception as e:                  # noqa: BLE001  (the keyword results above are still good)
            logger.warning(f"semantic history search skipped: {e}")
        return (_history.format_results(res, f"Found {len(res)} match(es) in past conversations:")
                or "Nothing found in past conversations for that query.")
    return f"Unknown memory tool: {tool_name}"


# Memory + reminder tools keep their state in this module (memory manager, sessions DB, current session) or in the
# proactive package, so they are registered as thin adapters instead of moving the code. They still get a tier and a
# label like every other tool, and go through the same registry dispatch (one place for permissions later).
def _register_adapter_tools() -> None:
    def memory_handler(name):
        return lambda args, ctx: _run_memory_tool(name, args)          # sync -> registry runs it in a worker thread

    def proactive_handler(name):
        async def handler(args, ctx):
            return await _proactive.run_tool(name, args, ctx.session_id)
        return handler

    memory = (("remember", "write", "remember"), ("recall_memory", "read", "recall"),
              ("forget", "write", "forget"), ("search_conversations", "read", "history"))
    proactive = {"set_reminder": ("write", "remember"), "schedule_task": ("write", "remember"),
                 "manage_reminders": ("write", "recall"), "proactive_control": ("write", "remember")}   # UI labels that already exist
    items = [(n, memory_handler(n), t, l) for n, t, l in memory]

    async def task_handler(args, ctx):
        return await _autonomy.run_tool("task", args, ctx.session_id)
    items.append(("task", task_handler, "write", "remember"))
    for n in _proactive.TOOL_NAMES:
        t, l = proactive.get(n, ("write", "remember"))
        items.append((n, proactive_handler(n), t, l))
    for name, handler, tier, label in items:
        _tool_registry.default.unregister(name)
        _tool_registry.default.register(_tool_registry.ToolSpec(name, TOOL_REGISTRY[name], handler, tier, label, "lucy.server.api"))


_register_adapter_tools()


async def execute_tool_call(tool_name: str, args: dict) -> str:
    """Execute a single tool call and return its string result."""
    logger.info(f"Executing tool: {tool_name} with args: {args}")

    _reg_spec = _tool_registry.default.get(tool_name)
    if _reg_spec is not None:
        return await _reg_spec.run(args, _tool_registry.ToolContext(session_id=_current_session.get(), tool_names=_tool_names()))

    return f"Unknown tool: {tool_name}"


# --- Request Models ---
class ChatRequest(BaseModel):
    message: str
    session_id: str = "default"
    stream: bool = True


class ChatResponse(BaseModel):
    message: str
    session_id: str
    metrics: Optional[Dict] = None


@app.get("/api/health")
async def health_check():
    """Health check endpoint for both the API and the llama-server."""
    llama_online = False
    try:
        async with httpx.AsyncClient(timeout=2.0) as client:
            resp = await client.get(f"{llm.api_url}/models")
            if resp.status_code == 200:
                llama_online = True
    except Exception:
        llama_online = False

    api_status = "online" if llama_online else "degraded"
    return {"status": api_status, "llama_server": "online" if llama_online else "offline"}


# Chat engine (prompt building, model calls, tools per turn, streaming, research) lives in chat_engine.py (A4 slice 2).
from lucy.server import chat_engine as _chat_engine  # noqa: E402  (reads api names at call time)
from lucy.server.chat_engine import (  # noqa: E402,F401
    _prompt_order, _build_messages, _generate_once, _collect_full_response, _tool_to_activity, _tool_names,
    _clean_text_for_tts, _wait_for_previous_reply, _agent_trace, _sticky_tool_names, _note_added_tools,
    _mcp_for_turn, _user_tools_for_turn, _tools_for_turn, _stream_response, _stream_research)


# --- Activity Indicator Helpers ---
# The plain fallback label for a tool (when its args give no detail) is the LABEL its registry entry declares.

_ACTIVITY_DETAIL_MAX = 60  # truncate long detail (queries/commands) so the UI stays one line


def _truncate(s: str, limit: int = _ACTIVITY_DETAIL_MAX) -> str:
    s = s.strip()
    return s if len(s) <= limit else s[:limit - 1] + "\u2026"


_OFFICE_ACTIVITY = {"docx_create": "write", "xlsx_create": "write", "pptx_create": "write", "pdf_create": "write",
                    "docx_edit": "edit", "xlsx_edit": "edit", "pptx_edit": "edit", "office_read": "read", "office_render": "analyze"}


# --- Stop / queued-message support ---
# The UI can abort a reply mid-stream and immediately send the next message.
# This marks "the previous reply for this session is still running / cleaning
# up" so the next request doesn't build its history before the interrupted
# reply has been saved.
_session_inflight: Dict[str, asyncio.Event] = {}

import re


class _Brain:
    """Adapter that lets the agent loop see the live llama-server (llm_manager)."""
    @property
    def base_url(self) -> str:
        llm.touch()                                   # a chat round is about to use the model: restart the idle clock
        return llm.api_url

    @property
    def model(self) -> str:
        return llm.model_name

    @property
    def label(self) -> str:
        return llm.active["label"]

    def extras(self) -> dict:
        return llm.request_extras()

    def loading(self) -> bool:
        return llm.phase in ("loading", "stopping")

    def error(self):
        return llm.message if llm.phase == "error" else None

    async def ready(self) -> bool:
        return await llm._healthy(llm.active["port"])

    async def ensure(self) -> None:
        """The model isn't running (crashed / never started): start it again."""
        if not self.loading():
            llm.phase, llm.message = "loading", f"Loading {llm.active['label']}..."
            asyncio.get_running_loop().create_task(llm.ensure_active())


_BRAIN = _Brain()
_AGENT_TRACE_PATH = _paths.RUNTIME / "logs" / "agent_trace.jsonl"
_trace_lock = threading.Lock()


# The tool list is part of the prompt (the chat template puts it at the very start), so a list that flips every turn throws
# the whole KV cache away. Keep it stable: fixed order, and tools picked in the last 3 turns of a chat stay in the list.
_RECENT_TOOLS: Dict[str, list] = {}
_STICKY_TURNS = 3


_RESEARCH_PREFIX = re.compile(r"^\s*(?:/research|research)\s*:?\s*", re.IGNORECASE)


# --- Desktop app supervision -------------------------------------------------------------------------------
# desktop_tauri (and tools/waker.py) start this server with LUCY_SUPERVISED=1. In that mode a restart is "exit with code 75":
# the desktop app sees the exit, starts the server again and reopens its window. Exit code 0 = a real stop,
# so the desktop app closes too. Without LUCY_SUPERVISED (bat files, --reload) nothing changes.
SUPERVISED = os.environ.get("LUCY_SUPERVISED") == "1"
RESTART_EXIT_CODE = 75


def _shutdown_lucy_core_sequence(exit_code: int = 0):
    """Runs in a background thread after /api/server/stop (exit_code 0) or a supervised restart (75) has responded.

    Stops, in order:
      1. The Lucy Audio Server, only if it is running.
      2. Lucy Core itself — this process, plus the uvicorn --reload supervisor
         that spawned it, if there is one.

    It never touches other Python processes, llama-server (47821/47822), or the
    batch file / terminal that launched Lucy Core.
    """
    import multiprocessing
    import threading

    time.sleep(0.75)  # let the HTTP response flush to the browser first

    try:                                   # V9 N: running replies save what they have
        from lucy.server import live_turns
        if live_turns.stop_all():
            time.sleep(0.5)
    except Exception as e:                 # noqa: BLE001
        logger.error(f"Failed to stop running replies during shutdown: {e}")

    try:
        from lucy.server import voice_control
        if voice_control.stop_all():
            logger.info("Lucy Audio Server stopped.")
    except Exception as e:
        logger.error(f"Failed to stop Lucy Audio during shutdown: {e}")

    try:                                   # V5 A6: the optional speech-to-text llama-server (LUCY_STT_ENGINE=asr)
        from lucy import asr_server
        if asr_server.stop():
            logger.info("ASR llama-server stopped.")
    except Exception as e:                 # noqa: BLE001
        logger.error(f"Failed to stop the ASR server during shutdown: {e}")

    try:
        _conn.commit()
    except Exception:
        pass

    logger.info("Lucy Core shutting down." if exit_code == 0 else "Lucy Core restarting (supervised).")

    # Under `uvicorn --reload`, this process is a worker spawned by a reloader
    # supervisor; if we only exit ourselves, the supervisor would just spawn a
    # replacement. multiprocessing.parent_process() is set only in that case
    # (a plain `uvicorn.run(...)` server has no multiprocessing parent), so it
    # identifies exactly the supervisor and nothing else.
    parent = multiprocessing.parent_process()
    if parent is not None and parent.pid:
        # /T also takes down its child tree (this worker). Only that tree.
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(parent.pid)],
            capture_output=True,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    os._exit(exit_code)


# === Pages and sign-in (docs/NETWORK_AND_LOGIN.md) ==================================================
# The API key is never written into a page. A browser gets the lucy_session cookie instead:
#   - on this PC (loopback address and Host, no proxy headers) automatically, unless LUCY_LOCAL_AUTOLOGIN=0;
#   - elsewhere through /login (or once through ?api_key=..., which is then removed from the address bar).
def _is_https(request: Request) -> bool:
    return request.url.scheme == "https" or request.headers.get("x-forwarded-proto", "").lower() == "https"


def _set_session_cookie(response: Response, request: Request) -> None:
    days = _netguard.session_days()
    sid = _auth_store.create(days, ip=_client_id(request), user_agent=request.headers.get("user-agent", ""))
    response.set_cookie(_netguard.SESSION_COOKIE, _netguard.make_session_token(DEV_API_KEY, days, sid=sid),
                        max_age=days * 86400, path="/", httponly=True, samesite="lax", secure=_is_https(request))


def _page_gate(request: Request):
    """(redirect, new_cookie): redirect is None when the page may be shown; new_cookie asks to sign this
    browser in on the way (local auto sign-in)."""
    if _browser_session(request):
        return None, False
    if LOCAL_AUTOLOGIN and _netguard.scope_is_local(request.scope):
        return None, True
    target = _pages.safe_next(request.url.path + (f"?{request.url.query}" if request.url.query else ""))
    return RedirectResponse("/login?next=" + quote(target, safe=""), status_code=303,
                            headers=_pages.security_headers()), False


def _page_response(request: Request, html: str, new_cookie: bool) -> HTMLResponse:
    nonce = _pages.new_nonce()
    resp = HTMLResponse(content=_pages.fill_nonce(html, nonce), headers=_pages.security_headers(nonce))
    if new_cookie:
        _set_session_cookie(resp, request)
    return resp


# --- Signed-in browsers (F4): Settings > General lists them; sign out one or all others ---
def _asset_version(filename: str) -> str:
    try:
        return str(int((_paths.UI_DIR / filename).stat().st_mtime))
    except OSError:
        return "0"


# Browser libraries vendored in ui/vendor/ (see ui/vendor/README.md). Public like chat.js; allowlist only.
_VENDOR_FILES = {
    "marked.umd.js": "application/javascript",
    "purify.min.js": "application/javascript",
    "highlight.js": "application/javascript",
    "lucy-pcm-tap.js": "application/javascript",      # mic AudioWorklet (was a blob: URL; the CSP allows files only)
    "qrcode.js": "application/javascript",            # V8 B: QR code for the phone address (qrcode-generator, MIT)
}


_FONT_NAME_RE = re.compile(r"^[a-z0-9-]+\.woff2$")


@_on_startup
async def _llm_autostart():
    """Load the model chosen in Settings > Model as soon as Lucy Core starts.

    Already running (e.g. after a code reload): left alone. Any other model is unloaded.
    Disable with "autostart": False in llm_manager.DEFAULT_MODELS_CFG.
    """
    if llm.cfg.get("autostart", True):
        logger.info(f"Autostart: loading {llm.active['label']} on port {llm.active['port']} "
                    f"(kv={llm.state['kv_cache']}, reasoning={'on' if llm.reasoning else 'off'})")
        asyncio.get_running_loop().create_task(llm.ensure_active())


# === P-H1/H5/H4: self-check, supervisor (idle unload + crash restart), warm start, semantic indexing ===
_supervisor: Supervisor | None = None


def _daily_backups() -> None:
    _db_migrate.daily_backup(_PATH)
    _db_migrate.daily_backup(_paths.RUNTIME / "data" / "knowledge.sqlite")


async def _warm_and_index() -> None:
    """After the chat model is up: warm the embed server (optional), then keep the semantic index and the memory
    vectors filled while it is up. Never starts the embed server just for indexing (so games stay undisturbed)."""
    await asyncio.sleep(6)
    for _ in range(240):
        if llm.phase in ("idle", "error", "sleeping"):
            break
        await asyncio.sleep(1.5)
    conductor = _memory_manager.conductor
    if conductor.neural is not None and embed_server.cfg.get("enabled", True) and embed_server.cfg.get("warm_start", True) \
            and not llm.sleeping:
        await asyncio.to_thread(embed_server.ensure_up)
    while True:
        await asyncio.sleep(45)
        try:
            if conductor.neural is None or not await asyncio.to_thread(embed_server.is_ready):
                continue
            if conductor.vector_status()["mode"] != "neural":
                await asyncio.to_thread(conductor.backfill_vectors, True)
            await asyncio.to_thread(_semantic.index_pending)
        except asyncio.CancelledError:
            raise
        except Exception as e:                              # noqa: BLE001
            logger.warning(f"background indexing failed: {e}")


@_on_startup
async def _health_supervisor_startup():
    global _supervisor
    _supervisor = Supervisor(llm, embed_server, busy=_proactive_is_busy)
    _supervisor.start()
    loop = asyncio.get_running_loop()
    loop.create_task(asyncio.to_thread(_health.run_startup_check, llm, embed_server))
    loop.create_task(asyncio.to_thread(_daily_backups))
    loop.create_task(_warm_and_index())
    if _MIGRATION_REPORT.get("applied"):
        logger.info(f"Database upgraded to v{_MIGRATION_REPORT['to']}: {', '.join(_MIGRATION_REPORT['applied'])}"
                    + (f" (backup: {_MIGRATION_REPORT['backup']})" if _MIGRATION_REPORT.get("backup") else ""))


@_on_shutdown
async def _health_supervisor_shutdown():
    if _supervisor:
        _supervisor.stop()


def _backup_list(n: int = 8) -> list[dict]:
    try:
        files = sorted(_db_migrate.BACKUP_DIR.glob("*.sqlite"), key=lambda p: p.stat().st_mtime, reverse=True)[:n]
        return [{"name": f.name, "mb": round(f.stat().st_size / 1048576, 1)} for f in files]
    except OSError:
        return []


def _panel(request: Request, filename: str):
    redirect, new_cookie = _page_gate(request)
    if redirect is not None:
        return redirect
    return _page_response(request, (_paths.UI_DIR / filename).read_text(encoding="utf-8"), new_cookie)


# === Memory screen + semantic search endpoints ===
# Memory routes (list, all, edit, archive, explain, delete, save) and semantic search live in routes_memory.py (C1).
from lucy.server import routes_memory as _routes_memory     # noqa: E402  (needs verify_api_key above)
app.include_router(_routes_memory.router)
MEMORY_SAVE_MAX_CHARS = _routes_memory.MEMORY_SAVE_MAX_CHARS   # still readable as api.MEMORY_SAVE_MAX_CHARS

# === LLM settings (Settings > Model) ===
# =====================================================================================================
# === Proactive system: reminders, follow-up tasks, greetings, check-ins, alerts (lucy/proactive/) ===
# Lucy can message FIRST. Everything it needs from this file is handed over in one ProactiveHost below.
# =====================================================================================================
def _proactive_pick_session() -> str:
    """Where unprompted messages go: the most recently used chat (never the CLI sessions, never the avatar's temporary
    mini chat, which is deleted when its window closes: V5 B3)."""
    with _db_lock:
        row = _conn.execute("SELECT session_id FROM sessions WHERE session_id NOT LIKE 'cli-%' AND session_id NOT LIKE ? "
                            "AND session_id NOT LIKE 'eval-%' ORDER BY updated_at DESC LIMIT 1", ("avatar-%",)).fetchone()
    sid = row["session_id"] if row else "default"
    _ensure_session(sid)
    return sid


def _proactive_is_busy() -> bool:
    return any(not ev.is_set() for ev in list(_session_inflight.values()))


async def _proactive_llm_ready() -> bool:
    """The model is already up (we never start or wait for it just to say hello)."""
    return llm.phase not in ("loading", "stopping") and await llm._healthy(llm.active["port"])


async def _proactive_llm_complete(messages: list, opts: dict) -> str:
    """One plain completion. opts: temperature, max_tokens, timeout, and json_schema (B3): a JSON schema the reply
    must follow - llama.cpp turns it into a grammar, so a small model cannot return broken JSON. A server that refuses
    response_format (HTTP 400/422) gets the same request without it (callers still parse defensively)."""
    payload = {"model": llm.model_name, "messages": messages, "temperature": opts.get("temperature", 0.7),
               "max_tokens": opts.get("max_tokens", 200), "stream": False, **llm.request_extras()}
    if opts.get("json_schema"):
        payload["response_format"] = {"type": "json_schema",
                                      "json_schema": {"name": "reply", "schema": opts["json_schema"]}}
    async with httpx.AsyncClient(timeout=opts.get("timeout", 45.0)) as client:
        from lucy.server import speed_probe as _speed
        _speed.side_call("proactive")                      # V6 B0: may push the chat out of llama's cache
        resp = await client.post(f"{llm.api_url}/chat/completions", json=payload)
        if resp.status_code in (400, 422) and "response_format" in payload:
            logger.info(f"model refused response_format (HTTP {resp.status_code}); retrying without it")
            payload.pop("response_format")
            resp = await client.post(f"{llm.api_url}/chat/completions", json=payload)
    if resp.status_code != 200:
        raise RuntimeError(f"model returned HTTP {resp.status_code}")
    return resp.json()["choices"][0]["message"].get("content") or ""


async def _proactive_run_agent(messages: list, allowed: list, timeout: float, max_rounds: int) -> str:
    """A scheduled follow-up task: the normal agent loop, but with ONLY the allowed (read-only) tools."""
    allowed_set = set(allowed)
    tools = [TOOL_REGISTRY[n] for n in allowed if n in TOOL_REGISTRY]
    if not tools:
        raise RuntimeError("none of the allowed task tools exist")

    async def guarded(name: str, args: dict) -> str:
        if name not in allowed_set:
            return f"Error: {name} is not available in a background task."
        return await execute_tool_call(name, args)

    agent = AgentLoop(
        brain=_BRAIN, tools=tools, execute=guarded, activity_for=_tool_to_activity, count_tokens=_count_tokens,
        temperature=min(llm.temperature, 0.5),
        cfg=LoopConfig(max_rounds=max_rounds, max_tokens=LUCY_MAX_TOKENS, tool_timeout=LUCY_TOOL_TIMEOUT,
                       ctx_tokens=int(llm.cfg.get("context_length", 100000)), http_timeout=LUCY_TIMEOUT,
                       plan_tool=False),
        trace=_agent_trace, session_id="proactive-task",
        gate=lambda name, args, _emit: _safety.get().gate(name, args, None, None))   # no approver in the background
    text = ""

    async def consume():
        nonlocal text
        async for ev in agent.run(messages):
            if ev.kind == "content":
                text += ev.data
            elif ev.kind == "error":
                raise RuntimeError(str((ev.data or {}).get("detail") or (ev.data or {}).get("error")))

    _current_session.set(None)
    await asyncio.wait_for(consume(), timeout=timeout)
    return text


def _proactive_sticker(emotion: str):
    try:
        res = _send_sticker({"emotion": emotion, "theme": "Dark"}, _STICKERS)
    except Exception:                                     # noqa: BLE001
        return None
    return res.split(" ", 1)[0].replace("MEDIA:", "") if isinstance(res, str) and res.startswith("MEDIA:") else None


async def _proactive_speak(text: str) -> None:
    """Speak through Lucy Audio on this PC - only when the DirectSound player is available."""
    if _get_native_player() is None:
        return
    clean = _clean_text_for_tts(text)
    if clean:
        async for _ in _stream_tts_to_sse(clean, "frieren"):
            pass


async def _proactive_greet(kind: str) -> None:
    """V5 C: Lucy speaks first (a reminder, a check-in): if her avatar is open, she reacts so you notice."""
    from lucy.server import avatar_control as _ac
    if not _ac.avatar.running():
        return
    if kind in ("reminder", "task"):
        await _ac.act({"gesture": "bounce", "emotion": "surprised", "intensity": 0.6, "seconds": 3})
    else:
        await _ac.act({"gesture": "wave", "emotion": "happy", "intensity": 0.8, "seconds": 4})


def _proactive_health() -> dict:
    return {"llm_phase": llm.phase, "llm_error": llm.message if llm.phase == "error" else None,
            "llm_label": llm.active["label"]}


def _jobs_make_agent(job, execute, gate, session_id, access, read_tools):
    """P8: the normal AgentLoop for a background job (same retries / no-give-up behaviour as chat). `gate` parks approvals;
    the job's budget (not a round cap) bounds it."""
    eng = _proactive.get_engine()
    blocked = set(((eng.cfg.get("jobs") or {}).get("blocked_tools")) or []) if eng else set()
    catalog = None
    if access == "read":
        tools = [TOOL_REGISTRY[n] for n in read_tools if n in TOOL_REGISTRY and n not in blocked]
    else:
        tools, catalog = _tools_for_turn([{"role": "user", "content": job["goal"]}], None, session_id)
        tools = [t for t in tools if t["function"]["name"] not in blocked]
    if not tools:
        raise RuntimeError("none of the job's tools exist")
    return AgentLoop(
        brain=_BRAIN, tools=tools, execute=execute, activity_for=_tool_to_activity, count_tokens=_count_tokens,
        temperature=min(llm.temperature, 0.5),
        cfg=LoopConfig(max_rounds=0, max_tokens=LUCY_MAX_TOKENS, tool_timeout=LUCY_TOOL_TIMEOUT,
                       ctx_tokens=int(llm.cfg.get("context_length", 100000)), http_timeout=LUCY_TIMEOUT,
                       plan_tool=(access != "read")),
        trace=_agent_trace, session_id=session_id, tool_catalog=catalog,
        on_tools_added=lambda names: _note_added_tools(session_id, names), gate=gate)


def _jobs_hooks():
    return _autonomy.JobHostHooks(
        make_agent=_jobs_make_agent, execute=lambda name, args: execute_tool_call(name, args), persona=_persona_text,
        llm_ready=_proactive_llm_ready, llm_complete=_proactive_llm_complete, count_tokens=_count_tokens,
        layer=lambda: _safety.get(), tier_of=lambda name: _safety.get()._tier_of(name),
        begin_session=lambda sid: _current_session.set(sid))


_JOBS_UPKEEP = False


def _jobs_register_upkeep(reflect_sched) -> bool:
    """P8: reflection and the weekly trace review run as upkeep jobs on the queue (jobs.system_jobs: false = their own
    loops, like before). Returns True when the queue took them over."""
    eng = _proactive.get_engine()
    if eng is None or eng.jobs is None or not (eng.cfg.get("jobs") or {}).get("system_jobs", True):
        return False

    async def reflect():
        res = await reflect_sched.tick() if reflect_sched else None
        if not res:
            return ""
        return f"Dream ({res.get('status')}): {len(res.get('proposed') or [])} suggestion(s) for you"

    async def mining():
        if _safety.get().paused or not _selfdev.get_miner().due():
            return ""
        await asyncio.to_thread(_selfdev.get_miner().run, "weekly")
        return "Weekly trace review done"

    eng.jobs.register_builtin("reflect", reflect, label="Dream (suggests what to learn)", needs_llm=True, every_minutes=5)
    eng.jobs.register_builtin("trace_mining", mining, label="Weekly trace review", every_minutes=60)
    eng.jobs.ensure_system_jobs()
    return True


@_on_startup
async def _proactive_start():
    try:
        _proactive.init(_proactive.ProactiveHost(
            root=_paths.ROOT, runtime=_paths.RUNTIME, append_message=_append_message,
            pick_session=_proactive_pick_session, recent_messages=lambda sid, n: _get_messages(sid)[-n:],
            is_busy=_proactive_is_busy, health=_proactive_health,
            persona=_persona_text, llm_ready=_proactive_llm_ready, llm_complete=_proactive_llm_complete,
            run_agent=_proactive_run_agent, memory_context=_memory_manager.get_contextual_memory,
            sticker=_proactive_sticker, speak=_proactive_speak, greet=_proactive_greet, paused=lambda: _safety.get().paused,
            job_hooks=_jobs_hooks(), see=_proactive_see))
        await _proactive.start()
    except Exception as e:                                # noqa: BLE001 - Lucy must start even if this cannot
        logger.error(f"Proactive system failed to start: {e}", exc_info=True)


async def _proactive_see(path: str, prompt: str) -> str:
    """V6 H: the loaded model's description of a picture (watch mode); the same call as the analyze_image tool."""
    from lucy.tools.media import _analyze_image
    return await _analyze_image(path, prompt)


@_on_shutdown
async def _proactive_stop():
    await _proactive.stop()


# === Safety layer (P1): permissions, approvals, audit, undo. These routes are for the USER (the UI); the agent has no
# tool that calls them, its shell gets no API key, and any shell command mentioning them always asks first.
@_on_startup
async def _safety_start():
    layer = _safety.install()
    if layer.constitution.note:
        logger.info(f"Safety: {layer.constitution.note}")
    if layer.constitution.problems:
        logger.error(f"Safety: constitution files changed without being sealed: {layer.constitution.problems}. "
                     "Lucy will not run tools until you run: python -m lucy.safety seal")
    for p in layer.cfg.problems:
        logger.warning(f"Safety config: {p}")


# Safety routes (status, approvals, mode, seal, pause, broker, backups, audit) live in routes_safety.py (C1).
from lucy.server import routes_safety as _routes_safety     # noqa: E402  (needs verify_api_key and _require_pin above)
app.include_router(_routes_safety.router)


# === MCP (P4). Servers come from .core/mcp.json (a constitution file: only the user edits it, then reseals). These routes
# only switch a server the user already declared on/off, re-read its tool list or stop it. For the USER (the UI).
@_on_startup
async def _mcp_start():
    await asyncio.to_thread(_mcp.get().start)        # reads the config + cached tool lists; slow work runs in a thread
    for p in _mcp.get().problems:
        logger.warning(f"MCP config: {p}")


@_on_shutdown
async def _mcp_stop():
    await asyncio.to_thread(_mcp.get().shutdown)


# === Persona that grows (P6): SELF file, changelog + revert, the idle/nightly reflection job, daily notes. These routes are
# for the USER (Settings > Persona). The agent can only call update_self; it has no tool for revert or reflect.
_reflector = None
_reflect_sched = None


def _reflect_fetch(after_id: int, limit: int) -> list:
    """The newest `limit` chat messages after `after_id`, oldest first (background / CLI sessions and the avatar's
    temporary mini chat are left out: V5 B3, temporary means temporary)."""
    with _db_lock:
        rows = _conn.execute(
            "SELECT rowid AS id, session_id, role, content, created_at FROM messages WHERE rowid > ? "
            "AND role IN ('user', 'assistant') AND session_id NOT LIKE 'cli-%' AND session_id NOT LIKE 'proactive%' "
            "AND session_id NOT LIKE ? AND session_id NOT LIKE 'eval-%' ORDER BY rowid DESC LIMIT ?",
            (after_id, "avatar-%", limit)).fetchall()
    return [{k: r[k] for k in r.keys()} for r in reversed(rows)]


def _reflect_idle_for():
    eng = _proactive.get_engine()
    ts = float(getattr(eng, "last_user_ts", 0) or 0) if eng else 0.0
    return (time.time() - ts) if ts else None


@_on_startup
async def _persona_start():
    global _reflector, _reflect_sched
    try:
        from lucy.persona import reflect as _reflect_mod
        # V9 K: in runtime/ (never uploaded): suggestions quote his chats
        dream, old = _paths.RUNTIME / "data" / "dream.json", _paths.RUNTIME / "data" / "reflection_state.json"
        if old.exists() and not dream.exists():
            old.replace(dream)
        _reflector = _reflect_mod.Reflector(
            store=_persona_mod.get_store(), memory=_memory_manager, fetch_messages=_reflect_fetch,
            llm_complete=_proactive_llm_complete, llm_ready=_proactive_llm_ready,
            state_path=dream, notes_dir=_paths.RUNTIME / "data" / "learned",
            trace_path=_AGENT_TRACE_PATH)
        _reflect_sched = _reflect_mod.ReflectionScheduler(
            _reflector, paused=lambda: _safety.get().paused, busy=_proactive_is_busy, idle_for=_reflect_idle_for,
            enabled=os.environ.get("LUCY_REFLECT", "1") != "0",
            pc_busy=lambda: _pc_state.block_reason({}))           # E4 (own-loop mode; the queue checks it per job)
        _reflector.skills = _skills_manager                  # V9 H: where an approved skill is saved
        llm.hold_minutes = _reflect_sched.hold_minutes
        global _JOBS_UPKEEP
        _JOBS_UPKEEP = _jobs_register_upkeep(_reflect_sched)
        if not _JOBS_UPKEEP:
            _reflect_sched.start()
        for p in _persona_mod.get_store().problems():
            logger.warning(f"SELF file: {p}")
    except Exception as e:                                # noqa: BLE001 - Lucy must start even if this cannot
        logger.error(f"Reflection job failed to start: {e}", exc_info=True)


@_on_shutdown
async def _persona_stop():
    if _reflect_sched:
        await _reflect_sched.stop()


# === P7 self-evolution (lucy.selfdev, a constitution package). Lane A = Lucy's own sandboxed tools, Lane B = gated changes
# to Lucy Core. These routes are for the USER (Settings > Evolve): approving a Lane B change, rolling back, promoting a
# user tool's tier or switching it back on are decisions the agent has no tool for.
from lucy import selfdev as _selfdev                         # noqa: E402
from lucy.selfdev.lane_b import LaneBError as _LaneBError    # noqa: E402
from lucy.selfdev.user_tools import ToolError as _UserToolError   # noqa: E402

_mine_task = None


async def _mine_loop():
    """Weekly trace review (deterministic, no model): checked hourly, skipped while paused."""
    while True:
        try:
            if not _safety.get().paused and _selfdev.get_miner().due():
                await asyncio.to_thread(_selfdev.get_miner().run, "weekly")
        except Exception as e:                            # noqa: BLE001
            logger.warning(f"trace mining failed: {e}")
        await asyncio.sleep(3600)


@_on_startup
async def _selfdev_start():
    global _mine_task
    try:
        n = await asyncio.to_thread(_selfdev.get_tools().sync)
        if n:
            logger.info(f"Self-evolution: {n} user tool(s) registered")
        if os.environ.get("LUCY_CANARY") != "1" and not _JOBS_UPKEEP:
            _mine_task = asyncio.get_running_loop().create_task(_mine_loop())
    except Exception as e:                                # noqa: BLE001 - Lucy must start even if this cannot
        logger.error(f"Self-evolution failed to start: {e}", exc_info=True)


@_on_shutdown
async def _selfdev_stop():
    if _mine_task:
        _mine_task.cancel()


async def _json_body(request: Request) -> dict:
    try:
        b = await request.json()
        return b if isinstance(b, dict) else {}
    except Exception:                                     # noqa: BLE001
        return {}


app.include_router(_proactive.router, dependencies=[Depends(verify_api_key)])
app.include_router(_proactive.public_router)
app.include_router(_autonomy.router, dependencies=[Depends(verify_api_key)])     # P8: /api/jobs/* (the Tasks panel)


# === P9 desk routes (projects, edit / branch / rewind, @files, usage meter, export, settings overview) ===
async def _desk_usage(session_id):
    limit = int(llm.cfg.get("context_length", 100000))
    tokens = 0
    if session_id and _session_exists(session_id):
        tokens = _count_message_tokens(await asyncio.to_thread(_build_messages, session_id, ""))
    return {"tokens": tokens, "limit": limit, "model": llm.model_name, "reasoning": bool(llm.reasoning), "estimate": True}


def _desk_title(session_id):
    with _db_lock:
        row = _conn.execute("SELECT title FROM sessions WHERE session_id = ?", (session_id,)).fetchone()
    return row["title"] if row else ""


async def _desk_overview():
    st = _safety.get().status(None)
    servers = _mcp.get().status().get("servers", [])
    runner = _autonomy.get_runner()
    jobs = runner.status() if runner else {}
    return {"permission": {"mode": st.get("mode"), "label": st.get("mode_label"), "paused": st.get("paused")},
            "connectors": [{"name": s["name"], "enabled": s["enabled"], "running": s["running"], "tools": s["tools"],
                            "error": s["error"]} for s in servers],
            "tasks": {k: jobs.get(k) for k in ("enabled", "running", "active", "parked", "waiting_ok")},
            "library": _library.stats(), "projects": len(_desk_ctx.projects.list())}


_desk_ctx.hooks.update({"usage": _desk_usage, "now": _now_str, "title_of": _desk_title, "overview": _desk_overview,
                        "audit": lambda event, **kw: _safety.get().audit.write(event=event, by="user (ui)", **kw)})
app.include_router(_desk_web.build_router(lambda: _desk_ctx), dependencies=[Depends(verify_api_key)])


# === Route groups moved out of api.py (plan item C1). Each module's router is included here; the route functions
# stay importable as api.<name> (tests and older code call some of them directly).
from lucy.server import routes_pages as _routes_pages  # noqa: E402
app.include_router(_routes_pages.router)
from lucy.server.routes_pages import login_page, login_submit, logout, auth_sessions, auth_session_revoke, auth_sessions_revoke_others, root, serve_css, serve_js, serve_vendor_font, serve_vendor, serve_logo, serve_file, health_panel, memory_panel  # noqa: E402,F401
from lucy.server import routes_admin as _routes_admin  # noqa: E402
app.include_router(_routes_admin.router)
from lucy.server.routes_admin import server_restart, server_stop, get_logs, fast_health_check, model_metrics, session_metrics, health_full, health_recheck, llm_sleep, llm_wake, embed_restart, llm_status, llm_settings, doctor_report, llm_stats_route, disk_report  # noqa: E402,F401
from lucy.server import routes_sessions as _routes_sessions  # noqa: E402
app.include_router(_routes_sessions.router)
from lucy.server.routes_sessions import list_sessions, create_session, get_session, delete_session  # noqa: E402,F401
from lucy.server import routes_skills as _routes_skills  # noqa: E402
app.include_router(_routes_skills.router)
from lucy.server.routes_skills import list_skills, get_connectors, create_connector, update_connector, delete_connector, learn_skill, import_skills, add_skill, set_skill_enabled, delete_skill  # noqa: E402,F401
from lucy.server import routes_extras as _routes_extras  # noqa: E402
app.include_router(_routes_extras.router)
from lucy.server.routes_extras import mcp_status, mcp_enabled, mcp_refresh, mcp_stop, persona_status, persona_changelog, persona_revert, persona_reflect, persona_notes, selfdev_status, selfdev_proposal, selfdev_decide, selfdev_rollback, selfdev_tool, selfdev_log, selfdev_mine  # noqa: E402,F401
from lucy.server import routes_chat as _routes_chat  # noqa: E402  (A4 slice 3)
app.include_router(_routes_chat.router)
from lucy.server.routes_chat import chat_endpoint, tts_endpoint, cua_endpoint, cli_chat_endpoint  # noqa: E402,F401
from lucy.server import routes_avatar as _routes_avatar  # noqa: E402  (V4: Lucy Avatar control + /avatar proxy)
app.include_router(_routes_avatar.router)
from lucy.server import routes_thoughts as _routes_thoughts  # noqa: E402  (V7 D4: the Thoughts panel)
app.include_router(_routes_thoughts.router)
from lucy.server import routes_link as _routes_link  # noqa: E402  (V8 B: Settings > General > Phone link)
app.include_router(_routes_link.router)
from lucy.server import routes_vision as _routes_vision  # noqa: E402  (V8 H: Show her, one camera frame, never saved)
app.include_router(_routes_vision.router)
from lucy.server import routes_preview as _routes_preview  # noqa: E402  (V8 N4: sandboxed previews of generated pages)
app.include_router(_routes_preview.router)
from lucy.server import routes_events as _routes_events  # noqa: E402  (V7 C3: /api/events)
app.include_router(_routes_events.router)
from lucy.server import avatar_control as _avatar_control  # noqa: E402
_on_shutdown(_avatar_control.shutdown)                     # stop lucy_avatar with Lucy Core
_on_startup(lambda: _purge_temp_sessions())               # V4: avatar mini-chat leftovers from a closed browser
