"""The themed logo frame (plan V7 C5): a mask that follows the hexagon of assets/logo/lucy_logo.png.

The logo has a thin metal hexagon baked in (gold on the light half, steel on the dark half) and one horn that passes over
it. Each theme draws its own frame in front of the picture, in its own material (neon, oil, silver, glass ...), through
ONE mask: a hexagon-shaped band just wider than the baked rim, with a hole where the horn is, so the horn stays on top
(the horn reaching out of the hexagon is by design). The mask is an SVG, so it is sharp at any size.

    python tools/gen_logo_frame.py > frame.txt      three CSS lines  --logo-frame-mask, --logo-frame-mask-dark, --logo-frame-mask-light
                                                    put them in ui/chat.css (:root) in place of the old ones
    python tools/gen_logo_frame.py js > geo.txt     one JS line  const LOGO_GEO = {...};  for the animated frames
                                                    (Circuit, Luxury): replace the old one in ui/chat.js (LogoFx)
Reads the three logos in assets/logo/ (change a picture, run it again). Needs numpy, Pillow and opencv-python-headless.
"""
from __future__ import annotations

import base64
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOGO = ROOT / "assets" / "logo" / "lucy_logo.png"
BAND = 27                       # width of the frame in picture units (1024 px square); the baked rim is about 18
# the three logos: the whole one (welcome screen), the dark one (4B) and the light one (12B). Each has its own hexagon;
# the box is where a horn may cross the rim (x0, y0, x1, y1), looked for only there
LOGOS = {
    "main": ("lucy_logo.png", (560, 40, 1024, 330)),
    "dark": ("lucy_dark_logo.png", (240, 150, 780, 380)),
    "light": ("lucy_light_logo.png", (0, 0, 0, 0)),
}
HORN_BOX = LOGOS["main"][1]


def fit_hexagon(path: Path = LOGO) -> dict:
    """Find the hexagon of the baked rim: outer vertices and the rim's width, from the picture's transparency."""
    import numpy as np
    from PIL import Image
    a = np.asarray(Image.open(path).convert("RGBA"))[:, :, 3] > 100
    H, W = a.shape
    rows = range(int(H * .42), int(H * .58))
    L = float(np.median([np.where(a[y])[0].min() for y in rows]))             # the rim's outer edge on the left
    R = float(np.median([np.where(a[y])[0].max() for y in rows]))             # ... and on the right
    mid = (rows.start + rows.stop) // 2
    t = 0
    while a[mid, int(L) + t]:
        t += 1                                                                # the rim's width
    xc = (L + R) / 2
    cols = range(int(xc) - 3, int(xc) + 4)
    top = float(np.median([np.where(a[:, x])[0].min() for x in cols]))
    bot = float(np.median([np.where(a[:, x])[0].max() for x in cols]))
    xs = np.arange(int(L) + 30, int(xc) - 60, 4)                              # the upper left slant, below the apex
    ys = np.array([np.where(a[:, x])[0].min() for x in xs])
    m, c = np.polyfit(xs, ys, 1)
    y1 = float(m * L + c)                                                     # where the slant meets the left side
    y2 = bot - (y1 - top)
    outer = [(xc, top), (R, y1), (R, y2), (xc, bot), (L, y2), (L, y1)]
    return {"outer": outer, "rim": float(t), "size": (W, H)}


def inset(poly, d):
    """A convex polygon moved inward by d (each edge shifted, neighbours intersected)."""
    n = len(poly)
    cx = sum(p[0] for p in poly) / n
    cy = sum(p[1] for p in poly) / n
    lines = []
    for i in range(n):
        (x1, y1), (x2, y2) = poly[i], poly[(i + 1) % n]
        dx, dy = x2 - x1, y2 - y1
        ln = (dx * dx + dy * dy) ** 0.5
        nx, ny = -dy / ln, dx / ln
        if nx * (cx - x1) + ny * (cy - y1) < 0:                                # make the normal point inward
            nx, ny = -nx, -ny
        lines.append((x1 + nx * d, y1 + ny * d, dx, dy))
    out = []
    for i in range(n):
        px, py, dx, dy = lines[i - 1]
        qx, qy, ex, ey = lines[i]
        den = dx * ey - dy * ex
        t = ((qx - px) * ey - (qy - py) * ex) / den
        out.append((px + dx * t, py + dy * t))
    return out


