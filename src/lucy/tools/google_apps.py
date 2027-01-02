"""Google Workspace tools that change things, and Sheets, Slides, Calendar, Tasks, Gmail and Contacts (plan V8 O).

One tool per app, with an `action`. What deletes, sends or shares always asks the user (safety/policy.py HARD_ACTIONS).
There is no permanent delete for Drive or Gmail: both go to the trash. Text written by other people (mail, events,
contacts, shared files) is returned framed as untrusted."""
import base64
import datetime as dt
import functools
import logging
import re
from email.message import EmailMessage

from lucy import paths as _paths

from . import _creds
from . import _google_auth as ga
from .google_drive import _ID, _URL_ID, _q

logger = logging.getLogger("lucy.tools.google_apps")
FOLDER = "application/vnd.google-apps.folder"
# formulas that fetch from the internet could carry data out of a sheet without anyone being asked
_NET_FORMULA = re.compile(r"(?i)^\s*[=+].*\b(import(data|xml|html|feed|range)|image|hyperlink)\s*\(", re.S)


class Bad(Exception):
    """A mistake in the arguments: the message goes back to the model."""


def need(args: dict, *names: str):
    missing = [n for n in names if args.get(n) in (None, "", [])]
    if missing:
        raise Bad(f"action '{args.get('action')}' also needs: {', '.join(missing)}")
    return [args[n] for n in names] if len(names) > 1 else args[names[0]]


def file_id(drive, ref: str) -> str:
    """The ID for a file ID, link or EXACT name. Never a partial match: these actions change or remove things."""
    ref = str(ref or "").strip()
    m = _URL_ID.search(ref)
    if m:
        return m.group(1) or m.group(2)
    if _ID.match(ref):
        return ref
    found = drive.files().list(q=f"name = '{_q(ref)}' and trashed = false", pageSize=10,
                               fields="files(id,name,mimeType)").execute().get("files", [])
    if len(found) != 1:
        raise Bad(f"no file is named exactly '{ref}' (use search_drive_files)" if not found else
                  f"{len(found)} files are named '{ref}': use the ID. " + ", ".join(f["id"] for f in found))
    return found[0]["id"]


def local_file(path: str):
    from . import _common
    p = _common.resolve_path(path)
    if p is None or not p.is_file():
        raise Bad(f"no file at '{path}' inside the folders you may use")
    if _paths.RUNTIME.resolve() in p.resolve().parents or p.name.startswith((".env", "client_secret", "google_client_secret")) \
            or p.name in ("google-services.json", "fcm_service_account.json"):
        raise Bad("that file is private (keys, sign-ins, chats): it is never uploaded")
    return p


