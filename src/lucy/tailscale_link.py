"""Lucy Link (plan V8 phase B): Lucy holds the remote for the Tailscale the user already installed.

Why: browsers only allow the microphone on https (or on the PC itself). `tailscale serve` gives Lucy a real
https address inside the user's tailnet, so the phone mic works. This module only READS Tailscale's state and
switches Serve on and off. It builds no networking of its own (that is the optional phase L).

Hard rules (each has a test in tests/test_tailscale_link.py):
  * Only a fixed list of tailscale commands can run (`_check_args`). Never `funnel` (public internet), never
    `login`, `up`, `set` or `logout`. Nothing the model writes reaches this module: there is no tool for it.
  * Serve is never switched on by itself: only `set_serve(True)`, called by the authenticated Settings button.
  * No Tailscale login key or token is read, stored or shown. `status --json` is parsed here and only this PC's own
    name is kept: no peers, no accounts, no addresses of other devices.
  * Lucy never replaces a Serve setup that is not hers: if something else already uses https :443, the switch-on
    refuses and says so.
  * The https address is never combined with a key or a login. The phone signs in with Lucy's own login as usual.

Environment: LUCY_TAILSCALE = path of the tailscale command (a `.py` file is run with this Python: used by the
tests), or "off" to switch the whole module off (the tests do that by default so they never ask the real Tailscale).
"""
from __future__ import annotations

import json
import ntpath
import os
import re
import shutil
import subprocess
import sys
from typing import Any

STATUS_TIMEOUT = 8.0
SERVE_ON_TIMEOUT = 20.0        # `serve` can wait for the user to allow Serve on the tailnet (a login.tailscale.com link)
SERVE_OFF_TIMEOUT = 10.0
_NO_WINDOW = 0x08000000        # CREATE_NO_WINDOW: no console flash when Lucy runs from the desktop app

_APPROVAL_URL = re.compile(r"https://login\.tailscale\.com/[^\s\"'<>]+")
_LOOPBACK = {"127.0.0.1", "localhost", "[::1]", "::1"}


# ------------------------------------------------------------------------------------------ finding the command
def _windows_candidates(env: dict[str, str]) -> list[str]:
    """Where the Windows installer puts tailscale.exe (built with ntpath so this is testable on any system)."""
    out = []
    for var in ("ProgramFiles", "ProgramW6432", "ProgramFiles(x86)", "LOCALAPPDATA"):
        base = env.get(var)
        if base:
            out.append(ntpath.join(base, "Tailscale", "tailscale.exe"))
    out.append(ntpath.join("C:\\", "Program Files", "Tailscale", "tailscale.exe"))
    seen, uniq = set(), []
    for p in out:
        if p.lower() not in seen:
            seen.add(p.lower())
            uniq.append(p)
    return uniq


def disabled() -> bool:
    return os.environ.get("LUCY_TAILSCALE", "").strip().lower() in ("off", "0", "none", "disabled")


def find_tailscale() -> str | None:
    """The path of the tailscale command, or None. PATH first, then the usual Windows install folders."""
    if disabled():
        return None
    override = os.environ.get("LUCY_TAILSCALE", "").strip()
    if override:
        return override if os.path.isfile(override) else None
    found = shutil.which("tailscale")
    if found:
        return found
    if os.name == "nt":
        for p in _windows_candidates(dict(os.environ)):
            if os.path.isfile(p):
                return p
    return None


# ------------------------------------------------------------------------------------------ running it (guarded)
class _Result:
    def __init__(self, rc: int, out: str = "", err: str = "", timed_out: bool = False):
        self.rc, self.out, self.err, self.timed_out = rc, out, err, timed_out

    @property
    def text(self) -> str:
        return (self.out + "\n" + self.err).strip()


_FIXED = {
    ("status", "--json"),
    ("serve", "status", "--json"),
    ("serve", "status"),
    ("serve", "--https=443", "off"),
    ("serve", "reset"),            # only used by set_serve(False) when the whole Serve setup is Lucy's own
}


def _check_args(args: list[str]) -> None:
    """The ONLY commands this module can run. Anything else (funnel, login, up, set, logout...) is a bug."""
    t = tuple(args)
    if t in _FIXED:
        return
    if len(t) == 3 and t[:2] == ("serve", "--bg") and re.fullmatch(r"\d{1,5}", t[2]) and 1 <= int(t[2]) <= 65535:
        return
    raise ValueError(f"tailscale command not allowed: {args!r}")


