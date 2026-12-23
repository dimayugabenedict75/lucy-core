Fonts for the chat UI, all SIL Open Font License 1.1 (the licence text of each is in LICENSE-<font>.txt).
Orbitron and Exo 2 are the interface fonts of the themes; VT323, JetBrains Mono, Space Mono, IBM Plex Sans and Courier Prime
are the choices of Settings > General > Appearance > Font (V8 N2). Source: @fontsource packages, version 5.3.0 pinned.
Filled by `python tools/vendor_fonts.py` (needs internet once). Served by `GET /vendor/fonts/{name}`.
Only the latin and latin-ext subsets, woff2 only. To add a font: add it to PACKAGES in the tool, run it, add its LICENSE file here.
