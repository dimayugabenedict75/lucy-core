# Themes (plan V5 phase D)

Settings > General > Theme: pick a tile. The look changes at once and is kept in Lucy
(`runtime\data\ui_settings.json`), so the phone and the PC show the same theme. The Memory and Health pages and the
avatar window follow it.

| Theme | What it is |
|---|---|
| **Circuit** (animated) | the look Lucy had before: deep navy, cyan neon circuitry with travelling pulses |
| **Oilslick** (animated) | oil on black water: slow drifting rainbow sheens (teal, violet, magenta, gold), the name shimmers |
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
