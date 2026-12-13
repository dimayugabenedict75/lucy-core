"""Making sense of the activity timeline (plan V6 phases E2 and E4). Pure functions; no Windows, no model.

  category(app, title)  coding / docs / browser / chat / media / game / lucy / other (the user's corrections win)
  blocks(segments)      focus blocks: one kind of WORK (coding, docs) with steady input, short detours allowed
  read(segments, now)   the picture right now: state (flow / steady / winding_down / away / gaming), the current
                        and the last finished block, recent switching, and the MOMENT worth speaking at, if any

A moment is a natural breakpoint (research on interruptions: they cost far less at task boundaries than mid-task):
  breather   a long focus block just ended (you stepped away a few minutes or switched to something lighter)
  bridge     a block on one project ended and you started on another (she can connect it to what was planned)
  stretch    a very long block with a short pause in it right now (only at a micro-break, never mid-flow)
Nothing is suggested while you are in flow, gaming, or away. A moment stays "fresh" for FRESH_S (15 min): when the
model is asleep in Lazy mode she says nothing, and if it loads in time she can still bring it up.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional

WORK = ("coding", "docs")
LIGHT = ("media", "game", "chat")
FRESH_S = 15 * 60
CATEGORIES = {
    "coding": ("code.exe", "code - insiders.exe", "cursor.exe", "devenv.exe", "pycharm64.exe", "idea64.exe",
               "rider64.exe", "webstorm64.exe", "clion64.exe", "sublime_text.exe", "notepad++.exe", "zed.exe",
               "windowsterminal.exe", "wt.exe", "powershell.exe", "pwsh.exe", "cmd.exe", "git-bash.exe", "mintty.exe",
               "githubdesktop.exe", "godot.exe", "unity.exe", "blender.exe"),
    "docs": ("winword.exe", "excel.exe", "powerpnt.exe", "onenote.exe", "acrobat.exe", "acrord32.exe",
             "obsidian.exe", "notion.exe", "logseq.exe", "notepad.exe", "figma.exe"),
    "browser": ("chrome.exe", "msedge.exe", "firefox.exe", "opera.exe", "brave.exe", "vivaldi.exe", "zen.exe"),
    "chat": ("discord.exe", "slack.exe", "telegram.exe", "whatsapp.exe", "teams.exe", "ms-teams.exe", "signal.exe"),
    "media": ("vlc.exe", "spotify.exe", "mpv.exe", "potplayermini64.exe", "netflix.exe", "music.ui.exe",
              "applemusic.exe"),
    "game": ("steam.exe", "epicgameslauncher.exe", "genshinimpact.exe", "yuanshen.exe", "starrail.exe",
             "zenlesszonezero.exe",
             "riotclientservices.exe", "leagueclient.exe", "valorant.exe", "battle.net.exe", "minecraft.exe",
             "javaw.exe"),
    "lucy": ("lucy core.exe", "lucy.exe"),
}
_BY_APP = {a: cat for cat, apps in CATEGORIES.items() for a in apps}
# a browser tab says more than "browser" (only when titles are allowed)
_TITLE_HINTS = (("media", re.compile(r"youtube|twitch|netflix|crunchyroll|prime video|disney\+|spotify", re.I)),
                ("coding", re.compile(r"github|gitlab|stack ?overflow|localhost|127\.0\.0\.1|docs\.python|mdn web docs"
                                      r"|hugging ?face|pypi", re.I)),
                ("docs", re.compile(r"google docs|google sheets|google slides|notion|confluence|overleaf", re.I)),
                ("chat", re.compile(r"discord|messenger|whatsapp|telegram|gmail|outlook", re.I)))


def category(app: str, title: str = "", custom: Optional[dict] = None, fullscreen: str = "") -> str:
    a = str(app or "").lower()
    if custom and a in custom:
        return custom[a]
    if a == "private":
        return "private"
    if fullscreen and "game" in fullscreen:
        return "game"
    cat = _BY_APP.get(a, "other" if a else "")
    if cat == "browser" and title:
        for c, rx in _TITLE_HINTS:
            if rx.search(title):
                return c
    return cat


def project_of(title: str) -> str:
    """A project / file name from an editor title ("api.py - Lucy_Core - Visual Studio Code" -> "Lucy_Core")."""
    t = str(title or "")
    m = re.search(r" - ([^-]{2,60}) - (?:Visual Studio Code|Cursor|VSCodium)$", t)
    if m:
        return m.group(1).strip()
    m = re.search(r"^([\w.-]{2,60}) \[[^\]]+\] – ", t)            # JetBrains: "Lucy_Core [C:\...] – file.py"
    if m:
        return m.group(1)
    return ""


@dataclass
class Block:
    category: str
    start: float
    end: float
    active_s: float
    apps: list = field(default_factory=list)
    project: str = ""

    @property
    def minutes(self) -> float:
        return (self.end - self.start) / 60


def blocks(segs: list, *, detour_s: float = 180, min_active_ratio: float = 0.4, min_s: float = 25 * 60) -> list:
    """Focus blocks: runs of one WORK category; detours to other apps up to `detour_s` stay inside the block, and
    an idle stretch (segments without input) longer than `detour_s` ends it."""
    out, run = [], None
    for s in segs:
        cat, dur = s.get("category") or "", float(s["end"] - s["start"])
        idle_long = dur > detour_s and s.get("active_s", 0) < dur * 0.15
        if cat in WORK and not idle_long:
            p = project_of(s.get("title", ""))
            same_project = not p or not run or not run.project or p == run.project   # a new project = a new block
            if run and run.category == cat and s["start"] - run.end <= detour_s and same_project:
                run.end, run.active_s = s["end"], run.active_s + float(s.get("active_s", 0))
            else:
                if run:
                    out.append(run)
                run = Block(cat, s["start"], s["end"], float(s.get("active_s", 0)))
            if s.get("app") not in run.apps:
                run.apps.append(s.get("app"))
            if p:
                run.project = p
        elif run and (dur > detour_s or idle_long):
            out.append(run)
            run = None
    if run:
        out.append(run)
    return [b for b in out if b.end - b.start >= min_s and b.active_s >= (b.end - b.start) * min_active_ratio]


@dataclass
class Picture:
    state: str                      # flow / steady / winding_down / away / gaming / idle
    now_category: str = ""
    current: Optional[Block] = None   # the block still going on
    last: Optional[Block] = None      # the last finished block
    switches_10m: int = 0
    active_ratio_10m: float = 0.0
    idle_s: float = 0.0
    moment: Optional[dict] = None     # {"type", "why", "facts", "key"} or None
    side_category: str = ""           # V6 H: the biggest other visible window (an ultrawide used as two screens)
    side_app: str = ""
    screen: str = ""                  # V6 H: her last one-line description of the screen (watch mode)


def _file_of(title: str) -> str:
    """The file part of an editor title ("api.py - Lucy_Core - Visual Studio Code" -> "api.py")."""
    return str(title or "").split(" - ")[0].strip().lstrip("● *").strip()


def stuck(segs: list, now: float, minutes: float = 10, min_hops: int = 4) -> Optional[dict]:
    """V7 E3: the same file in an editor for `minutes`, with at least `min_hops` trips away (browser, docs, a terminal
    title change does not count) and back, and still working: "stuck" rather than "in flow". Needs window titles."""
    win = now - minutes * 60
    rec = [s for s in segs if s["end"] >= win]
    code = [s for s in rec if s.get("category") == "coding" and _file_of(s.get("title", ""))]
    if not code or now - code[-1]["end"] > 90:
        return None                                   # not in the editor right now
    files = {_file_of(s["title"]) for s in code}
    if len(files) != 1 or code[0]["start"] > win + 90:
        return None                                   # other files too, or not that long yet
    cats = [("code" if s.get("category") == "coding" else "away") for s in rec
            if s.get("category") not in ("media", "game", "private", "lucy")]
    hops = sum(1 for a, b in zip(cats, cats[1:]) if a == "away" and b == "code")
    active = sum(float(s.get("active_s", 0)) for s in rec)
    if hops < min_hops or active < minutes * 60 * 0.3:
        return None
    f = files.pop()
    mins = round((now - code[0]["start"]) / 60)
    return {"type": "stuck", "key": f"stuck:{f}:{int(code[0]['start'] // 600)}",
            "facts": {"file": f, "minutes": mins, "hops": hops, "project": project_of(code[-1].get("title", ""))},
            "why": f"{mins} min on {f}, back and forth to the browser {hops} times"}


def read(segs: list, now: float, *, idle_s: float = 0.0, fullscreen: str = "",
         breather_min: float = 45, stretch_min: float = 110, stuck_min: float = 10) -> Picture:
    """The picture right now and the moment to speak at, if any (see the module text)."""
    recent = [s for s in segs if s["end"] >= now - 600]
    span = max(1.0, min(600.0, now - (recent[0]["start"] if recent else now)))
    active = sum(min(float(s.get("active_s", 0)), float(s["end"] - max(s["start"], now - 600))) for s in recent)
    ratio = max(0.0, min(1.0, active / span)) if recent else 0.0
    switches = max(0, len({(s.get("app"), s.get("title")) for s in recent}) - 1)
    now_cat = segs[-1].get("category", "") if segs else ""
    side_cat = (segs[-1].get("side_category") or "") if segs else ""
    side_app = (segs[-1].get("side_app") or "") if segs else ""
    bl = blocks(segs)
    current = bl[-1] if bl and now - bl[-1].end <= 120 and idle_s < 180 else None
    last = next((b for b in reversed(bl) if b is not current), None)
    if fullscreen or now_cat == "game":
        state = "gaming"
    elif idle_s >= 300:
        state = "away"
    elif current and ratio >= 0.6 and switches <= 3 and idle_s < 60 and side_cat != "media":
        state = "flow"                               # typing NOW, steadily, in one thing (a side video: not deep)
    elif current and 60 <= idle_s < 180:
        state = "pausing"                            # a micro-break inside a block
    elif current and (ratio < 0.4 or switches >= 6):
        state = "winding_down"
    elif ratio > 0.05:
        state = "steady"
    else:
        state = "idle"
    pic = Picture(state, now_cat, current, last, switches, round(ratio, 2), idle_s, side_category=side_cat,
                  side_app=side_app)
    if state in ("gaming", "away", "flow"):
        return pic                                   # never: you are playing, gone, or deep in it
    if last and now - last.end <= FRESH_S and last.minutes >= breather_min and not current:
        mins = round(last.minutes)
        facts = {"block_minutes": mins, "block_category": last.category, "block_apps": last.apps[:3],
                 "project": last.project, "now_category": now_cat, "ended_min_ago": round((now - last.end) / 60)}
        if side_cat:
            facts["side"] = f"{side_app} ({side_cat}) on the side"
        nxt = current or (bl[-1] if bl and bl[-1] is not last else None)
        if now_cat in WORK and nxt is None and last.project and _now_project(segs) not in ("", last.project):
            facts["next_project"] = _now_project(segs)
            pic.moment = {"type": "bridge", "key": f"bridge:{int(last.end)}", "facts": facts,
                          "why": f"{mins} min on {last.project}, now on {facts['next_project']}"}
        else:
            pic.moment = {"type": "breather", "key": f"breather:{int(last.end)}", "facts": facts,
                          "why": f"{mins} min of {last.category}" + (f" on {last.project}" if last.project else "")
                                 + ", then a pause"}
    elif current and current.minutes >= stretch_min and 60 <= idle_s < 180:
        pic.moment = {"type": "stretch", "key": f"stretch:{int(current.start)}",
                      "facts": {"block_minutes": round(current.minutes), "block_category": current.category,
                                "project": current.project},
                      "why": f"{round(current.minutes)} min of {current.category} with a short pause right now"}
    elif stuck_min and idle_s < 120:
        pic.moment = stuck(segs, now, stuck_min)      # V7 E3 (flow / gaming / away already returned above)
    return pic


def _now_project(segs: list) -> str:
    for s in reversed(segs[-5:]):
        p = project_of(s.get("title", ""))
        if p:
            return p
    return ""
