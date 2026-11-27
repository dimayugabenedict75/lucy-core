"""Google Drive / Docs actions: the work behind the tools in google_workspace.py.

`Toolset` keeps the method names the tests and `from lucy.tools import Toolset` rely on. Every method returns a string and
never raises: any failure becomes a short "Error: ..." sentence (see _google_auth.explain).

Downloads go to ONE fixed folder (runtime/downloads) under a sanitised file name. The model never chooses the destination,
so a download cannot overwrite or plant files elsewhere; send_file hands the result to the user.
"""
from __future__ import annotations

import functools
import logging
import re

from lucy import paths as _paths

from . import _creds
from . import _google_auth as _ga

logger = logging.getLogger("lucy.core.google")

# <Lucy_Core>/google_client_secret.json: follows the project folder wherever it lives (LUCY_ROOT overrides).
_CLIENT_SECRET = _ga.CLIENT_SECRET

DOWNLOAD_DIR = _paths.RUNTIME / "downloads"
MAX_DOWNLOAD_BYTES = 100 * 1024 * 1024
FOLDER = "application/vnd.google-apps.folder"
SHORTCUT = "application/vnd.google-apps.shortcut"
DOC = "application/vnd.google-apps.document"
_FIELDS = "id,name,mimeType,size,modifiedTime,shortcutDetails"

_EXPORT_MIME = {
    "pdf": "application/pdf", "txt": "text/plain", "html": "text/html", "csv": "text/csv", "png": "image/png",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
}
# Google-native type -> (kind label, default export, allowed exports)
_NATIVE = {
    DOC: ("Doc", "docx", ("docx", "pdf", "txt", "html")),
    "application/vnd.google-apps.spreadsheet": ("Sheet", "xlsx", ("xlsx", "pdf", "csv")),
    "application/vnd.google-apps.presentation": ("Slides", "pptx", ("pptx", "pdf", "txt")),
    "application/vnd.google-apps.drawing": ("Drawing", "png", ("png", "pdf")),
}
_ID = re.compile(r"^[A-Za-z0-9_-]{25,}$")
_URL_ID = re.compile(r"/d/([A-Za-z0-9_-]{20,})|[?&]id=([A-Za-z0-9_-]{20,})")
_RESERVED = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}


def _guard(fn):
    """Methods never raise: any failure becomes one 'Error: ...' sentence for the model."""
    @functools.wraps(fn)
    def run(self, *args, **kwargs):
        try:
            return fn(self, *args, **kwargs)
        except _ga.GoogleToolError as e:
            return str(e)
        except Exception as e:                                   # noqa: BLE001 - tools must answer, not crash the turn
            logger.warning("google tool %s failed: %s: %s", fn.__name__, type(e).__name__, e)
            return _ga.explain(e)
    return run


def _q(s: str) -> str:
    """Escape a value for a Drive query string."""
    return str(s).replace("\\", "\\\\").replace("'", "\\'")


def _kind(mime: str) -> str:
    if mime in _NATIVE:
        return _NATIVE[mime][0]
    if mime == FOLDER:
        return "Folder"
    return (mime.split("/")[-1] or "file").replace("vnd.google-apps.", "")[:24]


def _line(f: dict) -> str:
    when = str(f.get("modifiedTime", ""))[:10]
    return f"{f.get('name', '?')} [{_kind(f.get('mimeType', ''))}] id={f.get('id', '?')}" + (f" modified {when}" if when else "")


def _safe_name(name: str) -> str:
    n = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", str(name or "")).strip(" .")
    stem, dot, ext = n.rpartition(".")
    if not dot:
        stem, ext = n, ""
    if stem.lower() in _RESERVED:
        stem = "_" + stem
    stem = (stem or "drive_file")[:100]
    return stem + ("." + ext[:10] if ext else "")


def _with_ext(name: str, ext: str) -> str:
    return name if name.lower().endswith("." + ext) else f"{name}.{ext}"


def _unique(path):
    if not path.exists():
        return path
    for i in range(2, 1000):
        cand = path.with_name(f"{path.stem} ({i}){path.suffix}")
        if not cand.exists():
            return cand
    raise _ga.GoogleToolError("Error: too many files with this name in the downloads folder.")


