# Themes (plan V5 phase D)

Settings > General > Theme: pick a tile. The look changes at once and is kept in Lucy
(`runtime\data\ui_settings.json`), so the phone and the PC show the same theme. The Memory and Health pages and the
avatar window follow it.

| Theme | What it is |
|---|---|
| **Circuit** (animated) | the look Lucy had before: deep navy, cyan neon circuitry with travelling pulses |
| **Oilslick** (animated) | oil on black water: patches of real oil colours (gold, magenta, blue, teal) in thin bands, slowly drifting over each other; the name shimmers |
| **Glass** | frosted, see-through panels over soft colour light |
| **Soft light** | warm paper, ink-brown text, a terracotta accent, serif headings |
| **Clean minimal dark** | calm graphite, one soft blue accent, no art, no glow |

- The old Light / Dark switch is gone: a saved "Dark" becomes Circuit, "Light" becomes Soft light.
- The animated themes stop moving when Windows / the phone asks for reduced motion (Settings > Accessibility >
  Visual effects > Animation effects off).
- Everything is local: no fonts or pictures from the internet (the page's CSP stays strict).
- How it is built: `ui/chat.css` `:root` is Circuit; `ui/themes.css` gives every other theme the full set of colour
  tokens and its background. A new theme = one more block there plus a tile entry in `chat.js` (THEMES) and
  `ui_settings.THEMES`; `tests/test_themes.py` checks every theme sets every token, the browser test checks contrast.
- **Oilslick's texture** (V6): one seamless 768 px picture inside `themes.css` (`--oil-img`, about 33 kB), made by
  `tools/gen_oil_texture.py` with thin-film physics (the light an oil film reflects, wavelength by wavelength) so the
  colours and bands look like the real thing. Three copies at different sizes drift and turn very slowly; only
  transforms move (no blur, no colour filters), so it costs the graphics card almost nothing. To change the look,
  edit the numbers in the tool, run `python tools\gen_oil_texture.py > oil.txt` and replace the `--oil-img` line.
  Browser SVG filters were tried first: they work in 8 bit and showed visible colour steps.
