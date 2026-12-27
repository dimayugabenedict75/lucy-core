# Code viewer (plan V8 phase N4)

Every code block in a reply has a small bar: **Copy**, **Download**, **Expand**, and for a web page or a picture also **Code | Preview**.

- **HTML** (a block tagged `html`, or an untagged one that starts with `<!doctype html>` / `<html>`): press **Preview** to see the page and use it.
  It starts only when you press the button. The file name comes from the page's `<title>`.
- **SVG:** Preview shows the picture (an `<img>`, so nothing in it can run).
- **Everything else** (Python, JavaScript, JSON, PowerShell...): a code view with syntax colours. **Download** gives `code.<ext>` for the language
  (`.py`, `.js`, `.ps1`, `.json`, ...), `code.txt` when the language is not known. Any block can be downloaded, previewable or not.
- **Expand** opens a large window (Esc, the x, or a click outside closes it) with the same Code / Preview tabs and Download; on the phone it fills the screen.
- Later (images Lucy makes herself): the same bar can show an image preview; `CodeView.detect` / `fillPreview` in `ui/chat.js` is the place.

## Why a generated page is safe to run
A page Lucy wrote is code from a model that has read web pages and files: it must never run in Lucy's own page, where it could reach your key and your
files. So:
1. The chat posts the page to `POST /api/preview` (needs your sign-in). It is kept **in memory only** (24 pages, one hour, forgotten at restart); nothing goes to disk, the Library or a chat.
2. The frame shows `GET /preview/<unguessable id>` (also needs your sign-in) inside `<iframe sandbox="allow-scripts allow-forms allow-modals">`:
   no same-origin (the page has an opaque origin: no Lucy cookies, storage or pages), no popups, no top navigation, no downloads.
3. The response carries the same sandbox in its `Content-Security-Policy`, plus `connect-src 'none'` (no fetch, XHR or sockets: it can not call Lucy). It CAN still send data out inside the address of a remote image, font or style,
   `frame-src 'none'`, `form-action 'none'`. It may run its own scripts and load https images, fonts, styles and four script CDNs (cdnjs, jsdelivr, unpkg, Tailwind),
   because generated pages do. Two locks (frame + header), so a mistake in one is not enough.
What a previewed page can **not** do: talk to the internet's APIs (a weather widget will show no data), download files, or open other pages. Use **Download** and open the file yourself for that.
