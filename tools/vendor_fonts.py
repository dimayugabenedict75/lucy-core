"""Download the UI fonts once into ui/vendor/fonts/ (plan item F2), so the page loads nothing from other sites.

    python tools/vendor_fonts.py          (needs internet once; commit ui/vendor/fonts/ afterwards)

Fonts: Orbitron (the LUCY wordmark, headings), Exo 2 (the interface) and the choices of Settings > General > Appearance > Font
(VT323, JetBrains Mono, Space Mono, IBM Plex Sans, Courier Prime), from the pinned
@fontsource packages on jsdelivr. Only the latin and latin-ext subsets, woff2 only. Writes ui/vendor/fonts/fonts.css,
which chat.html loads from /vendor/fonts/fonts.css. Until this has run, the page uses system fonts.
"""
from __future__ import annotations

import re
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "ui" / "vendor" / "fonts"
CDN = "https://cdn.jsdelivr.net/npm"
# V8 N2: the Font setting offers the fonts below (plus the theme's own), so each one is vendored. 5.3.0 is pinned on purpose
# (5.3.1 was under two weeks old when this was written). Weights: regular + bold where the font has it.
PACKAGES = {
    "@fontsource/orbitron@5.3.0": ("400", "500", "600", "700"),
    "@fontsource/exo-2@5.3.0": ("400", "500", "600"),
    "@fontsource/vt323@5.3.0": ("400",),
    "@fontsource/jetbrains-mono@5.3.0": ("400", "700"),
    "@fontsource/space-mono@5.3.0": ("400", "700"),
    "@fontsource/ibm-plex-sans@5.3.0": ("400", "600"),
    "@fontsource/courier-prime@5.3.0": ("400", "700"),
}
SUBSETS = ("latin", "latin-ext")
NAME_RE = re.compile(r"^[a-z0-9-]+\.woff2$")


def parse_faces(css: str) -> list[dict]:
    """@font-face blocks of a fontsource CSS file -> [{subset, block, woff2}] (woff2 = relative file path)."""
    faces = []
    for m in re.finditer(r"/\*\s*([\w-]+)\s*\*/\s*@font-face\s*{([^}]*)}", css):
        label, block = m.group(1), m.group(2)
        url = re.search(r"url\(([^)]+?\.woff2)\)", block)
        if not url:
            continue
        sub = next((s for s in sorted(SUBSETS, key=len, reverse=True) if f"-{s}-" in label), None)
        faces.append({"subset": sub, "block": block.strip(), "woff2": url.group(1).strip("'\"")})
    return faces


def local_face(face: dict) -> str:
    """Rewrite one @font-face so src points at the local woff2 file only."""
    name = face["woff2"].rsplit("/", 1)[-1]
    block = re.sub(r"src:[^;]*;", f"src: url(./{name}) format('woff2');", face["block"])
    return "@font-face {\n  " + "\n  ".join(line.strip() for line in block.splitlines() if line.strip()) + "\n}\n"


def _get(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "lucy-vendor-fonts"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read()


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    css_out = ["/* Vendored by tools/vendor_fonts.py: " + ", ".join(PACKAGES) + " (latin, latin-ext, woff2). OFL-1.1 */\n"]
    for pkg, weights in PACKAGES.items():
        for w in weights:
            css = _get(f"{CDN}/{pkg}/{w}.css").decode("utf-8")
            for face in parse_faces(css):
                if face["subset"] not in SUBSETS:
                    continue
                name = face["woff2"].rsplit("/", 1)[-1]
                if not NAME_RE.match(name):
                    print(f"skipping odd file name {name!r}")
                    continue
                rel = face["woff2"][2:] if face["woff2"].startswith("./") else face["woff2"]
                (OUT / name).write_bytes(_get(f"{CDN}/{pkg}/{rel}"))
                css_out.append(local_face(face))
                print(f"  {name}")
    (OUT / "fonts.css").write_text("\n".join(css_out), encoding="utf-8")
    print(f"Done: {OUT / 'fonts.css'}. Reload the chat page; commit ui/vendor/fonts/.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