def _doc_text(content) -> str:
    """Plain text of a Docs API body: paragraphs, tables (cells joined by ' | ') and the table of contents."""
    out = []
    for el in content or []:
        if "paragraph" in el:
            out.append("".join(pe.get("textRun", {}).get("content", "") for pe in el["paragraph"].get("elements", [])))
        elif "table" in el:
            for row in el["table"].get("tableRows", []):
                cells = [_doc_text(c.get("content")).strip().replace("\n", " ") for c in row.get("tableCells", [])]
                out.append(" | ".join(cells) + "\n")
        elif "tableOfContents" in el:
            out.append(_doc_text(el["tableOfContents"].get("content")))
    return "".join(out)


def _stream(request, fh) -> None:
    """Run a Drive media request into an open file, refusing to grow past MAX_DOWNLOAD_BYTES. (Own function so tests can fake it.)"""
    from googleapiclient.http import MediaIoBaseDownload
    dl = MediaIoBaseDownload(fh, request, chunksize=8 * 1024 * 1024)
    done = False
    while not done:
        _status, done = dl.next_chunk()
        if fh.tell() > MAX_DOWNLOAD_BYTES:
            raise _ga.GoogleToolError(f"Error: that file is larger than {MAX_DOWNLOAD_BYTES // (1024 * 1024)} MB; Lucy will not download it.")