# ---------------------------------------------------------------------------------------------------------- Drive
def drive_(a, action):
    from googleapiclient.http import MediaFileUpload
    d = ga.service("drive", "v3")
    f = d.files()
    parent = lambda: file_id(d, a["folder_name"]) if a.get("folder_name") else None
    if action == "upload":
        p = local_file(need(a, "path"))
        body = {"name": a.get("name") or p.name, **({"parents": [parent()]} if a.get("folder_name") else {})}
        r = f.create(body=body, media_body=MediaFileUpload(str(p)), fields="id,name,webViewLink").execute()
    elif action == "update":
        fid, path = need(a, "file", "path")
        r = f.update(fileId=file_id(d, fid), media_body=MediaFileUpload(str(local_file(path))),
                     fields="id,name,webViewLink").execute()
    elif action == "make_folder":
        body = {"name": need(a, "name"), "mimeType": FOLDER, **({"parents": [parent()]} if a.get("folder_name") else {})}
        r = f.create(body=body, fields="id,name,webViewLink").execute()
    elif action == "rename":
        fid, name = need(a, "file", "name")
        r = f.update(fileId=file_id(d, fid), body={"name": name}, fields="id,name").execute()
    elif action == "copy":
        r = f.copy(fileId=file_id(d, need(a, "file")), body={"name": a["name"]} if a.get("name") else {},
                   fields="id,name,webViewLink").execute()
    elif action == "move":
        need(a, "file", "folder_name")
        fid = file_id(d, a["file"])
        old = ",".join(f.get(fileId=fid, fields="parents").execute().get("parents", []))
        r = f.update(fileId=fid, addParents=parent(), removeParents=old, fields="id,name").execute()
    elif action in ("trash", "restore"):
        ref = need(a, "file")
        if action == "restore" and not (_ID.match(ref) or _URL_ID.search(ref)):
            raise Bad("restore needs the file ID")
        r = f.update(fileId=file_id(d, ref), body={"trashed": action == "trash"}, fields="id,name").execute()
    elif action == "share":
        fid, email = need(a, "file", "email")
        role = a.get("role") if a.get("role") in ("reader", "commenter", "writer") else "reader"
        r = d.permissions().create(fileId=file_id(d, fid), sendNotificationEmail=True,
                                   body={"type": "user", "role": role, "emailAddress": email}).execute()
        return f"Shared with {email} as {role}."
    else:
        raise Bad("unknown action")
    return f"Done ({action}): {r.get('name', '')} (ID: {r.get('id')}) {r.get('webViewLink', '')}".strip()


# ----------------------------------------------------------------------------------------------------------- Docs
def docs_(a, action):
    doc = file_id(ga.service("drive", "v3"), need(a, "file"))
    if action == "append":
        request = {"insertText": {"endOfSegmentLocation": {}, "text": str(need(a, "text"))}}
    elif action == "replace":
        request = {"replaceAllText": {"containsText": {"text": need(a, "find"), "matchCase": True},
                                      "replaceText": str(a.get("text") or "")}}
    else:
        raise Bad("unknown action")
    r = ga.service("docs", "v1").documents().batchUpdate(documentId=doc, body={"requests": [request]}).execute()
    n = r.get("replies", [{}])[0].get("replaceAllText", {}).get("occurrencesChanged")
    return f"Document updated ({action}{'' if n is None else f', {n} places'})."


# --------------------------------------------------------------------------------------------------------- Sheets
def sheets_(a, action):
    api = ga.service("sheets", "v4").spreadsheets()
    if action == "create":
        r = api.create(body={"properties": {"title": need(a, "title")}}).execute()
        return f"Created spreadsheet (ID: {r['spreadsheetId']}) {r.get('spreadsheetUrl', '')}"
    sid = file_id(ga.service("drive", "v3"), need(a, "file"))
    if action == "tabs":
        r = api.get(spreadsheetId=sid, fields="sheets.properties.title").execute()
        return "Tabs: " + ", ".join(s["properties"]["title"] for s in r.get("sheets", []))
    rng = a.get("range") or "A1:Z200"
    values = api.values()
    if action == "read":
        rows = values.get(spreadsheetId=sid, range=rng).execute().get("values", [])
        return "\n".join("\t".join(str(c) for c in row) for row in rows) or "(empty)"
    if action == "clear":
        values.clear(spreadsheetId=sid, range=need(a, "range"), body={}).execute()
        return f"Cleared {rng}."
    if action not in ("write", "append"):
        raise Bad("unknown action")
    rows = need(a, "rows")
    if not isinstance(rows, list) or not all(isinstance(r, list) for r in rows):
        raise Bad('rows must be a list of lists, e.g. [["Item","Price"],["Rice",50]]')
    if any(isinstance(c, str) and _NET_FORMULA.match(c) for r in rows for c in r):
        raise Bad("formulas that load from the internet (IMPORT..., IMAGE, HYPERLINK) are not allowed")
    call = values.update if action == "write" else values.append
    call(spreadsheetId=sid, range=rng, valueInputOption="USER_ENTERED", body={"values": rows}).execute()
    return f"{len(rows)} rows {'written to' if action == 'write' else 'appended at'} {rng}."


