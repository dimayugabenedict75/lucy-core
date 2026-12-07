"""Pages and sign-in: chat page, panels, static files, vendor libraries and fonts, /login, /logout, signed-in devices.

Moved out of api.py unchanged (plan item C1). api.py imports this module near its end and includes `router`;
shared names are looked up as `_api.<name>` at call time, so tests that patch api.<name> keep working, and
api.py re-exports every route function under its old name. Import lucy.server.api first, never this module alone.
"""
from fastapi import Depends
from fastapi import HTTPException
from fastapi import Request
from fastapi.responses import FileResponse
from fastapi.responses import HTMLResponse
from fastapi.responses import RedirectResponse
from fastapi.responses import Response
from pathlib import Path
import secrets

from fastapi import APIRouter

from lucy.server import api as _api

router = APIRouter()


@router.get("/login")
async def login_page(request: Request, next: str = "/"):
    if _api._browser_session(request):
        return RedirectResponse(_api._pages.safe_next(next), status_code=303)
    nonce = _api._pages.new_nonce()
    return HTMLResponse(_api._pages.login_page(next, days=_api._netguard.session_days()), headers=_api._pages.security_headers(nonce))


@router.post("/login")
async def login_submit(request: Request):
    """Form post from the login page: key + next. Five wrong keys in 10 minutes lock that address out for a while."""
    from urllib.parse import parse_qs
    form = parse_qs((await request.body()).decode("utf-8", "replace"), keep_blank_values=True)
    key = (form.get("key") or [""])[0]
    nxt = _api._pages.safe_next((form.get("next") or ["/"])[0])
    who = _api._client_id(request)
    days = _api._netguard.session_days()
    if _api._login_limiter.blocked(who):
        return HTMLResponse(_api._pages.login_page(nxt, "Too many wrong keys. Wait 10 minutes and try again.", days),
                            status_code=429, headers=_api._pages.security_headers(_api._pages.new_nonce()))
    if not key or not secrets.compare_digest(key.encode(), _api.DEV_API_KEY.encode()):
        _api._login_limiter.fail(who)
        _api.logger.warning(f"login: wrong key from {who}")
        return HTMLResponse(_api._pages.login_page(nxt, "That key is not right.", days),
                            status_code=401, headers=_api._pages.security_headers(_api._pages.new_nonce()))
    _api._login_limiter.reset(who)
    resp = RedirectResponse(nxt, status_code=303, headers=_api._pages.security_headers())
    _api._set_session_cookie(resp, request)
    return resp


@router.get("/logout")
async def logout(request: Request):
    sid = _api._netguard.session_id(_api.DEV_API_KEY, request.cookies.get(_api._netguard.SESSION_COOKIE))
    if sid:
        _api._auth_store.revoke_sid(sid)                  # the cookie stops working even if someone copied it
    resp = RedirectResponse("/login", status_code=303, headers=_api._pages.security_headers())
    resp.delete_cookie(_api._netguard.SESSION_COOKIE, path="/")
    return resp


@router.get("/api/auth/sessions")
async def auth_sessions(request: Request, _ = Depends(_api.verify_api_key)):
    cur = _api._browser_session(request)
    cur_id = _api._netguard.SessionStore.short(cur) if cur else None
    return {"sessions": [{**s, "current": s["id"] == cur_id} for s in _api._auth_store.list()]}


@router.delete("/api/auth/sessions/{short_id}")
async def auth_session_revoke(short_id: str, _ = Depends(_api.verify_api_key)):
    if not _api._auth_store.revoke(short_id):
        raise HTTPException(status_code=404, detail="No such signed-in session")
    return {"status": "signed_out", "id": short_id}


@router.post("/api/auth/sessions/revoke-others")
async def auth_sessions_revoke_others(request: Request, _ = Depends(_api.verify_api_key)):
    """Sign out every other browser. From a script (no cookie) this signs out all browsers."""
    n = _api._auth_store.revoke_all(except_sid=_api._browser_session(request))
    return {"status": "signed_out", "count": n}


@router.get("/")
async def root(request: Request):
    """Serve the chat UI (no API key in the page: the browser is signed in with a cookie)."""
    redirect, new_cookie = _api._page_gate(request)
    if redirect is not None:
        return redirect
    ui_path = _api._paths.UI_DIR / "chat.html"
    html = Path(ui_path).read_text(encoding="utf-8")
    html = html.replace("__SAFE_ROOT_PLACEHOLDER__", _api.SAFE_ROOT.as_posix())
    # Cache-busting: the asset URLs get the file's modification time as ?v=, so
    # an updated chat.js / chat.css is picked up on the next page load without
    # editing the version number by hand.
    html = html.replace("__CSS_VERSION__", _api._asset_version("chat.css"))
    html = html.replace("__THEMES_VERSION__", _api._asset_version("themes.css"))
    html = html.replace("__JS_VERSION__", _api._asset_version("chat.js"))
    html = _api._proactive.inject_client(html)                   # shows what Lucy says first (toast / notification)
    return _api._page_response(request, html, new_cookie)


