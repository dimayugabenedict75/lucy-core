"""Things Lucy notices on her own. Each watcher looks at the situation and may propose a Candidate;
the engine then asks the Policy whether she is allowed to say it and has the model (or a template) word it.

  greeting   - a chat window opened after a long absence
  checkin    - quiet for a long while in the daytime; the model decides if there is anything worth saying
  alerts     - the model failed to load, the disk is nearly full, the log has grown huge
  notice     - V6 E: a natural breakpoint in what you are doing (a long focus block just ended, a switch to another
               project, a short pause in a very long stretch), from the awareness timeline; never in flow or games

Watchers never talk to the model or the user directly and never raise: they are cheap, synchronous looks.
"""

from __future__ import annotations

import logging
import shutil
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable

from . import phone_push as _phone_push
from .config import parse_hhmm, period_of_day
from .policy import Policy
from .store import Store
from .compose import recent_tail

logger = logging.getLogger("lucy.core.proactive")


@dataclass
class Candidate:
    kind: str                       # greeting | checkin | alert
    key: str = ""                   # dedupe/cooldown key
    facts: dict = field(default_factory=dict)
    text: str | None = None         # already written (alerts); None = compose it
    cooldown_s: float = 0.0         # silence for this key after it is sent
    llm_allowed: bool = True


@dataclass
class Ctx:
    now: float
    dt: datetime
    cfg: dict
    store: Store
    policy: Policy
    ui_clients: int
    ui_connected_for: float
    last_user_ts: float
    session: str | None
    recent: Callable[[str, int], list]
    health: dict
    root: Path
    runtime: Path
    memory: Callable[[str], str]
    state: dict                     # watcher-private memory that lives as long as the engine
    awareness: object = None        # V6 E: lucy.awareness.AwarenessService (None = noticing off / not available)


def _cooling(ctx: Ctx, kind: str, key: str) -> bool:
    return ctx.now < float(ctx.store.kv_get(f"cool:{kind}:{key}", 0) or 0)


def _nobody_there(ctx: Ctx) -> bool:
    """V8 R: a window left open is not a person. True when the PC has had no input for a while (awareness says "away")
    and the chat was not just opened (a phone opening the page while the PC sits idle still gets greeted). With
    noticing off or paused there is no way to tell, so nothing changes."""
    if ctx.awareness is None or ctx.ui_connected_for < 120:
        return False
    pic = ctx.awareness.picture(ctx.now)
    return pic is not None and pic.state == "away"


# ------------------------------------------------------------------------------------ greeting
def greeting(ctx: Ctx) -> Candidate | None:
    g = ctx.cfg["greeting"]
    if not g.get("enabled") or ctx.ui_clients <= 0 or ctx.ui_connected_for < 2:
        return None
    gap = float(g["min_gap_hours"]) * 3600
    if ctx.now - ctx.last_user_ts < gap or _cooling(ctx, "greeting", "") or _nobody_there(ctx):
        return None
    end_of_day = ctx.dt.replace(hour=23, minute=59, second=59).timestamp()
    ahead = [f"{datetime.fromtimestamp(r['due_ts'], ctx.dt.tzinfo).strftime('%H:%M')} {r['text'][:60]}"
             for r in ctx.store.active_between(ctx.now, end_of_day, 5) if r["kind"] == "reminder"]
    hours_away = round((ctx.now - ctx.last_user_ts) / 3600) if ctx.last_user_ts else 0
    facts = {"name": ctx.cfg["user_name"], "period": period_of_day(ctx.dt), "weekday": ctx.dt.strftime("%A"),
             "date": f"{ctx.dt.day} {ctx.dt.strftime('%b')}", "rest_day": ctx.policy.is_rest_day(ctx.dt),
             "reminders_today": ahead, "hours_away": hours_away if hours_away < 24 * 14 else 0}
    return Candidate("greeting", "", facts, cooldown_s=gap, llm_allowed=g.get("compose", "llm") == "llm")


