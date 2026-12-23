# Vendored browser libraries

Served by `GET /vendor/{name}` (allowlist `_VENDOR_FILES` in `src/lucy/server/api.py`).
Kept in the repo so the chat UI works offline and does not run code from a CDN.

| File | Library | Version | License |
|------|---------|---------|---------|
| purify.min.js | DOMPurify (cure53) | 3.4.14 | Apache-2.0 / MPL-2.0 |
| marked.umd.js | marked | 18.0.10 | MIT |
| highlight.js | highlight.js (core + "common" languages + powershell + dos), bundled from the npm package's `lib/` | 11.12.0 | BSD-3-Clause |
| lucy-pcm-tap.js | Lucy's own mic AudioWorklet (was a blob: URL inside chat.js) | - | - |
| qrcode.js | qrcode-generator (Kazuhiko Arase), the `dist/qrcode.js` file; draws the phone address as a QR code in Settings > General > Phone link (V8 B). Loaded only when that block shows an address. | 2.0.4 (2025-08-07) | MIT |

Source map comments were removed. To update: copy the new `dist` file over the old one,
use a release that is at least 14 days old, and run `tests/test_ui_sanitize.py`.
