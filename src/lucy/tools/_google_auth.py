"""Google API access for the Drive / Docs tools (leading underscore: never treated as a tool module).

How it works
  * ONE-TIME sign-in: run `google_auth.bat` (or `python -m lucy.google_setup`). It opens the browser, you approve, and the
    result is saved encrypted in lucy.secret_store ("google_token"); an old plain runtime/google_token.json is moved in on first use (and deleted once the encrypted copy reads back).
  * Every tool call then loads that token, renews it silently when it has expired, and builds a fresh API client.
    A tool call NEVER opens a browser: it cannot (it runs in a worker thread with a timeout), so when the sign-in is missing
    or revoked it returns a plain message that tells the user exactly what to run.

Every failure comes back as a short "Error: ..." sentence the model can relay (see explain()), never a raw traceback.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any, List, Set, Tuple

from lucy import paths as _paths

# Changing this list means the user must sign in again (a token only covers the scopes it was granted).
SCOPES: List[str] = [
    "https://www.googleapis.com/auth/drive",        # list / search / download / create files
    "https://www.googleapis.com/auth/documents",    # read / create Google Docs
    "https://www.googleapis.com/auth/spreadsheets",   # V8 O
    "https://www.googleapis.com/auth/presentations",
    "https://www.googleapis.com/auth/calendar",
    "https://www.googleapis.com/auth/tasks",
    "https://www.googleapis.com/auth/gmail.modify",   # read, draft, send, trash; no permanent delete
    "https://www.googleapis.com/auth/contacts",
]
CLIENT_SECRET: Path = _paths.ROOT / "google_client_secret.json"
TOKEN_PATH: Path = _paths.RUNTIME / "google_token.json"
HTTP_TIMEOUT_S = 60
SETUP_CMD = "google_auth.bat"        # in the Lucy Core folder; same thing as: python -m lucy.google_setup


class GoogleToolError(Exception):
    """Something the user can act on. The message is already a finished, user-facing sentence."""


# ---------------------------------------------------------------------------------------------- libraries
def install_hint() -> str:
    """The exact command for the interpreter that is running right now (the usual cause of 'No module named googleapiclient'
    is installing into a different Python than the one the server uses)."""
    return f'"{sys.executable}" -m pip install -r "{_paths.ROOT / "requirements.txt"}"'


def need_libs() -> None:
    try:
        import googleapiclient.discovery  # noqa: F401
        import google.oauth2.credentials  # noqa: F401
        import google_auth_oauthlib.flow  # noqa: F401
        import google_auth_httplib2  # noqa: F401
        import httplib2  # noqa: F401
    except ImportError as e:
        raise GoogleToolError(
            f"Error: the Google libraries are not installed in the Python that runs Lucy ({e}). "
            f"Run this in a terminal, then restart Lucy: {install_hint()}  (or just run {SETUP_CMD}, it does this for you)."
        ) from e


# ---------------------------------------------------------------------------------------------- token file
def _not_signed_in() -> str:
    return (f"Error: Lucy is not signed in to Google yet. Ask the user to run {SETUP_CMD} in the Lucy Core folder once "
            "(it opens a browser to approve access); Google tools work right after, no restart needed.")


def _read_token_info() -> dict:
    """G5: the sign-in lives encrypted in lucy.secret_store ("google_token"); an old plain runtime/google_token.json
    is moved in on first use (and deleted once the encrypted copy reads back)."""
    import json
    from lucy import secret_store as _secret_store
    try:
        _secret_store.migrate_file("google_token", TOKEN_PATH)        # a plain file is newer: Lucy never writes one
        raw = _secret_store.get("google_token")
        if raw is None:
            raise FileNotFoundError
        info = json.loads(raw)
    except FileNotFoundError:
        raise GoogleToolError(_not_signed_in()) from None
    except _secret_store.SecretStoreError as e:
        raise GoogleToolError(f"Error: the saved Google sign-in cannot be decrypted ({e}). "
                              f"Ask the user to run {SETUP_CMD} again.") from e
    except (OSError, ValueError) as e:
        raise GoogleToolError(f"Error: the saved Google sign-in ({TOKEN_PATH.name}) is unreadable ({e}). "
                              f"Ask the user to run {SETUP_CMD} again.") from e
    if not isinstance(info, dict):
        raise GoogleToolError(f"Error: the saved Google sign-in is corrupt. Ask the user to run {SETUP_CMD} again.")
    return info


def _save(creds: Any) -> None:
    """G5: encrypted for this Windows account (lucy.secret_store), never a plain file; an old file is removed."""
    from lucy import secret_store as _secret_store
    _secret_store.put("google_token", creds.to_json())
    TOKEN_PATH.unlink(missing_ok=True)


def _client_config() -> dict:
    """The OAuth client (google_client_secret.json from Google Cloud Console). G5: on first use the downloaded file is
    moved into lucy.secret_store and deleted; later sign-ins read it from there."""
    import json
    from lucy import secret_store as _secret_store
    if CLIENT_SECRET.is_file():                                          # a newly downloaded file replaces the old one
        json.loads(CLIENT_SECRET.read_text(encoding="utf-8"))             # refuse to store a broken file
        _secret_store.migrate_file("google_client_secret", CLIENT_SECRET)
    raw = _secret_store.get("google_client_secret")
    if raw is None:
        raise GoogleToolError(
            f"Error: {CLIENT_SECRET} is missing. In Google Cloud Console > APIs & Services > Credentials create an "
            "'OAuth client ID' of type 'Desktop app', download the JSON and save it under that name (Lucy moves it "
            "into encrypted storage on the next sign-in).")
    return json.loads(raw)


def granted_scopes(info: dict) -> Set[str]:
    raw = info.get("scopes") or info.get("scope") or []
    return set(raw.split()) if isinstance(raw, str) else set(raw)


def get_credentials() -> Any:
    """Valid credentials from the saved sign-in, renewed if needed. Never interactive."""
    need_libs()
    from google.auth.exceptions import RefreshError
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials

    info = _read_token_info()
    missing = set(SCOPES) - granted_scopes(info)
    if missing:
        raise GoogleToolError("Error: the saved Google sign-in does not cover everything Lucy needs now "
                              f"({', '.join(sorted(m.rsplit('/', 1)[-1] for m in missing))}). "
                              f"Ask the user to run {SETUP_CMD} again.")
    try:
        creds = Credentials.from_authorized_user_info(info, SCOPES)
    except (ValueError, KeyError) as e:
        raise GoogleToolError(f"Error: the saved Google sign-in is incomplete ({e}). "
                              f"Ask the user to run {SETUP_CMD} again.") from e
    if creds.valid:
        return creds
    if not creds.refresh_token:
        raise GoogleToolError(_not_signed_in())
    try:
        creds.refresh(Request())
    except RefreshError as e:
        raise GoogleToolError(
            "Error: Google no longer accepts the saved sign-in (it was revoked, the password changed, or the Google Cloud app "
            "is still in 'Testing' mode where sign-ins expire after 7 days). "
            f"Ask the user to run {SETUP_CMD} again. Details: {e}") from e
    _save(creds)
    return creds


def service(api: str, version: str) -> Any:
    """A fresh API client (the discovery client is not thread-safe, so tools never share one). 60 s network timeout."""
    creds = get_credentials()
    import google_auth_httplib2
    import httplib2
    from googleapiclient.discovery import build
    http = google_auth_httplib2.AuthorizedHttp(creds, http=httplib2.Http(timeout=HTTP_TIMEOUT_S))
    return build(api, version, http=http, cache_discovery=False)


# ---------------------------------------------------------------------------------------------- one-time sign-in
def authorize(open_browser: bool = True) -> Any:
    """Interactive sign-in (CLI only, never from a tool). Saves the token and returns the credentials."""
    need_libs()
    config = _client_config()
    from google_auth_oauthlib.flow import InstalledAppFlow
    flow = InstalledAppFlow.from_client_config(config, SCOPES)
    creds = flow.run_local_server(port=0, open_browser=open_browser, prompt="consent",
                                  authorization_prompt_message="Opening the browser to sign in to Google. If nothing opens, visit:\n{url}\n",
                                  success_message="Lucy is connected to Google. You can close this tab.")
    _save(creds)
    return creds


def whoami() -> str:
    """The signed-in Google account (also proves the Drive API is enabled and the token works)."""
    drive = service("drive", "v3")
    about = drive.about().get(fields="user(emailAddress,displayName)").execute()
    u = about.get("user", {})
    return u.get("emailAddress") or u.get("displayName") or "(unknown account)"


# ---------------------------------------------------------------------------------------------- errors -> sentences
def _http_info(e: Any) -> Tuple[int, str, Set[str], dict]:
    import json
    status = int(getattr(getattr(e, "resp", None), "status", 0) or 0)
    try:
        err = json.loads(bytes(getattr(e, "content", b"") or b"").decode("utf-8", "replace")).get("error", {})
    except (ValueError, AttributeError, TypeError):
        err = {}
    if not isinstance(err, dict):
        err = {}
    reasons: Set[str] = set()
    for item in list(err.get("errors") or []) + list(err.get("details") or []):
        if isinstance(item, dict) and item.get("reason"):
            reasons.add(str(item["reason"]))
    return status, str(err.get("message") or getattr(e, "reason", "") or ""), reasons, err


def _service_from(err: dict) -> str:
    for d in err.get("details") or []:
        meta = d.get("metadata") if isinstance(d, dict) else None
        if isinstance(meta, dict) and meta.get("service"):
            return str(meta["service"])
    return ""


def explain(e: BaseException) -> str:
    """Turn any exception from a Google call into one actionable 'Error: ...' sentence."""
    if isinstance(e, GoogleToolError):
        return str(e)
    try:
        from googleapiclient.errors import HttpError
    except ImportError:
        HttpError = ()                                            # type: ignore[assignment]  # noqa: N806
    if HttpError and isinstance(e, HttpError):
        status, msg, reasons, err = _http_info(e)
        if reasons & {"accessNotConfigured", "SERVICE_DISABLED"}:
            svc = _service_from(err)
            link = f"https://console.cloud.google.com/apis/library/{svc}" if svc else "https://console.cloud.google.com/apis/library"
            return (f"Error: a Google API is switched off for Lucy's Google Cloud project{f' ({svc})' if svc else ''}. "
                    f"The user must click Enable at {link} (needed: Google Drive API and Google Docs API), wait a minute, then retry.")
        if reasons & {"insufficientPermissions", "ACCESS_TOKEN_SCOPE_INSUFFICIENT", "insufficientScopes"}:
            return f"Error: the saved Google sign-in lacks a permission for this. Ask the user to run {SETUP_CMD} again."
        if reasons & {"exportSizeLimitExceeded"}:
            return "Error: Google refuses to export this file because it is too large (limit about 10 MB for Docs/Sheets/Slides)."
        if reasons & {"fileNotDownloadable", "downloadRestricted", "cannotDownloadFile"}:
            return "Error: the owner of this file has turned off downloading, so Google will not give it to Lucy."
        if reasons & {"rateLimitExceeded", "userRateLimitExceeded", "quotaExceeded", "dailyLimitExceeded"} or status == 429:
            return "Error: Google says too many requests right now. Wait a minute, then try again."
        if status == 401:
            return f"Error: Google rejected the sign-in (HTTP 401). Ask the user to run {SETUP_CMD} again."
        if status == 403:
            return f"Error: Google says no access to that (HTTP 403: {msg or 'forbidden'}). The signed-in account may not have permission to it."
        if status == 404:
            return "Error: Google cannot find that (HTTP 404). The ID is wrong, or the signed-in account cannot see the file."
        return f"Error: Google API problem (HTTP {status}): {msg or type(e).__name__}"
    if isinstance(e, (TimeoutError, ConnectionError, OSError)) and not isinstance(e, (PermissionError, FileNotFoundError)):
        return f"Error: could not reach Google ({type(e).__name__}: {e}). Check the internet connection and try again."
    return f"Error: {type(e).__name__}: {e}"