# --------------------------------------------------------------------------------------------------------- Slides
def slides_(a, action):
    api = ga.service("slides", "v1").presentations()
    if action == "create":
        r = api.create(body={"title": need(a, "title")}).execute()
        return f"Created presentation (ID: {r['presentationId']})"
    pid = file_id(ga.service("drive", "v3"), need(a, "file"))
    if action == "read":
        out = []
        for i, page in enumerate(api.get(presentationId=pid).execute().get("slides", []), 1):
            text = "".join(t.get("textRun", {}).get("content", "")
                           for el in page.get("pageElements", [])
                           for t in el.get("shape", {}).get("text", {}).get("textElements", []))
            out.append(f"--- slide {i} (id {page['objectId']})\n{text.strip()}")
        return "\n".join(out) or "(no slides)"
    if action == "add_slide":
        need(a, "title")
        tag = f"l{int(dt.datetime.now().timestamp() * 1000)}"
        requests = [{"createSlide": {"objectId": tag, "slideLayoutReference": {"predefinedLayout": "TITLE_AND_BODY"},
                                     "placeholderIdMappings": [
                                         {"layoutPlaceholder": {"type": "TITLE", "index": 0}, "objectId": tag + "t"},
                                         {"layoutPlaceholder": {"type": "BODY", "index": 0}, "objectId": tag + "b"}]}},
                    {"insertText": {"objectId": tag + "t", "text": a["title"]}}]
        if a.get("text"):
            requests.append({"insertText": {"objectId": tag + "b", "text": str(a["text"])}})
    elif action == "replace":
        requests = [{"replaceAllText": {"containsText": {"text": need(a, "find"), "matchCase": True},
                                        "replaceText": str(a.get("text") or "")}}]
    elif action == "delete_slide":
        requests = [{"deleteObject": {"objectId": need(a, "slide_id")}}]
    else:
        raise Bad("unknown action")
    api.batchUpdate(presentationId=pid, body={"requests": requests}).execute()
    return f"Presentation updated ({action})."


# ------------------------------------------------------------------------------------------------------- Calendar
def when(value: str, zone: str, plus_days: int = 0) -> dict:
    """"2027-01-05" = all day; "2027-01-05 14:30" = a time in the calendar's own time zone."""
    s = str(value).strip().replace("T", " ")
    try:
        if len(s) == 10:
            return {"date": (dt.date.fromisoformat(s) + dt.timedelta(days=plus_days)).isoformat()}
        t = dt.datetime.fromisoformat(s)
    except ValueError:
        raise Bad(f"'{value}' is not a date (YYYY-MM-DD) or date and time (YYYY-MM-DD HH:MM)") from None
    return {"dateTime": t.isoformat(), **({} if t.tzinfo else {"timeZone": zone})}


