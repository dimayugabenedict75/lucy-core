# Themes (plan V5 phase D)

Settings > General > Theme: pick a tile. The look changes at once and is kept in Lucy
(`runtime\data\ui_settings.json`), so the phone and the PC show the same theme. The Memory and Health pages and the
avatar window follow it.

| Theme | What it is |
|---|---|
| **Circuit** (animated) | the look Lucy had before: deep navy, cyan neon circuitry with travelling pulses |
| **Oilslick** (animated, V7) | oil on black water, after the concept art: near-black navy with long, soft satin folds; colour (teal, violet, a little gold) only as a faint haze on the fold crests; the folds bend and glide like slow running oil and the colours drift as they go; the coloured buttons are held back (teal, blue, violet) and shift gently; a muted name |
| **Luxury** (animated, V7) | a cut diamond: a symmetrical cut (12 spokes, interlocking rings of dark facets with silver edges) whose centre sits under the logo, so the logo is the centrepiece; light that moves over it like a stone turned in the hand (each facet flashes white with a blue and an orange fringe as the light passes, now and then a broad glare); crystal buttons whose facets each show a different colour as the light slides by; a silver name |
| **Glass** (V7 rework) | clear glass: every pane (sidebar, header, composer, bubbles, chips, dialogs) is frosted and see-through over a bright backdrop of colour spheres, with a white light edge and dark ink; a light theme |
| **Soft light** | warm paper, ink-brown text, a terracotta accent, serif headings |
| **Clean minimal dark** | calm graphite, one soft blue accent, no art, no glow |

- The old Light / Dark switch is gone: a saved "Dark" becomes Circuit, "Light" becomes Soft light.
- The animated themes stop moving when Windows / the phone asks for reduced motion (Settings > Accessibility >
  Visual effects > Animation effects off).
- Everything is local: no fonts or pictures from the internet (the page's CSP stays strict).
- How it is built: `ui/chat.css` `:root` is Circuit; `ui/themes.css` gives every other theme the full set of colour
  tokens and its background. A new theme = one more block there plus a tile entry in `chat.js` (THEMES) and
  `ui_settings.THEMES`; `tests/test_themes.py` checks every theme sets every token, the browser test checks contrast.
- **Luxury** (V7, reworked after a reference image of a symmetrical diamond cut, in the theme's own dark palette):
  `tools/gen_facets.py` makes two small SVGs (fixed seed) that sit in `themes.css`: `--lux-img`, the background (a 12-fold
  cut: 12 spokes and five rings whose points interlock into triangles, like the crown of a brilliant; about 108 flat facets that
  alternate light and dark by ring, up/down and wedge, so it is exactly symmetrical; two mirrored warm glows; each facet
  carries `data-a` / `data-b` = the tilt at which it flashes (the way it faces) and `data-h` = the hue of its fire), and
  `--lux-gem`, a small faceted mask for buttons. The picture is 2400 x 1600, bigger than a window: `LuxGems.place()` in
  `chat.js` puts its centre under the logo (and in the middle of the window when a chat is open), also when reduced motion
  is on. The moving light is a canvas over the picture, drawn by `LuxGems`: it reads the facets back out of `--lux-img` (so
  the glints always sit on real facets), lets two slow virtual tilts drift around, and when a tilt passes the way a facet
  faces a band of light sweeps across it (white core, blue and orange fringes, a four-point glint on the brightest; big
  facets get a narrower, quieter band); every 34 s the whole stone catches a broad glare, and the picture leans a hair with
  the tilt. Only lit visible facets are drawn, at about 30 frames a second, about 1.5 ms a frame measured without a graphics
  card; it stops for other themes, hidden tabs and reduced motion.
  Buttons: behind the label a spectrum (`--lux-fire`) slides, seen only through the facet mask, so each facet of a button
  has its own colour at a given moment; a still copy of the facets adds the cut edges. The red Stop button keeps its red.
  To change the look, edit the numbers in the tool (`M` = how many spokes, `RINGS` = the radii, the brightness table in
  `svg()`), run `python tools\\gen_facets.py > facets.txt` and replace the two lines (`--lux-img`, `--lux-gem`) in `themes.css`;
  `tests/test_themes.py` checks the embedded copies match the tool, that the cut is symmetrical, and runs the real glint code in
  Node to keep the number of lit facets calm (flash width is `SIGMA` at the top of the `LuxGems` block).
- **Oilslick's picture** (V7, after the concept art): one seamless 1280 px tile inside `themes.css` (`--oil-img`, about 47 kB),
  made by `tools/gen_oil_texture.py`. A few long waves (whole numbers of cycles, so it repeats), each bent by smooth noise, are
  the oil's surface; it is lit like satin (a plain cool-grey highlight along each fold so they show in the dark, plus a thin
  crest line), and the colour is thin-film physics (the light a 120-540 nm oil film reflects, wavelength by wavelength), held
  back toward grey and shown only where the light catches a fold, in regions that carry more oil than others. It flows: `OilFlow` in `chat.js` reads the tile through
  a slowly changing flow field every frame (the folds bend and glide like running oil, never a jump), a second, larger copy
  flows the other way and fades in and out (52 s), and the colour is turned a few degrees around grey by an amount that
  changes slowly across the picture and with time, so the hues drift. It draws small (about 320 px wide, stretched by the
  browser) at 15 frames a second and measures itself: on a slow device (a phone) it draws smaller and then less often. Raise
  `SPEED` at the top of the `OilFlow` block for more movement, `AMP` for more bending, `HUE` for more colour drift. With
  reduced motion, or without scripts, the two plain copies of the tile in `themes.css` show instead (drifting only
  slowly, or still). It is as dark as the concept (middle of the stage about 23 / 255). To change the look, edit the numbers at
  the top of the tool (`BASE`, `RELIEF`, `SHEEN`, `CREST`, `HAZE`, `MUTE`, or `SEED` for a different arrangement), run
  `python tools\gen_oil_texture.py > oil.txt` and replace the `--oil-img` line. The coloured buttons use `--send-bg`
  (a loop of four muted colours, checked by a test so it stays muted).
- **Chat bubble**: the bubble you send has its own tokens, `--user-bubble-bg`, `--user-bubble-border`, `--user-bubble-shadow`
  and `--user-bubble-text`, set in every theme (Circuit and Clean minimal keep a blue; Luxury is silver graphite, Oilslick
  muted teal-violet, Soft light terracotta, Glass frosted white with a blue tint). A new theme must set all four.
- **Glass** is built from the same tokens as the others, plus one rule that gives every pane `backdrop-filter: blur(22px)`
  and a bright top edge. The blur only shows because the backdrop (`--bg-page`: a pale gradient and four colour spheres) has
  edges; keep them if you change the colours. Each pane's blur costs a little graphics power; if a phone is slow, lower the
  blur radius in the Glass block.
