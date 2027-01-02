# Google Workspace tools

**How it works** (for Lucy):
- Code: `src/lucy/tools/google_apps.py` (Sheets, Slides, Calendar, Tasks, Gmail, Contacts, Docs edits) and `google_drive.py` (find, read, download, create doc)
- Always ask before trash / delete / clear, overwriting a Drive file, sending mail, sharing, inviting guests (`safety/policy.py` HARD_ACTIONS)
- No permanent delete for Drive or Mail

**Setup** (for Benny):
- In the Google Cloud project, enable Drive, Docs, Sheets, Slides, Calendar, Tasks, Gmail and People APIs
- Run `google_auth.bat` and allow everything
- `google_auth.bat --status` to check