def _text(b: Any) -> str:
    if b is None:
        return ""
    if isinstance(b, str):
        return b
    return b.decode("utf-8", errors="replace")


def _run(args: list[str], timeout: float = STATUS_TIMEOUT) -> _Result:
    _check_args(args)
    exe = find_tailscale()
    if exe is None:
        return _Result(-1, "", "tailscale not found")
    cmd = ([sys.executable, exe] if exe.lower().endswith(".py") else [exe]) + list(args)
    kw: dict[str, Any] = {}
    if os.name == "nt":
        kw["creationflags"] = _NO_WINDOW
    try:
        p = subprocess.run(cmd, capture_output=True, timeout=timeout, stdin=subprocess.DEVNULL, check=False, **kw)  # noqa: S603
    except subprocess.TimeoutExpired as e:
        return _Result(-1, _text(e.stdout), _text(e.stderr), timed_out=True)
    except OSError as e:
        return _Result(-1, "", f"{type(e).__name__}: {e}")
    return _Result(p.returncode, _text(p.stdout), _text(p.stderr))


def _clean(text: str, limit: int = 300) -> str:
    """One short plain line for the UI (tailscale's own error text, without control characters)."""
    s = re.sub(r"[\x00-\x1f\x7f]+", " ", text or "")
    s = re.sub(r"\s+", " ", s).strip()
    return s[:limit]


# ------------------------------------------------------------------------------------------ reading the state
def _parse_status(raw: str) -> dict[str, Any]:
    """Keep only what Lucy needs from `status --json`: this PC's own name and a few flags. No peers, no accounts."""
    d = json.loads(raw)
    me = d.get("Self") or {}
    dns = (me.get("DNSName") or "").rstrip(".")
    cert_domains = [c.rstrip(".") for c in (d.get("CertDomains") or []) if isinstance(c, str)]
    caps = me.get("Capabilities") or []
    tailnet = d.get("CurrentTailnet") or {}
    magic = tailnet.get("MagicDNSEnabled")
    if magic is None:
        magic = bool(dns) and bool(d.get("MagicDNSSuffix"))
    return {
        "version": str(d.get("Version") or "").split("-")[0] or None,
        "backend": str(d.get("BackendState") or ""),
        "host": dns or None,
        "magicdns": bool(magic),
        "https_certs": bool(cert_domains) or ("https" in caps),
        "cert_domain": cert_domains[0] if cert_domains else (dns or None),
    }


def _proxy_target(proxy: str) -> tuple[str, int | None]:
    m = re.match(r"^(?:https?\+insecure://|https?://)?(\[[^\]]+\]|[^:/]+)(?::(\d+))?", proxy.strip())
    if not m:
        return "", None
    return m.group(1).lower(), int(m.group(2)) if m.group(2) else None


def _parse_serve_json(raw: str, port: int) -> dict[str, Any]:
    d = json.loads(raw) if raw.strip() else {}
    web = d.get("Web") or {}
    funnel = d.get("AllowFunnel") or {}
    out = {"configured": bool(web or d.get("TCP")), "ours": False, "only_ours": False, "funnel": False,
           "host": None, "https_port": None, "other": False}
    handlers_total, ours_total = 0, 0
    for hostport, site in web.items():
        host, _, hp = hostport.rpartition(":")
        for path, h in ((site or {}).get("Handlers") or {}).items():
            handlers_total += 1
            proxy = (h or {}).get("Proxy") or ""
            thost, tport = _proxy_target(proxy)
            if proxy and thost in _LOOPBACK and tport == port:
                ours_total += 1
                out["ours"] = True
                out["host"] = host
                out["https_port"] = int(hp) if hp.isdigit() else 443
            else:
                out["other"] = True
        if funnel.get(hostport):
            out["funnel"] = True
    if any(bool(v) for v in funnel.values()):
        out["funnel"] = True
    tcp_ports = set((d.get("TCP") or {}).keys())
    out["only_ours"] = bool(out["ours"]) and handlers_total == ours_total == 1 and len(web) == 1 and tcp_ports <= {"443"}
    if out["configured"] and not web:            # raw TCP forwards etc.: not Lucy's
        out["other"] = True
    return out