def horn_outline(path: Path = LOGO, outer=None, box=None, rim=18.0) -> list[list[tuple[float, float]]]:
    """Outlines of the horn(s): dark, thick shapes in HORN_BOX that reach outside the hexagon."""
    import cv2
    import numpy as np
    from PIL import Image
    im = np.asarray(Image.open(path).convert("RGBA")).astype(np.int32)
    lum = (im[:, :, 0] * 299 + im[:, :, 1] * 587 + im[:, :, 2] * 114) // 1000
    dark = ((lum < 95) & (im[:, :, 3] > 200)).astype(np.uint8)
    x0, y0, x1, y1 = box or HORN_BOX
    if x1 <= x0 or y1 <= y0:
        return []
    box = np.zeros_like(dark)
    box[y0:y1, x0:x1] = 1
    dark *= box
    core = cv2.morphologyEx(dark, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (11, 11)))   # thin rim edges go, the horn stays
    outside = np.zeros_like(dark)
    cv2.fillPoly(outside, [np.array(outer, dtype=np.int32)], 1)
    outside = 1 - outside                                                                      # pixels outside the hexagon
    n, lab = cv2.connectedComponents(core)
    keep = np.zeros_like(core)
    for k in range(1, n):
        comp = lab == k
        if (comp & (outside == 1)).sum() > 200:                                                # it reaches out of the hexagon: a horn
            keep[comp] = 1
    zone = np.zeros_like(dark)                                                                 # only where the frame would be drawn
    cv2.polylines(zone, [np.array(inset(outer, rim / 2), dtype=np.int32)], True, 1, thickness=int(BAND + 6))
    keep = cv2.dilate(keep & zone, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3)))
    cs, _ = cv2.findContours(keep, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    return [[(float(p[0][0]), float(p[0][1])) for p in cv2.approxPolyDP(c, 1.4, True)] for c in cs]


def svg(path: Path = LOGO, box=None) -> str:
    g = fit_hexagon(path)
    centre = inset(g["outer"], g["rim"] / 2)
    horns = horn_outline(path, g["outer"], box, g["rim"])
    hexpts = " ".join(f"{x:.1f},{y:.1f}" for x, y in centre)
    holes = "".join('<path d="M' + " L".join(f"{x:.0f},{y:.0f}" for x, y in h) + ' Z" fill="#000"/>' for h in horns)
    W, H = g["size"]
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}">'
            f'<defs><mask id="m" maskUnits="userSpaceOnUse" x="0" y="0" width="{W}" height="{H}">'
            f'<rect width="{W}" height="{H}" fill="#fff"/>{holes}</mask></defs>'
            f'<polygon points="{hexpts}" fill="none" stroke="#fff" stroke-width="{BAND}" stroke-linejoin="miter" mask="url(#m)"/></svg>')


def geometry() -> dict:
    """What the page script needs to draw its own frames: per logo, the hexagon (outer corners of the painted rim), the rim's
    width, and the outlines of the horn(s) that cross it."""
    import json
    out = {}
    for kind, (name, box) in LOGOS.items():
        path = ROOT / "assets" / "logo" / name
        g = fit_hexagon(path)
        horns = horn_outline(path, g["outer"], box, g["rim"])
        out[kind] = {"outer": [[round(x), round(y)] for x, y in g["outer"]], "rim": round(g["rim"]),
                     "horns": [[[round(x), round(y)] for x, y in h] for h in horns]}
    return out


def js_line() -> str:
    """The line in chat.js (LogoFx): const LOGO_GEO = {...};"""
    import json
    return "    const LOGO_GEO = " + json.dumps(geometry(), separators=(",", ":")) + ";"


def css_lines() -> str:
    """One CSS line per logo: --logo-frame-mask (main), --logo-frame-mask-dark, --logo-frame-mask-light."""
    out = []
    for kind, (name, box) in LOGOS.items():
        token = "--logo-frame-mask" if kind == "main" else f"--logo-frame-mask-{kind}"
        data = base64.b64encode(svg(ROOT / "assets" / "logo" / name, box).encode()).decode()
        out.append(f"    {token}: url(data:image/svg+xml;base64,{data});")
    return "\n".join(out)


if __name__ == "__main__":
    sys.stdout.write((js_line() if sys.argv[1:] == ["js"] else css_lines()) + "\n")
