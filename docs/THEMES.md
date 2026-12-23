# Themes (plan V5 phase D)

Settings > General > Theme: pick a tile. The look changes at once and is kept in Lucy
(`runtime\data\ui_settings.json`), so the phone and the PC show the same theme. The Memory and Health pages and the
avatar window follow it.

| Theme | What it is |
|---|---|
| **Circuit** (animated) | the look Lucy had before: deep navy, cyan neon circuitry with travelling pulses |
| **Oilslick** (animated, V7) | oil on black water, after the concept art: near-black navy with long, soft satin folds; colour only as a faint haze on the fold crests; the folds bend and glide like slow running oil; around the logo frame, layers of oil-spill rings (nested uneven bands of thin-film colour, brighter on one side so they read as crescents) move outward; the coloured buttons are held back (teal, blue, violet); a muted name |
| **Luxury** (animated, V7) | a cut diamond: a symmetrical cut (12 spokes, interlocking rings of dark facets with silver edges) whose centre sits under the logo, so the logo is the centrepiece; light that moves over it like a stone turned in the hand (each facet flashes white with a blue and an orange fringe as the light passes, now and then a broad glare); crystal buttons whose facets each show a different colour as the light slides by; a silver name |
| **Glass** (V7 rework) | clear glass: every pane (sidebar, header, composer, bubbles, chips, dialogs) is frosted and see-through over a bright backdrop of colour spheres, with a white light edge and dark ink; a light theme |
| **Soft light** | warm paper, ink-brown text, a terracotta accent, serif headings |
| **Clean minimal dark** | calm graphite, one soft blue accent, no art, no glow |
| **Christmas** (seasonal, animated) | night blue and gold: snow falling in two sizes with a few big crystals, pine garlands with holly and lights in the top corners, a strip of decorated trees, snowmen and gifts above the message box, snow-capped buttons, a red candy-cane New Session button and message box, an ice-crystal logo frame with a Santa hat on the top corner, gold name |
| **New Year** (seasonal, animated) | midnight navy and gold: fireworks launch from the bottom and burst at random places in the chat area every second or two, then fade (fewer while a conversation is open); gold buttons and name; a double gold hexagon with sparkles round the logo |
| **RGB lights** (animated) | RGB light strips: one colour angle turns on the whole page, so every rainbow border runs in step: the chat area is an infinity mirror of nested rectangles that follow its shape, rainbow borders on the controls and the message box, a colour strip sliding along the sidebar edge and under the header, a rainbow hexagon on the logo |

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
- **Logo frame** (V7): the logo has a thin metal hexagon painted into it (gold on the light half, steel on the dark half), and
  the dark Lucy's horns reach out over it, by design. Each theme dresses it differently; the horns are always cut out of the
  frame and stay on top. `tools/gen_logo_frame.py` measures the hexagon and the horns in each picture in `assets/logo/`
  (the whole logo on the welcome screen, the dark 4B and the light 12B in the sidebar) and writes two things: the hexagon masks
  (`--logo-frame-mask`, `-dark`, `-light` in `chat.css`) and the numbers for the drawn frames (`LOGO_GEO` in `chat.js`).
  - **Circuit** (animated): after the old logo: a neon double hexagon with bracketed corners, circuit traces ending in nodes,
    clusters of small hexagons on both sides and four-point sparkles top and bottom; light runs round the outline, nodes blink,
    hexagons pulse, sparkles twinkle.
  - **Luxury** (animated): the bezel of a hexagon-cut gemstone: two rows of facets (36), lit from the top left; the facets flash
    white one after another, each with a flash of its own fire colour just before, so the light runs round the stone; corner sparkles.
  - **Oilslick** (animated): oil-spill rings around the hexagon (`OilRings` in `chat.js`): nested, uneven bands of thin-film colour
    in the order of a real spill (violet, blue, green, yellow, orange, magenta, again, fading to grey-brown at the edge); near the
    frame they follow the hexagon, further out they round into a circle; each band is brighter on one side that turns slowly, so
    the bands read as crescents; they wobble and move outward as new ones appear at the frame. A small radius; a still picture
    with reduced motion. The thin iridescent frame stays on the hexagon.
  - **Christmas** (seasonal): an ice-crystal hexagon with snowflake arms at five corners and a Santa hat on the sixth (the top).
  - **New Year** (seasonal): a double gold hexagon (a bold band over the painted rim, a thin line outside) with sparkles, and
    a light that runs round the gold band.
  - **RGB lights**: the rainbow itself, through the plain frame mask; it turns with the page's colour angle.
  - **Glass, Soft light, Clean minimal**: a still frame in the theme's material (`--logo-frame`: pale blue rim, terracotta,
    graphite) through the mask.
  Circuit and Luxury are drawn as SVG by `LogoFx` in `chat.js` (one drawing per logo, the CSS shows the one for the theme and
  animates it; small details are hidden in the sidebar); the others use the plain mask. A new theme must set `--logo-frame`.
  The sidebar logo follows the loaded model (4B dark, 12B light): `chat.js` tags which picture is showing (`data-logo`), redraws
  the frame for it and enlarges the dark and light pictures, whose hexagon fills only about half of their canvas. The small
  model button in the composer shows the face cropped, with the painted rim. If you change a logo picture, run
  `python tools\\gen_logo_frame.py > frame.txt` and `python tools\\gen_logo_frame.py js > geo.txt`, replace the three
  `--logo-frame-mask` lines in `chat.css` and the `LOGO_GEO` line in `chat.js`; `tests/test_themes.py` checks both match the pictures.
- **Changing a logo file**: the browser keeps pictures for days, so every logo address ends in `?v=<number>` (in `chat.html`
  and `modelLogo()` in `chat.js`); change the number whenever a file in `assets/logo` changes. A test keeps them all in step.
- **App icon**: `assets/logo/lucy_logo.ico` is made from `lucy_logo.png` (cropped to the art, square, sizes 16 to 256).
- **Seasonal themes and RGB** (V7): their scenery is drawn by `SeasonFx` in `chat.js` (snow and fireworks on a canvas, the
  Christmas strip and garlands as SVG built from a fixed seed) and styled in `themes.css`; the five layer containers
  (`fx-snow`, `fx-fire`, `fx-village`, `fx-garland`, `fx-rgb`) are in `chat.html` inside the chat stage. All of it stops for hidden
  tabs and reduced motion (the village and garlands then stay still). The village is trees, snowmen and gifts only (no houses);
  to change it edit `village()` (positions are the lists in it). The fireworks rate is the `next = t + ...` line in `fireScene`.
  The RGB mirror is nine nested rectangles (`.fx-rgb span`), each the chat area shrunk by the same share on every side, so it
  follows the chat area's shape. **A new theme must also be added to `THEMES` in `src/lucy/ui_settings.py`** (the server keeps
  the choice there and rejects names it does not know), and its colours to `health.html` and `memory.html`.