def _parse_serve_text(text: str, port: int) -> dict[str, Any]:
    """Older Tailscale versions have no `serve status --json`; read the plain text instead."""
    out = {"configured": False, "ours": False, "only_ours": False, "funnel": False, "host": None,
           "https_port": None, "other": False}
    if not text.strip() or "no serve config" in text.lower():
        return out
    out["configured"] = True
    current_host, current_port = None, None
    for line in text.splitlines():
        m = re.match(r"^\s*https?://([^\s/:]+)(?::(\d+))?\s*(?:\((tailnet only|Funnel on)\))?", line, re.I)
        if m:
            current_host = m.group(1)
            current_port = int(m.group(2)) if m.group(2) else 443
            if (m.group(3) or "").lower() == "funnel on":
                out["funnel"] = True
            continue
        m = re.match(r"^\s*\|--\s+\S+\s+proxy\s+(\S+)", line)
        if m:
            thost, tport = _proxy_target(m.group(1))
            if thost in _LOOPBACK and tport == port:
                out["ours"], out["host"], out["https_port"] = True, current_host, current_port
            else:
                out["other"] = True
    if not out["ours"]:
        out["other"] = True
    return out


def _read_serve(port: int) -> dict[str, Any] | None:
    r = _run(["serve", "status", "--json"])
    if r.rc == 0:
        try:
            return _parse_serve_json(r.out, port)
        except (ValueError, AttributeError, TypeError):
            pass
    r = _run(["serve", "status"])
    if r.rc == 0:
        return _parse_serve_text(r.out, port)
    return None


def _address(host: str | None, https_port: int | None) -> str | None:
    if not host:
        return None
    return f"https://{host}" + ("" if https_port in (None, 443) else f":{https_port}")


def get_state(port: int | None = None) -> dict[str, Any]:
    """Everything the Settings page and the doctor need, plus one plain next step. Never raises, changes nothing."""
    if port is None:
        from lucy import ports
        port = ports.CORE
    st: dict[str, Any] = {
        "installed": False, "version": None, "running": None, "signed_in": None, "backend": None,
        "magicdns": None, "https_certs": None, "serve_on": None, "serve_ours": False, "serve_other": False,
        "funnel_on": False, "host": None, "address": None, "port": port,
        "can_serve_on": False, "can_serve_off": False, "next_step": "", "problem": None,
    }
    exe = find_tailscale()
    if exe is None:
        st["problem"] = "disabled" if disabled() else None
        st["next_step"] = ("Install Tailscale on this PC (tailscale.com/download), sign in, then press Refresh. "
                           "The phone needs the Tailscale app too, signed in to the same account.")
        return st
    st["installed"] = True
    r = _run(["status", "--json"])
    if r.rc != 0 and not r.out.strip():
        st["running"] = False
        st["problem"] = _clean(r.text) or "tailscale did not answer"
        st["next_step"] = "Tailscale is installed but not running. Start the Tailscale app on this PC, then press Refresh."
        return st
    try:
        s = _parse_status(r.out)
    except (ValueError, AttributeError, TypeError):
        st["problem"] = "could not read Tailscale's answer"
        st["next_step"] = "Tailscale answered in a way Lucy does not understand. Update Tailscale, then press Refresh."
        return st
    st.update(version=s["version"], backend=s["backend"], host=s["host"], magicdns=s["magicdns"],
              https_certs=s["https_certs"], running=s["backend"] == "Running")
    st["signed_in"] = s["backend"] not in ("NeedsLogin", "NoState", "")
    if s["backend"] in ("NeedsLogin", "NoState", ""):
        st["next_step"] = "Open the Tailscale app on this PC and sign in, then press Refresh."
        return st
    if s["backend"] != "Running":
        st["next_step"] = "Tailscale is switched off. Turn it on in the Tailscale icon next to the clock, then press Refresh."
        return st
    if not s["https_certs"] or not s["magicdns"]:
        missing = " and ".join(n for n, ok in (("MagicDNS", s["magicdns"]), ("HTTPS Certificates", s["https_certs"])) if not ok)
        st["next_step"] = (f"In the Tailscale admin page (login.tailscale.com, DNS) switch on {missing}, "
                           "then press Refresh. Those switches stay with you.")
        return st
    serve = _read_serve(port)
    if serve is None:
        st["problem"] = "could not read the Serve settings"
        st["next_step"] = "Lucy could not read Tailscale's Serve settings. Update Tailscale, then press Refresh."
        return st
    st["serve_on"] = bool(serve["ours"])
    st["serve_ours"] = bool(serve["ours"])
    st["serve_other"] = bool(serve["other"])
    st["funnel_on"] = bool(serve["funnel"])
    st["address"] = _address(serve["host"] if serve["ours"] else s["cert_domain"], serve["https_port"] if serve["ours"] else 443)
    if serve["funnel"]:
        st["next_step"] = ("WARNING: Tailscale Funnel is on, which makes a web address on the PUBLIC internet. Lucy never uses "
                           "Funnel and will not change it. Turn it off in a terminal with: tailscale funnel reset")
        st["can_serve_off"] = bool(serve["ours"])
        return st
    if serve["ours"]:
        st["can_serve_off"] = True
        st["next_step"] = ("Serve is on. Open this address on your phone (bookmark it). The phone needs the Tailscale app, "
                           "signed in to the same account, and you sign in to Lucy there as usual.")
        return st
    if serve["other"]:
        st["next_step"] = ("Tailscale Serve is already used for something else on this PC. Lucy will not replace it. "
                           "If you want Lucy there, change it yourself with: tailscale serve status")
        return st
    st["can_serve_on"] = True
    st["next_step"] = "Press Switch on. Lucy then answers over https inside your tailnet only (not on the public internet)."
    return st


