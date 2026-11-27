"""Google Drive / Docs tools. The work is done by google_drive.Toolset; sign-in and API clients live in _google_auth.py.

First use needs the one-time sign-in: google_auth.bat (see _google_auth.py). Until then every tool answers with that instruction.
list_drive_files and get_doc_content are framed as untrusted by the safety config; the two newer tools that return text other
people wrote (file names) are framed here, because that list is a sealed file.
"""
from . import _creds


def _toolset():
    from .google_drive import Toolset
    return Toolset()


def _list_drive_files(args, ctx):
    return _toolset().list_drive_files()


def _search_drive_files(args, ctx):
    out = _toolset().search_drive_files(args.get("query") or args.get("q") or args.get("title") or "")
    return _creds.untrusted(ctx, "Google Drive", out)


def _download_drive_file(args, ctx):
    ref = args.get("file") or args.get("file_id") or args.get("name") or args.get("title") or ""
    return _toolset().download_drive_file(ref, args.get("export_as") or "")


def _create_google_doc(args, ctx):
    title, text = args.get("title", ""), args.get("text") or ""
    ts = _toolset()
    return ts.create_google_doc(title, text) if text else ts.create_google_doc(title)


def _get_doc_content(args, ctx):
    return _toolset().get_doc_content(args.get("title", ""))


_TITLE = lambda text: {"type": "object", "properties": {"title": {"type": "string", "description": text}},
                       "required": ["title"]}

TOOLS = [
    {
        "schema": {"type": "function", "function": {
            "name": "list_drive_files",
            "description": "List the 10 most recently changed files in your Google Drive (name, type, ID).",
            "parameters": {"type": "object", "properties": {}, "required": []}}},
        "handler": _list_drive_files, "tier": "network", "label": "drive",
    },
    {
        "schema": {"type": "function", "function": {
            "name": "search_drive_files",
            "description": "Find files in Google Drive by part of the name or a word inside the file. Returns name, type and ID.",
            "parameters": {"type": "object", "properties": {
                "query": {"type": "string", "description": "Part of the file name, or a word inside the file"}},
                "required": ["query"]}}},
        "handler": _search_drive_files, "tier": "network", "label": "drive",
    },
    {
        "schema": {"type": "function", "function": {
            "name": "download_drive_file",
            "description": ("Download a file from Google Drive to this PC. Google Docs/Sheets/Slides are exported as Word/Excel/PowerPoint. "
                            "Returns the saved path; call send_file with that path to give it to the user."),
            "parameters": {"type": "object", "properties": {
                "file": {"type": "string", "description": "File name, file ID, or Google Drive link"},
                "export_as": {"type": "string", "description": "Only for Google Docs/Sheets/Slides: pdf, docx, txt, xlsx, csv, pptx (optional)"}},
                "required": ["file"]}}},
        "handler": _download_drive_file, "tier": "network", "label": "drive",
    },
    {
        "schema": {"type": "function", "function": {
            "name": "create_google_doc",
            "description": "Create a new Google Doc with the given title (and optional starting text). Returns its name, ID and link.",
            "parameters": {"type": "object", "properties": {
                "title": {"type": "string", "description": "The title for the new Google Doc"},
                "text": {"type": "string", "description": "Text to put in the document (optional)"}},
                "required": ["title"]}}},
        "handler": _create_google_doc, "tier": "network", "label": "docs",
    },
    {
        "schema": {"type": "function", "function": {
            "name": "get_doc_content",
            "description": "Read the text of a Google Doc, found by its title, file ID or link.",
            "parameters": _TITLE("The title (or file ID / link) of the Google Doc to read")}},
        "handler": _get_doc_content, "tier": "network", "label": "docs",
    },
]
