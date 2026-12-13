"""Luxury theme pictures (plan V7 C5, reworked): a cut-diamond background and a gem mask for buttons.

Two small SVGs, both deterministic (fixed seed), embedded in ui/themes.css:

  --lux-img   the background: a symmetrical cut (12 spokes, interlocking rings of triangles, like the crown of a brilliant),
              calm and dark, with a few soft spectral glows. Its centre is the logo's place (chat.js moves it there). Every <polygon> carries data-a / data-b (the tilt at which that facet catches the
              light) and data-h (the hue of its "fire"). The page script (chat.js, LuxGems) reads those back from the
              CSS value, so this file is the only place the geometry lives and the glints always sit on the facets.
  --lux-gem   a small faceted mask for the crystal buttons: triangles of different strength; a moving spectrum shows
              through it, so each facet of a button shows a different colour as the light passes.

Usage:
    python tools\\gen_facets.py > facets.txt     two lines: replace --lux-img and --lux-gem in ui/themes.css
Needs only the standard library.
"""
from __future__ import annotations

import base64
import math
import random

W, H = 2400, 1600                                           # the picture is bigger than a window: the centre sits under the logo
CX, CY = W / 2, H / 2                                       # (chat.js moves the picture so its centre is the logo's centre)
FIRE = [215, 215, 200, 28, 28, 310, 140, 265, 355, 50]      # hues of a diamond's fire: mostly blue and orange
M = 12                                                      # 12-fold: a star of 12 spokes, every ring of 12 points
RINGS = [0, 150, 340, 590, 900, 1300]                       # radii of the rings of the cut (the picture's corners are inside 1300)


def hexcol(r, g, b):
    return f"#{max(0, min(255, int(r))):02x}{max(0, min(255, int(g))):02x}{max(0, min(255, int(b))):02x}"


def pt(ring: int, k: float):
    """Point k of a ring. Odd rings are turned half a step, so the rings interlock into triangles (like a gem's crown)."""
    ang = (k + 0.5 * (ring % 2)) * 2 * math.pi / M - math.pi / 2
    return CX + RINGS[ring] * math.cos(ang), CY + RINGS[ring] * math.sin(ang), ang


def facets():
    """(ring, up?, k, [three points]) for every triangle. Symmetrical: turn it by 1/12 and it lands on itself."""
    out = []
    for k in range(M):                                       # the centre: a star of M triangles
        out.append((0, True, k, [(CX, CY), pt(1, k)[:2], pt(1, k + 1)[:2]]))
    for i in range(1, len(RINGS) - 1):
        for k in range(M):
            a0, a1, b0 = pt(i, k)[:2], pt(i, k + 1)[:2], pt(i + 1, k)[:2]
            b1 = pt(i + 1, k + 1)[:2]
            if i % 2:                                        # ring i+1 sits between the points of ring i (and the reverse)
                up, down = [a0, a1, pt(i + 1, k + 1)[:2]], [pt(i + 1, k + 1)[:2], pt(i + 1, k)[:2], a0]
            else:
                up, down = [a0, a1, pt(i + 1, k)[:2]], [pt(i + 1, k)[:2], pt(i + 1, k - 1)[:2], a0]
            out.append((i, True, k, up))
            out.append((i, False, k, down))
    return out