# ------------------------------------------------------------------------------------------ changing Serve
def set_serve(enabled: bool, port: int | None = None) -> dict[str, Any]:
    """Switch Tailscale Serve for Lucy on or off. Returns {"ok", "message", "state"}. Never raises."""
    if port is None:
        from lucy import ports
        port = ports.CORE
    st = get_state(port)
    if not st["installed"] or not st["running"] or not st["https_certs"] or not st["magicdns"]:
        return {"ok": False, "message": st["next_step"], "state": st}
    if enabled:
        if st["funnel_on"]:                                  # never say "all fine" while the public internet is involved
            return {"ok": False, "message": st["next_step"], "state": st}
        if st["serve_ours"]:
            return {"ok": True, "message": "Serve was already on.", "state": st}
        if st["serve_other"]:
            return {"ok": False, "message": st["next_step"], "state": st}
        r = _run(["serve", "--bg", str(port)], timeout=SERVE_ON_TIMEOUT)
        st2 = get_state(port)
        if st2["serve_ours"]:
            return {"ok": True, "message": "Serve is on.", "state": st2}
        url = _APPROVAL_URL.search(r.text)
        if url:
            msg = ("Tailscale needs you to allow Serve on your tailnet once. Open this link, approve it, then press "
                   "Switch on again: " + url.group(0))
        elif r.timed_out:
            msg = "Tailscale did not answer in time. Press Refresh, and Switch on again if Serve is still off."
        else:
            msg = "Tailscale could not switch Serve on: " + (_clean(r.text) or "no reason given")
        return {"ok": False, "message": msg, "state": st2}
    # off
    if not st["serve_ours"]:
        return {"ok": True, "message": "Serve was already off for Lucy.", "state": st}
    r = _run(["serve", "--https=443", "off"], timeout=SERVE_OFF_TIMEOUT)
    st2 = get_state(port)
    if st2["serve_ours"]:
        # Some Tailscale versions word "off" differently. If the whole Serve setup is Lucy's own, `reset` clears
        # exactly that and nothing else; if anything else is in there, Lucy leaves it alone.
        serve = _read_serve(port)
        if serve and serve["only_ours"]:
            r = _run(["serve", "reset"], timeout=SERVE_OFF_TIMEOUT)
            st2 = get_state(port)
    if st2["serve_ours"]:
        return {"ok": False, "message": "Tailscale did not switch Serve off: " + (_clean(r.text) or "no reason given") +
                " You can do it yourself in a terminal with: tailscale serve reset", "state": st2}
    return {"ok": True, "message": "Serve is off.", "state": st2}


def phone_address(port: int | None = None) -> str | None:
    """The https address of Lucy for the phone, only when Serve is on (used by the doctor and the mic hint)."""
    st = get_state(port)
    return st["address"] if st["serve_ours"] else None