@router.get("/chat.css")
async def serve_css():
    """Serve the external stylesheet for the chat UI."""
    css_path = _api._paths.UI_DIR / "chat.css"
    css = Path(css_path).read_text(encoding="utf-8")
    return HTMLResponse(content=css, media_type="text/css")


@router.get("/themes.css")
async def serve_themes_css():
    """V5 D: the themes (Oilslick, Glass, Soft light, Clean minimal dark) over chat.css (which is Circuit)."""
    css_path = _api._paths.UI_DIR / "themes.css"
    if not css_path.exists():
        return HTMLResponse(content="", media_type="text/css")
    return HTMLResponse(content=Path(css_path).read_text(encoding="utf-8"), media_type="text/css")


@router.get("/chat.js")
async def serve_js():
    """Serve the external script for the chat UI."""
    js_path = _api._paths.UI_DIR / "chat.js"
    if not js_path.exists():
        raise HTTPException(status_code=404, detail="chat.js not found")
    js = Path(js_path).read_text(encoding="utf-8")
    return HTMLResponse(content=js, media_type="application/javascript")


@router.get("/vendor/fonts/{name}")
async def serve_vendor_font(name: str):
    """Fonts vendored by tools/vendor_fonts.py (F2). fonts.css is an empty stylesheet until that has run."""
    folder = _api._paths.UI_DIR / "vendor" / "fonts"
    if name == "fonts.css":
        css = folder / "fonts.css"
        if css.is_file():
            return FileResponse(css, media_type="text/css", headers={"Cache-Control": "public, max-age=86400"})
        return Response("/* no vendored fonts yet: run python tools/vendor_fonts.py */\n", media_type="text/css")
    if not _api._FONT_NAME_RE.match(name) or not (folder / name).is_file():
        raise HTTPException(status_code=404, detail="Not found")
    return FileResponse(folder / name, media_type="font/woff2", headers={"Cache-Control": "public, max-age=604800"})


@router.get("/vendor/{name}")
async def serve_vendor(name: str):
    """Serve a vendored UI library by exact file name (nothing outside the allowlist)."""
    media_type = _api._VENDOR_FILES.get(name)
    path = _api._paths.UI_DIR / "vendor" / name
    if media_type is None or not path.is_file():
        raise HTTPException(status_code=404, detail="Not found")
    return FileResponse(path, media_type=media_type, headers={"Cache-Control": "public, max-age=86400"})


@router.get("/assets/logo/{name}")
async def serve_logo(name: str):
    """Serve the Lucy logo for the chat UI from Lucy_Core/assets/logo/ (public, like chat.css / chat.js)."""
    logo_dir = (_api._paths.ROOT / "assets" / "logo").resolve()
    path = (logo_dir / name).resolve()
    try:
        path.relative_to(logo_dir)
    except ValueError:
        raise HTTPException(status_code=403, detail="Path outside the logo folder")
    if path.suffix.lower() not in {".png", ".jpg", ".jpeg", ".webp", ".svg"} or not path.is_file():
        raise HTTPException(status_code=404, detail="Logo not found")
    return FileResponse(path)


@router.get("/api/file/{path:path}")
async def serve_file(path: str, _: bool = Depends(_api.verify_api_key)):
    """Serve a file from the safe root for the frontend to download/view."""
    file_path = (_api.SAFE_ROOT / path).resolve()          # an absolute path (D:/...) replaces SAFE_ROOT here
    try:
        file_path.relative_to(_api.SAFE_ROOT)
    except ValueError:
        # Outside SAFE_ROOT: allowed if the safety layer lets Lucy read it (folders.read, not a denied path)
        if _api._safety.get().decide("read_local_file", "read", {"file_path": file_path.as_posix()}, None).level != _api._safety.AUTO:
            raise HTTPException(status_code=403, detail="Path outside allowed root")
    if not file_path.exists() or not file_path.is_file():
        raise HTTPException(status_code=404, detail="File not found")
    return FileResponse(file_path)


@router.get("/health-panel")
async def health_panel(request: Request):
    """Standalone health page (signed in like the chat page)."""
    return _api._panel(request, "health.html")


@router.get("/memory-panel")
async def memory_panel(request: Request):
    """Standalone memory screen: view / edit / archive memories and see why they are recalled."""
    return _api._panel(request, "memory.html")