def calendar_(a, action):
    api = ga.service("calendar", "v3")
    events = api.events()
    zone = lambda: api.settings().get(setting="timezone").execute().get("value", "UTC")
    if action == "list":
        now = dt.datetime.now(dt.timezone.utc)
        start = dt.datetime.fromisoformat(a["start"]).astimezone() if a.get("start") else now
        end = dt.datetime.fromisoformat(a["end"]).astimezone() if a.get("end") else start + dt.timedelta(days=14)
        r = events.list(calendarId="primary", timeMin=start.isoformat(), timeMax=end.isoformat(), singleEvents=True,
                        orderBy="startTime", maxResults=30, **({"q": a["query"]} if a.get("query") else {})).execute()
        return "\n".join(f"{e['start'].get('dateTime') or e['start'].get('date')}  {e.get('summary', '(no title)')}"
                         f"  [{e['id']}]" for e in r.get("items", [])) or "No events in that time."
    if action in ("create", "update"):
        body = {k: a[n] for k, n in (("summary", "title"), ("location", "location"), ("description", "text")) if a.get(n)}
        if action == "create" or a.get("start"):
            need(a, "title") if action == "create" else None
            begin = need(a, "start")
            z = zone()
            body["start"] = when(begin, z)
            if a.get("end"):
                body["end"] = when(a["end"], z, plus_days=1)          # the API's all-day end is the day after
            elif len(str(begin)) == 10:
                body["end"] = when(begin, z, plus_days=1)
            else:
                later = dt.datetime.fromisoformat(body["start"]["dateTime"]) + dt.timedelta(hours=1)
                body["end"] = {**body["start"], "dateTime": later.isoformat()}
        if action == "create":
            r = events.insert(calendarId="primary", body=body).execute()
        else:
            r = events.patch(calendarId="primary", eventId=need(a, "event_id"), body=body, sendUpdates="none").execute()
        return f"Event {action}d: {r.get('summary', '')} [{r.get('id')}] {r.get('htmlLink', '')}"
    if action == "invite":
        eid, email = need(a, "event_id", "email")
        guests = events.get(calendarId="primary", eventId=eid).execute().get("attendees", [])
        events.patch(calendarId="primary", eventId=eid, body={"attendees": guests + [{"email": email}]},
                     sendUpdates="all").execute()
        return f"Invitation sent to {email}."
    if action == "delete":
        events.delete(calendarId="primary", eventId=need(a, "event_id"), sendUpdates="none").execute()
        return "Event deleted."
    raise Bad("unknown action")


# ---------------------------------------------------------------------------------------------------------- Tasks
def tasks_(a, action):
    api = ga.service("tasks", "v1").tasks()
    if action == "list":
        r = api.list(tasklist="@default", showCompleted=False, maxResults=100).execute()
        return "\n".join(f"{t.get('title', '')}  due {t.get('due', '-')[:10]}  [{t['id']}]"
                         for t in r.get("items", [])) or "No open tasks."
    body = {k: a[n] for k, n in (("title", "title"), ("notes", "text")) if a.get(n)}
    if a.get("due"):
        body["due"] = when(str(a["due"])[:10], "UTC")["date"] + "T00:00:00.000Z"
    if action == "add":
        need(a, "title")
        r = api.insert(tasklist="@default", body=body).execute()
    elif action in ("update", "complete"):
        if action == "complete":
            body = {"status": "completed"}
        r = api.patch(tasklist="@default", task=need(a, "task_id"), body=body).execute()
    elif action == "delete":
        api.delete(tasklist="@default", task=need(a, "task_id")).execute()
        return "Task deleted."
    else:
        raise Bad("unknown action")
    return f"Task {action}: {r.get('title', '')} [{r.get('id')}]"


# ---------------------------------------------------------------------------------------------------------- Gmail
def _headers(m):
    return {h["name"].lower(): h["value"] for h in m.get("payload", {}).get("headers", [])}


def _plain(part) -> str:
    if part.get("mimeType") == "text/plain" and part.get("body", {}).get("data"):
        data = part["body"]["data"]
        return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8", "replace")
    return "".join(_plain(p) for p in part.get("parts", []))


