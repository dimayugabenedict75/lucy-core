"""Per-turn limits checked before a tool runs (plan items Y2 and K2). Used by AgentLoop._execute_one.

Y2  ToolBudget: at most `max_calls_per_tool` calls of the same tool in one turn (default 40; 0 = no limit), and at
    most `max_calls_per_turn` tool calls in total (default 0 = no limit; background jobs have their own budgets in
    lucy/autonomy/budget.py). A refused call says why, so the model can finish with what it has.
Y5  Bulk changes: at most `max_destructive` deletes/moves (file_ops delete/move, delete tools, shell rm/del/move)
    in one turn (default 10); after that Lucy must stop and ask the user before changing more.
K2  NavGuard: browser tools that open pages (MCP browser servers, cua) may not open the SAME page again within one
    turn, and at most `max_navigations` pages per turn (default 15). Small models sometimes loop "open tab, open tab".
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from urllib.parse import urlsplit, urlunsplit

_NAV_NAME = re.compile(r"(navigate|open_?url|goto|go_to|new_?tab|open_?page|open_?tab|visit|browse)", re.I)
_BROWSERISH = re.compile(r"(browser|playwright|puppeteer|chrome|edge|firefox|web_?page|tab)", re.I)
_URL_KEYS = ("url", "href", "link", "address", "page", "target")
_SHELL_DESTRUCTIVE = re.compile(r"(?i)(^|[\s;&|(])(del|erase|rm|rmdir|rd|remove-item|ri|move|mv|move-item|mi)(\s|$)")
_DELETE_TOOLS = {"delete_local_file", "delete_file", "remove_file", "delete_files"}


def destructive(name: str, args: dict) -> bool:
    """Does this call delete or move something?"""
    if not isinstance(args, dict):
        return False
    if name == "file_ops":
        return str(args.get("action", "")).strip().lower() in ("delete", "move")
    if name in _DELETE_TOOLS:
        return True
    if name == "run_shell_command":
        return bool(_SHELL_DESTRUCTIVE.search(str(args.get("command", ""))))
    return False


def _norm_url(u: str) -> str:
    try:
        p = urlsplit(u.strip())
    except ValueError:
        return u.strip().lower()
    if not p.scheme:
        p = urlsplit("https://" + u.strip())
    path = p.path.rstrip("/") or "/"
    return urlunsplit((p.scheme.lower(), (p.hostname or "").lower() + (f":{p.port}" if p.port else ""), path, p.query, ""))


def navigation_url(name: str, args: dict) -> str | None:
    """The page a call opens, if it is a browser navigation; else None."""
    if not isinstance(args, dict):
        return None
    nav = bool(_NAV_NAME.search(name)) or (bool(_BROWSERISH.search(name)) and str(args.get("action", "")).lower()
                                           in ("navigate", "goto", "open", "new_tab", "open_url", "visit"))
    if not nav:
        return None
    for k in _URL_KEYS:
        v = args.get(k)
        if isinstance(v, str) and v.strip():
            return _norm_url(v)
    return None


# Tools that make sense once (or a few times) per reply, whatever the model thinks (2026-12-04: the 12B sent 9
# stickers in one reply after being asked for "a sticker after every response").
PER_TOOL_DEFAULT = {"send_sticker": 1, "avatar_act": 3}


@dataclass
class TurnLimits:
    max_calls_per_tool: int = 40
    max_calls_per_turn: int = 0
    max_navigations: int = 15
    max_destructive: int = 10
    per_tool: dict = field(default_factory=lambda: dict(PER_TOOL_DEFAULT))   # last: callers pass the others by position


@dataclass
class TurnGuard:
    limits: TurnLimits = field(default_factory=TurnLimits)
    counts: dict = field(default_factory=dict)
    total: int = 0
    pages: dict = field(default_factory=dict)            # normalised url -> times asked
    navigations: int = 0
    destructive_calls: int = 0

    def check(self, name: str, args: dict) -> str | None:
        """A refusal message for this call, or None to let it run (and count it)."""
        lim = self.limits
        if lim.max_calls_per_turn and self.total >= lim.max_calls_per_turn:
            return (f"Limit reached: {lim.max_calls_per_turn} tool calls in this turn. Stop calling tools and give the "
                    "user your answer with what you have (say what is left to do).")
        cap = (lim.per_tool or {}).get(name)
        if cap and self.counts.get(name, 0) >= cap:
            once = "once" if cap == 1 else f"{cap} times"
            return (f"Already done: {name} may be used {once} per reply and that is used up. Do not call it again; "
                    "finish your answer.")
        if lim.max_calls_per_tool and self.counts.get(name, 0) >= lim.max_calls_per_tool:
            return (f"Limit reached: {name} was already used {lim.max_calls_per_tool} times in this turn. Use what you "
                    "have, try another approach, or tell the user what is left.")
        if lim.max_destructive and destructive(name, args):
            if self.destructive_calls >= lim.max_destructive:
                return (f"Stop: {lim.max_destructive} deletes/moves already in this turn. Do not change more files now. "
                        "Tell the user what you changed and what is left, and ask them to confirm before you go on.")
            self.destructive_calls += 1
        url = navigation_url(name, args)
        if url is not None:
            if url in self.pages:
                self.pages[url] += 1
                return (f"This page is already open from earlier in this turn ({url}). Do not open it again: read or "
                        "use the tab you have (take a snapshot of it), or go to a different page.")
            if lim.max_navigations and self.navigations >= lim.max_navigations:
                return (f"Limit reached: {lim.max_navigations} pages opened in this turn. Work with the pages you have "
                        "open, or tell the user what you found so far.")
            self.pages[url] = 1
            self.navigations += 1
        self.counts[name] = self.counts.get(name, 0) + 1
        self.total += 1
        return None