# -- the background -------------------------------------------------------------------------------------------------
def svg(seed: int = 21) -> str:
    body = ['<g stroke="#c9d6f0" stroke-linejoin="round">']
    for n, (ring, up, k, tri) in enumerate(facets()):
        cx = sum(x for x, _ in tri) / 3
        cy = sum(y for _, y in tri) / 3
        r = math.hypot(cx - CX, cy - CY)
        ang = math.atan2(cy - CY, cx - CX)
        # symmetric shading: only the ring, up/down and the wedge's parity matter, never the angle
        ring_light = {0: 0.35, 1: 0.6, 2: 1.0, 3: 0.85, 4: 0.55}.get(ring, 0.4)
        flat = 0.22 if up else 0.0
        wedge = 0.0 if k % 2 == 0 else -0.16
        g = 12 + 40 * max(0.04, ring_light * (0.55 + flat * 2 + wedge * 1.4) * (1.0 if up else 0.6))
        fill = hexcol(g * 1.05, g * 1.08, g * 1.28 + 3)
        bright = ring in (1, 2, 3) and up
        s_op = (0.34 if bright else 0.16) * (1.15 - 0.12 * ring)
        pts = " ".join(f"{x:.0f},{y:.0f}" for x, y in tri)
        # the tilt at which this facet flashes: it points the way the facet faces, further out for outer facets
        rho = 0.22 + 0.78 * min(1.0, r / 1150)
        a = max(-1.0, min(1.0, 0.95 * rho * math.cos(ang)))
        b = max(-1.0, min(1.0, 0.95 * rho * math.sin(ang)))
        hue = FIRE[(k * 3 + ring * 5 + (0 if up else 1)) % len(FIRE)]
        extra = ' stroke="#eef3ff" stroke-width="1.5"' if bright else ""
        body.append(f'<polygon points="{pts}" fill="{fill}" stroke-opacity="{s_op:.2f}"{extra} '
                    f'data-a="{a:.2f}" data-b="{b:.2f}" data-h="{hue}"/>')
    body.append('</g>')
    defs = []
    glows = [(-560, 140, 130, "#ffb04a", 0.13), (560, 140, 130, "#ffb04a", 0.13),        # mirrored: warm left and right
             (-330, -250, 100, "#7ab6ff", 0.09), (330, -250, 100, "#7ab6ff", 0.09),
             (0, 380, 120, "#5dffb4", 0.06)]
    for n, (dx, dy, rad, col, op) in enumerate(glows):
        defs.append(f'<radialGradient id="g{n}"><stop offset="0" stop-color="{col}" stop-opacity="{op}"/>'
                    f'<stop offset="1" stop-color="{col}" stop-opacity="0"/></radialGradient>')
        body.append(f'<circle cx="{CX + dx:.0f}" cy="{CY + dy:.0f}" r="{rad}" fill="url(#g{n})"/>')
    defs.append(f'<radialGradient id="vg" gradientUnits="userSpaceOnUse" cx="{CX:.0f}" cy="{CY:.0f}" r="1250">'
                '<stop offset="0.45" stop-color="#000" stop-opacity="0"/><stop offset="1" stop-color="#000" stop-opacity="0.55"/>'
                '</radialGradient>')
    body.append('<rect width="100%" height="100%" fill="url(#vg)"/>')
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" preserveAspectRatio="xMidYMid slice">'
            f'<rect width="100%" height="100%" fill="#0c0e13"/><defs>{"".join(defs)}</defs>{"".join(body)}</svg>')


# -- the button gem mask --------------------------------------------------------------------------------------------
def gem_svg(cols: int = 7, rows: int = 2, seed: int = 5) -> str:
    GW, GH = 240, 60
    rnd = random.Random(seed)
    pts = [[(x * GW / cols + (rnd.uniform(-0.3, 0.3) * GW / cols if 0 < x < cols else 0),
             y * GH / rows + (rnd.uniform(-0.3, 0.3) * GH / rows if 0 < y < rows else 0))
            for x in range(cols + 1)] for y in range(rows + 1)]
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {GW} {GH}" preserveAspectRatio="none">']
    for y in range(rows):
        for x in range(cols):
            q = [pts[y][x], pts[y][x + 1], pts[y + 1][x + 1], pts[y + 1][x]]
            tris = [(q[0], q[1], q[2]), (q[0], q[2], q[3])] if (x + y) % 2 else [(q[0], q[1], q[3]), (q[1], q[2], q[3])]
            for t in tris:
                d = " ".join(f"{px:.1f},{py:.1f}" for px, py in t)
                out.append(f'<polygon points="{d}" fill="#fff" fill-opacity="{rnd.choice([0.10, 0.25, 0.45, 0.7, 1.0]):.2f}" '
                           f'stroke="#fff" stroke-opacity="0.85" stroke-width="0.8" stroke-linejoin="round"/>')
    out.append("</svg>")
    return "".join(out)


def _b64(text: str) -> str:
    return base64.b64encode(text.encode("utf-8")).decode("ascii")


def css_line(text: str | None = None) -> str:
    return f"    --lux-img: url(data:image/svg+xml;base64,{_b64(text or svg())});"


def gem_css_line(text: str | None = None) -> str:
    return f"    --lux-gem: url(data:image/svg+xml;base64,{_b64(text or gem_svg())});"


if __name__ == "__main__":
    print(css_line())
    print(gem_css_line())