# ------------------------------------------------------------------------------------ check-in
def checkin(ctx: Ctx) -> Candidate | None:
    c = ctx.cfg["checkin"]
    if not c.get("enabled") or (ctx.ui_clients <= 0 and not _phone_push.enabled()) or not ctx.session:
        return None
    idle = ctx.now - ctx.last_user_ts
    if idle < float(c["idle_minutes"]) * 60 or idle > float(c["idle_max_hours"]) * 3600:
        return None
    lo, hi = c["hours"]
    h_lo, h_hi = parse_hhmm(lo), parse_hhmm(hi)
    now_m = ctx.dt.hour * 60 + ctx.dt.minute
    if not (h_lo[0] * 60 + h_lo[1] <= now_m < h_hi[0] * 60 + h_hi[1]):
        return None
    if _cooling(ctx, "checkin", "") or (_nobody_there(ctx) and not _phone_push.enabled()):
        return None
    msgs = ctx.recent(ctx.session, 8)
    if not msgs:
        return None                                  # nothing to follow up on
    last_user = next((m["content"] for m in reversed(msgs) if m.get("role") == "user"), "")
    mins = int(idle // 60)
    facts = {"name": ctx.cfg["user_name"], "period": period_of_day(ctx.dt), "weekday": ctx.dt.strftime("%A"),
             "idle": f"{mins // 60}h {mins % 60}m" if mins >= 60 else f"{mins} minutes",
             "rest_day": ctx.policy.is_rest_day(ctx.dt), "tail": recent_tail(msgs),
             "memory": (ctx.memory(str(last_user)[:200]) or "")[:500]}
    return Candidate("checkin", "", facts, cooldown_s=float(c["skip_cooldown_minutes"]) * 60)


# ------------------------------------------------------------------------------------ notice (V6 E)
def notice(ctx: Ctx) -> Candidate | None:
    """A breakpoint worth a few words. The model writes it (silence when it is not loaded: the user's choice); the
    moment stays fresh for 15 minutes, so a later watch tick can still say it if the model comes up in time."""
    nc = ctx.cfg.get("notice") or {}
    svc = ctx.awareness
    if not nc.get("enabled", True) or svc is None or ctx.ui_clients <= 0:
        return None
    from lucy.awareness.service import learned_multiplier
    events = list(reversed(ctx.store.recent_events(12, kinds=("notice",), status="sent")))   # oldest first
    by_type: dict = {}
    for e in events:
        by_type.setdefault(str(e.get("key") or "").split(":")[0], []).append(e)
    mult = {t: learned_multiplier(v, ctx.now) for t, v in by_type.items()}
    pic = svc.picture(ctx.now, breather_min=float(nc.get("breather_minutes", 45)) * mult.get("breather", 1.0),
                      stretch_min=float(nc.get("stretch_minutes", 110)) * mult.get("stretch", 1.0),
                      stuck_min=float(nc.get("stuck_minutes", 10)) * mult.get("stuck", 1.0))
    if pic is None or not pic.moment:
        return None
    m = pic.moment
    if ctx.store.kv_get(f"noticed:{m['key']}"):                      # this very moment was already used
        return None
    cool = float(nc.get("cooldown_minutes", 45)) * 60 * mult.get(m["type"], 1.0)
    if _cooling(ctx, "notice", ""):
        return None
    facts = {"name": ctx.cfg["user_name"], "type": m["type"], "why": m["why"], **m["facts"],
             "period": period_of_day(ctx.dt), "state": pic.state}
    if ctx.session:
        msgs = ctx.recent(ctx.session, 6)
        if msgs:
            facts["tail"] = recent_tail(msgs)                         # E3: connect it with what you talked about
    return Candidate("notice", m["key"], facts, cooldown_s=cool)


# ------------------------------------------------------------------------------------ alerts
def alerts(ctx: Ctx) -> list[Candidate]:
    a = ctx.cfg["alerts"]
    if not a.get("enabled"):
        return []
    out: list[Candidate] = []
    cool = float(a["cooldown_hours"]) * 3600

    # the model failed to load (and stayed failed)
    h = ctx.health or {}
    if a.get("model_error") and h.get("llm_phase") == "error":
        first = ctx.state.setdefault("model_error_since", ctx.now)
        if ctx.now - first >= float(a["model_error_after_seconds"]) and not _cooling(ctx, "alert", "model_error"):
            err = str(h.get("llm_error") or "no details").strip().splitlines()[0][:140]
            out.append(Candidate("alert", "model_error", {"text": f"{h.get('llm_label', 'The model')} failed to load: {err}. "
                                                                  "Try again from Settings > Model."},
                                 text=None, cooldown_s=cool, llm_allowed=False))
    else:
        ctx.state.pop("model_error_since", None)

    # low disk
    try:
        free_gb = shutil.disk_usage(ctx.root).free / 1e9
        if free_gb < float(a["disk_free_gb"]) and not _cooling(ctx, "alert", "disk"):
            out.append(Candidate("alert", "disk", {"text": f"Only **{free_gb:.1f} GB** free on this drive. Models and logs need room."},
                                 cooldown_s=cool, llm_allowed=False))
    except OSError:
        pass

    # runaway log
    try:
        log = ctx.runtime / "lucy_core.log"
        mb = log.stat().st_size / 1e6 if log.exists() else 0
        if mb >= float(a["log_mb"]) and not _cooling(ctx, "alert", "log"):
            out.append(Candidate("alert", "log", {"text": f"`runtime/lucy_core.log` is **{mb:.0f} MB**. Worth trimming."},
                                 cooldown_s=cool * 4, llm_allowed=False))
    except OSError:
        pass

    # O3: slower checks (sealed safety files, database integrity, backup age), at most every deep_check_hours
    every = float(a.get("deep_check_hours", 6)) * 3600
    if ctx.now - float(ctx.state.get("deep_checked", 0) or 0) >= every:
        ctx.state["deep_checked"] = ctx.now
        ctx.state["deep"] = deep_checks(ctx.root, ctx.runtime, a, ctx.now)
    for key, text in (ctx.state.get("deep") or {}).items():
        if not _cooling(ctx, "alert", key):
            out.append(Candidate("alert", key, {"text": text}, cooldown_s=cool, llm_allowed=False))
    return out


def deep_checks(root: Path, runtime: Path, a: dict, now: float) -> dict:
    """{alert key: text} for problems found. Each check is optional (alerts.seal / databases / backup_days) and can
    never raise. Only for a real Lucy folder (one with .core/permissions.yaml): a bare folder (tests, a fresh copy)
    has no seal to check and would get a false "safety files changed" alarm (2026-11-28: 10 proactive tests)."""
    found: dict = {}
    if not (Path(root) / ".core" / "permissions.yaml").is_file():
        return found
    if a.get("seal", True):
        try:
            from lucy.safety.constitution import Constitution
            diff = Constitution(root).diff()
            if diff:
                found["seal"] = (f"{len(diff)} safety file(s) changed without being sealed (first: `{diff[0][:80]}`), so "
                                 "I refuse every tool. If you made these changes, run **seal.bat** (or Settings > "
                                 "Safety > Seal). If you did not, tell me before sealing anything.")
        except Exception:                                # noqa: BLE001
            logger.exception("seal check failed")
    if a.get("audit", True):
        try:
            from lucy.safety import audit
            v = audit.verify(Path(runtime) / "logs" / "audit.jsonl")
            if not v["ok"]:
                found["audit"] = (f"My audit log was changed after it was written (line {v['line']}: {v['problem']}). "
                                  "Something edited `runtime/logs/audit.jsonl`; keep a copy and check that line.")
        except Exception:                                # noqa: BLE001
            logger.exception("audit check failed")
    if a.get("skills", True):
        try:
            from lucy import skill_guard
            r = skill_guard.review(Path(root), create=False)
            if r["changed"]:
                found["skills"] = (f"{len(r['changed'])} skill/tool file(s) changed since you approved them (first: "
                                   f"`{r['changed'][0]}`). Check them, then run `.\\lucy.ps1 skills approve`.")
        except Exception:                                # noqa: BLE001
            logger.exception("skills check failed")
    if a.get("databases", True):
        try:
            from lucy import dbcare
            bad = [r for r in dbcare.check_all(runtime) if r.get("integrity") not in ("ok", "busy")]
            if bad:
                found["database"] = ("Database problem: " + "; ".join(f"`{r['name']}` {r.get('integrity')}" for r in bad[:3])
                                     + ". Stop me and restore the newest backup (docs/BACKUP.md).")
        except Exception:                                # noqa: BLE001
            logger.exception("database check failed")
    days = float(a.get("backup_days", 2) or 0)
    if days:
        try:
            from lucy import backup
            items = [p for p in backup.list_backups(backup.default_dest()) if "-pre-restore" not in p.name]
            if items:                                     # only once backups were set up
                age = (now - items[-1].stat().st_mtime) / 86400
                if age > days:
                    found["backup"] = (f"My newest backup is **{age:.0f} days** old. Is the \"Lucy Backup\" task still "
                                       "running? (docs/BACKUP.md)")
        except Exception:                                # noqa: BLE001
            logger.exception("backup check failed")
    return found