def gmail_(a, action):
    msgs = ga.service("gmail", "v1").users()
    m = msgs.messages()
    if action == "search":
        found = m.list(userId="me", q=a.get("query") or "in:inbox", maxResults=10).execute().get("messages", [])
        out = []
        for item in found:
            full = m.get(userId="me", id=item["id"], format="metadata",
                         metadataHeaders=["From", "Subject", "Date"]).execute()
            h = _headers(full)
            out.append(f"[{item['id']}] {h.get('date', '')} | {h.get('from', '')} | {h.get('subject', '(no subject)')}")
        return "\n".join(out) or "No mail matches."
    if action in ("draft", "send"):
        to, subject, text = need(a, "email", "title", "text")
        mail = EmailMessage()
        mail["To"], mail["Subject"] = to, subject
        mail.set_content(str(text))
        raw = base64.urlsafe_b64encode(mail.as_bytes()).decode()
        if action == "draft":
            msgs.drafts().create(userId="me", body={"message": {"raw": raw}}).execute()
            return f"Draft saved for {to}. It has not been sent."
        m.send(userId="me", body={"raw": raw}).execute()
        return f"Sent to {to}."
    mid = need(a, "message_id")
    if action == "read":
        full = m.get(userId="me", id=mid, format="full").execute()
        h = _headers(full)
        return (f"From: {h.get('from')}\nTo: {h.get('to')}\nDate: {h.get('date')}\nSubject: {h.get('subject')}\n\n"
                + (_plain(full.get("payload", {})) or full.get("snippet", ""))[:8000])
    if action == "trash":
        m.trash(userId="me", id=mid).execute()
        return "Moved to the trash."
    change = {"archive": {"removeLabelIds": ["INBOX"]}, "mark_read": {"removeLabelIds": ["UNREAD"]},
              "mark_unread": {"addLabelIds": ["UNREAD"]}}.get(action)
    if not change:
        raise Bad("unknown action")
    m.modify(userId="me", id=mid, body=change).execute()
    return f"Done ({action})."


# ------------------------------------------------------------------------------------------------------- Contacts
_PEOPLE = "names,emailAddresses,phoneNumbers"


def _person(p) -> str:
    first = lambda k, f: (p.get(k) or [{}])[0].get(f, "")
    return (f"{first('names', 'displayName')} | {first('emailAddresses', 'value')} | "
            f"{first('phoneNumbers', 'value')}  [{p.get('resourceName')}]")


def contacts_(a, action):
    api = ga.service("people", "v1").people()
    if action == "search":
        if a.get("query"):
            found = [r["person"] for r in api.searchContacts(query=a["query"], readMask=_PEOPLE, pageSize=20)
                     .execute().get("results", [])]
        else:
            found = api.connections().list(resourceName="people/me", personFields=_PEOPLE, pageSize=100) \
                .execute().get("connections", [])
        return "\n".join(_person(p) for p in found) or "No contacts found."
    body = {}
    if a.get("name"):
        body["names"] = [{"givenName": a["name"]}]
    if a.get("email"):
        body["emailAddresses"] = [{"value": a["email"]}]
    if a.get("phone"):
        body["phoneNumbers"] = [{"value": a["phone"]}]
    if action == "add":
        need(a, "name")
        return "Contact added: " + _person(api.createContact(body=body).execute())
    rid = need(a, "contact_id")
    if action == "update":
        if not body:
            raise Bad("say what to change: name, email or phone")
        old = api.get(resourceName=rid, personFields=_PEOPLE).execute()
        r = api.updateContact(resourceName=rid, updatePersonFields=",".join(body),
                              body={**body, "etag": old.get("etag")}).execute()
        return "Contact updated: " + _person(r)
    if action == "delete":
        api.deleteContact(resourceName=rid).execute()
        return "Contact deleted."
    raise Bad("unknown action")


# ------------------------------------------------------------------------------------------------------ the tools
def _handler(fn, source, reads):
    @functools.wraps(fn)
    def run(args, ctx):
        action = str(args.get("action") or "").strip().lower()
        try:
            out = fn(args, action)
        except Bad as e:
            return f"Error: {e}."
        except ga.GoogleToolError as e:
            return str(e)
        except ValueError as e:
            return f"Error: {e}."
        except Exception as e:                                   # noqa: BLE001 - tools answer, they never crash a turn
            logger.warning("google %s %s failed: %s: %s", source, action, type(e).__name__, e)
            return ga.explain(e)
        return _creds.untrusted(ctx, source, out) if action in reads else out
    return run


