# Task for a Claude Sonnet chat: make Oilslick and Luxury look like the user's pictures

Paste this whole file as the first message, then attach the files listed in "Attach". The user copies files by hand:
answer with the changed files only and a table "file -> where it goes in Lucy_Core\".

## What Lucy is (enough for this task)
A local AI app; the web UI is `ui/chat.html` + `ui/chat.css` (base tokens, the Circuit theme) + `ui/themes.css` (every
other theme). `<html data-theme="...">` picks the theme. The user is on Windows (3440x1440 ultrawide, desktop app =
Electron / WebView2) and a phone (Chrome). Casual tone, short answers, lazy man's terms.

## The goal
1. **Oilslick** (animated): match the user's picture `oilslick_target`: near-black background with SOFT, SILKY,
   flowing iridescent RIBBONS (teal, violet, magenta, a little gold) across the whole background, slowly moving; the
   coloured buttons (Create New Session, Send, Approve, Save) flow with the same colours; teal / violet borders.
   Today's version (see `oilslick_now`) looks like blurry blobs, not ribbons.
2. **Luxury** (animated, new in V7): match `luxury_target`: brilliant-cut diamond, large dark polished facets, crisp
   light edges, sparkles, faint rainbow "fire"; buttons with a CUT-CRYSTAL / chrome bevel (bright silvery rims with
   small sparkle points), the Send button like a faceted gem. Today's version: `luxury_now`. The crystal frame around
   the logo in the picture is optional.

## Rules (the tests and the app depend on them)
- Only `ui/themes.css` (and, if a new layer is needed, the `.fx-oil` / `.fx-lux` markup in `ui/chat.html`). Do not
  rename the existing selectors, tokens, keyframes `oilSheen` / `oilText`, or the theme ids.
- **CSP is strict**: no external URLs, fonts or images. Pictures go inline as `data:` URIs (keep each under ~80 kB).
  Generators: `tools/gen_oil_texture.py` (the oil texture, `--oil-img`) and `tools/gen_facets.py` (the facets SVG,
  `--lux-img`); if you change a picture, change its tool and give the regenerated `--...-img` line.
- **Cheap animation only**: animate `transform` and `opacity` (and `background-position` on buttons as today). No
  `filter: blur()`, no `backdrop-filter` on moving layers, no `hue-rotate`. It runs all day next to a 12B model on the
  same GPU.
- Every animation must stop in the `@media (prefers-reduced-motion: reduce)` block at the end of themes.css (add new
  selectors there).
- Keep text readable: `--text` vs `--bg-deep` contrast >= 7, `--text-muted` >= 4.5, `--on-accent` on `--accent` >= 4.5.
  The background may be lively on the empty start screen; once a chat is open it steps back (today: lower opacity on
  `.chat-stage:not(.is-empty) .fx-...`).
- Every theme block must keep every colour token (see the list in the Oilslick block) and `color-scheme`.
- `ui/themes.css` uses Windows line endings (CRLF): keep them.
- The checks it must pass are in `tests/test_themes.py` (Oilslick: thin-film texture present, `mix-blend-mode: screen`,
  whole background, buttons with `oilSheen` and `background-size: 260% 100%`; Luxury: facets token, keyframes
  `luxSweep`, `luxGlint`, `luxButton`, `luxFire`, crystal buttons, reduced motion). If a check no longer fits the new look,
  change the check too and say why.

## Attach (only these)
- `Lucy_Core\ui\themes.css`
- `Lucy_Core\ui\chat.html` (only for the `.fx-oil` / `.fx-lux` markup and the class names of the buttons)
- `Lucy_Core\tools\gen_oil_texture.py` and `Lucy_Core\tools\gen_facets.py`
- `Lucy_Core\tests\test_themes.py`
- `Lucy_Core\docs\THEMES.md` (update its two table rows when done)
- 4 pictures: the Oilslick and Luxury targets (the ones the user made) and the two current screenshots
  (`theme_oilslick.png`, `theme_luxury.png` from Claude's batch 4)

## After copying the files in (the user)
Restart Lucy, type `powershell`, run `.\lucy.ps1 test`, then look at both themes on the PC and the phone.