class Toolset:
    # ------------------------------------------------------------------------------------------ lookup helpers
    def _find(self, drive, ref: str, mime: str = ""):
        """(file metadata, other matches) for a name, a file ID or a Drive/Docs URL. Exact name first, then 'contains'."""
        from googleapiclient.errors import HttpError
        ref = (ref or "").strip()
        if not ref:
            raise _ga.GoogleToolError("Error: say which file: a name or a file ID (list_drive_files / search_drive_files show them).")
        m = _URL_ID.search(ref)
        if m:
            ref = m.group(1) or m.group(2)
        if _ID.match(ref):
            try:
                return drive.files().get(fileId=ref, fields=_FIELDS, supportsAllDrives=True).execute(), []
            except HttpError as e:
                if getattr(e.resp, "status", 0) != 404:
                    raise                                         # 404: it was a name that looks like an ID, search by name
        extra = f" and mimeType = '{mime}'" if mime else ""
        common = dict(orderBy="modifiedTime desc", pageSize=10, fields=f"files({_FIELDS})",
                      supportsAllDrives=True, includeItemsFromAllDrives=True)
        files = drive.files().list(q=f"name = '{_q(ref)}' and trashed = false{extra}", **common).execute().get("files", [])
        if not files:
            files = drive.files().list(q=f"name contains '{_q(ref)}' and trashed = false and mimeType != '{FOLDER}'{extra}",
                                       **common).execute().get("files", [])
        if not files:
            what = "Google Doc" if mime == DOC else "file"
            hint = " If it is another kind of file (PDF, Word, ...) use download_drive_file." if mime == DOC else ""
            raise _ga.GoogleToolError(f"Error: no {what} named '{ref}' in Google Drive.{hint} search_drive_files can look for part of a name.")
        return files[0], files[1:]

    # ------------------------------------------------------------------------------------------ tools
    @_guard
    def list_drive_files(self):
        """The 10 most recently changed files in Drive."""
        drive = _ga.service("drive", "v3")
        res = drive.files().list(pageSize=10, q="trashed = false", orderBy="modifiedTime desc",
                                 fields="files(id,name,mimeType,modifiedTime)",
                                 supportsAllDrives=True, includeItemsFromAllDrives=True).execute()
        files = res.get("files", [])
        return "\n".join(_line(f) for f in files) if files else "No files found in your Google Drive."

    @_guard
    def search_drive_files(self, query: str):
        """Files whose name or text contains the query (up to 15)."""
        term = (query or "").strip()
        if not term:
            return "Error: say what to search for (part of a file name or a word inside it)."
        drive = _ga.service("drive", "v3")
        res = drive.files().list(q=f"(name contains '{_q(term)}' or fullText contains '{_q(term)}') and trashed = false",
                                 pageSize=15, orderBy="modifiedTime desc", fields="files(id,name,mimeType,modifiedTime)",
                                 supportsAllDrives=True, includeItemsFromAllDrives=True).execute()
        files = res.get("files", [])
        return "\n".join(_line(f) for f in files) if files else f"No results in Google Drive for '{term}'."

    @_guard
    def download_drive_file(self, file: str, export_as: str = ""):
        """Download one file (by name, ID or URL) into runtime/downloads. Google Docs/Sheets/Slides are exported (docx/xlsx/pptx by default)."""
        drive = _ga.service("drive", "v3")
        meta, others = self._find(drive, file)
        if meta.get("mimeType") == SHORTCUT:
            target = (meta.get("shortcutDetails") or {}).get("targetId")
            if not target:
                return "Error: that is a Drive shortcut with no target Lucy can follow."
            meta = drive.files().get(fileId=target, fields=_FIELDS, supportsAllDrives=True).execute()
        mime, fid, name = meta.get("mimeType", ""), meta["id"], meta.get("name", "drive_file")
        want = (export_as or "").strip().lower().lstrip(".")
        note = ""
        if mime == FOLDER:
            return f"Error: '{name}' is a folder, not a file. list_drive_files / search_drive_files can find files inside it by name."
        if mime in _NATIVE:
            kind, default, allowed = _NATIVE[mime]
            ext = want or default
            if ext not in allowed:
                return f"Error: a Google {kind} can be exported as {', '.join(allowed)} (not '{ext}')."
            request = drive.files().export_media(fileId=fid, mimeType=_EXPORT_MIME[ext])
            fname = _with_ext(name, ext)
        elif mime.startswith("application/vnd.google-apps."):
            return f"Error: '{name}' is a Google {_kind(mime)} and cannot be downloaded as a file."
        else:
            if int(meta.get("size") or 0) > MAX_DOWNLOAD_BYTES:
                return f"Error: '{name}' is larger than {MAX_DOWNLOAD_BYTES // (1024 * 1024)} MB; Lucy will not download it."
            request = drive.files().get_media(fileId=fid, supportsAllDrives=True)
            fname = name
            if want:
                note = " (export_as only applies to Google Docs/Sheets/Slides, ignored)"
        DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)
        dest = _unique(DOWNLOAD_DIR / _safe_name(fname))
        try:
            with open(dest, "wb") as fh:
                _stream(request, fh)
        except BaseException:
            dest.unlink(missing_ok=True)                           # never leave a half file behind
            raise
        size_kb = max(1, dest.stat().st_size // 1024)
        more = f" {len(others)} other file(s) share this name; the most recently changed one was used." if others else ""
        return (f"Downloaded '{name}' ({_kind(mime)}, {size_kb} KB) to {dest.as_posix()}{note}.{more} "
                "It is only on this PC so far: to give it to the user call send_file with exactly that path.")

    @_guard
    def create_google_doc(self, title: str, text: str = ""):
        """New Google Doc (optionally with starting text)."""
        title = (title or "").strip() or "Untitled document"
        docs = _ga.service("docs", "v1")
        doc = docs.documents().create(body={"title": title}).execute()
        doc_id = doc["documentId"]
        if text:
            docs.documents().batchUpdate(documentId=doc_id, body={"requests": [
                {"insertText": {"location": {"index": 1}, "text": str(text)}}]}).execute()
        return f"Created new Google Doc: {doc.get('title', title)} (ID: {doc_id}) https://docs.google.com/document/d/{doc_id}/edit"

    @_guard
    def get_doc_content(self, title: str):
        """Text of a Google Doc, found by title, file ID or URL."""
        drive = _ga.service("drive", "v3")
        meta, others = self._find(drive, title, mime=DOC)
        if meta.get("mimeType") != DOC:
            return (f"Error: '{meta.get('name')}' is a {_kind(meta.get('mimeType', ''))}, not a Google Doc. "
                    "Use download_drive_file to get it as a file.")
        docs = _ga.service("docs", "v1")
        doc = docs.documents().get(documentId=meta["id"]).execute()
        text = _doc_text(doc.get("body", {}).get("content")).strip()
        head = f"[{meta.get('name')}]" + (f" ({len(others)} other doc(s) share this name; the most recently changed one is shown)" if others else "")
        return head + "\n" + (_creds.clip(text, 30000) if text else "(the document is empty)")