def _tool(name, fn, source, actions, reads, description, fields):
    props = {"action": {"type": "string", "enum": actions.split()}}
    for key, text in fields.items():
        props[key] = ({"type": "array", "items": {"type": "array", "items": {}}, "description": text}
                      if key == "rows" else {"type": "string", "description": text})
    return {"schema": {"type": "function", "function": {
        "name": name, "description": description,
        "parameters": {"type": "object", "properties": props, "required": ["action"]}}},
        "handler": _handler(fn, source, set(reads.split())), "tier": "network", "label": "drive"}


_FILE = "File ID, link or exact name"
TOOLS = [
    _tool("google_drive_manage", drive_, "Google Drive",
          "upload update make_folder rename move copy trash restore share", "",
          "Change Google Drive. upload a PC file (path), update a Drive file with a PC file (file, path), make_folder "
          "(name), rename (file, name), move (file, folder_name), copy (file), trash (file), restore (file ID), share "
          "(file, email, role). Use this for deleting: never a script.",
          {"file": _FILE, "path": "A file on this PC", "name": "New name", "folder_name": "Drive folder (name or ID)",
           "email": "Who to share with", "role": "reader, commenter or writer"}),
    _tool("google_docs_edit", docs_, "Google Docs", "append replace", "",
          "Edit a Google Doc: append text at the end, or replace every `find` with `text`. Create with "
          "create_google_doc, read with get_doc_content.",
          {"file": _FILE, "text": "Text to add or to put in place", "find": "Exact text to replace"}),
    _tool("google_sheets", sheets_, "Google Sheets", "create tabs read write append clear", "tabs read",
          "Google Sheets: create (title), tabs, read/clear (file, range), write/append (file, range, rows).",
          {"file": _FILE, "title": "Title of a new spreadsheet", "range": "e.g. Sheet1!A1:D20",
           "rows": "List of rows, each a list of cells"}),
    _tool("google_slides", slides_, "Google Slides", "create read add_slide replace delete_slide", "read",
          "Google Slides: create (title), read, add_slide (file, title, text), replace (file, find, text), "
          "delete_slide (file, slide_id).",
          {"file": _FILE, "title": "Title", "text": "Slide body or replacement", "find": "Exact text to replace",
           "slide_id": "Slide id from read"}),
    _tool("google_calendar", calendar_, "Google Calendar", "list create update invite delete", "list",
          "The user's Google Calendar: list (start, end, query), create (title, start, end, location, text), update "
          "(event_id + changes), invite (event_id, email), delete (event_id). For appointments. Times are "
          "YYYY-MM-DD HH:MM, a date alone is all day.",
          {"title": "Event title", "start": "YYYY-MM-DD or YYYY-MM-DD HH:MM", "end": "Same format",
           "location": "Place", "text": "Description", "query": "Words to look for", "event_id": "From list",
           "email": "Guest to invite"}),
    _tool("google_tasks", tasks_, "Google Tasks", "list add update complete delete", "list",
          "Google Tasks (the user's to-do list): list, add (title, due, text), update, complete or delete (task_id).",
          {"title": "Task", "due": "YYYY-MM-DD", "text": "Notes", "task_id": "From list"}),
    _tool("gmail", gmail_, "Gmail", "search read draft send archive mark_read mark_unread trash", "search read",
          "The user's Gmail: search (query, Gmail search words), read/archive/mark_read/mark_unread/trash "
          "(message_id), draft or send (email, title = subject, text). Prefer draft unless told to send.",
          {"query": "e.g. from:ana is:unread", "message_id": "From search", "email": "Recipient",
           "title": "Subject", "text": "Body"}),
    _tool("google_contacts", contacts_, "Google Contacts", "search add update delete", "search",
          "Google Contacts: search (query, or none to list), add (name, email, phone), update or delete (contact_id).",
          {"query": "Name, mail or number", "contact_id": "people/... from search", "name": "Name",
           "email": "Email", "phone": "Phone number"}),
]
