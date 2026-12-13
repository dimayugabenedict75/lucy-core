"""The Oilslick theme's picture (plan V7 C5 rework): dark satin folds of oil on black water, after the concept art.

A seamless tile. Smooth periodic noise, dragged into big folds, is the surface of the oil. It is lit like satin (a broad
soft highlight and a thin bright crest along each fold, from one light), and the colour comes from real thin-film
physics: the light a 120-540 nm oil film (n = 1.45) reflects, summed over 400-700 nm with the CIE 1931 colour-matching
curves -> sRGB. The film is thicker in some regions than others, so the colour changes across the picture (teal, violet,
a little gold) and shows only where the light catches a fold: everything else stays dark navy, as in the concept. A pre-made
image is smooth and costs nothing to draw (the page only moves two copies of it slowly).

    python tools/gen_oil_texture.py > oil.txt    the CSS line  --oil-img: url(data:image/jpeg;base64,...);
                                                 put it in ui/themes.css in place of the old --oil-img line
Needs numpy and Pillow. Fixed seed: the same picture every time (bytes may differ slightly between library versions).
"""
from __future__ import annotations

import base64
import io
import sys

N = 1280
SEED = 5
QUALITY = 82

# the look, in a few numbers
BASE = (6, 8, 11)          # dark navy water
RELIEF = 10.0                 # how much the folds show in the dark (brightness levels, +- one standard step)
CREST = 0.48                 # strength of the colour on the fold crests
HAZE = 0.46                  # strength of the broad soft colour next to them
MUTE = 0.62                  # 0 = full thin-film colour, 1 = grey: how much the colour is held back
SHEEN = 26.0                 # the plain cool-grey satin highlight along each fold (brightness levels): shows the folds in the dark


def texture_jpeg(n: int = N, seed: int = SEED) -> bytes:
    import numpy as np
    from PIL import Image
    N = n
    rng = np.random.default_rng(seed)
    kk = np.fft.fftfreq(N)[:, None] ** 2 + np.fft.fftfreq(N)[None, :] ** 2

    def field(cycles, power=2.4):
        """Periodic smooth noise (FFT-filtered white noise, so the tile has no seam), 0..1.
        `cycles` is roughly how many ripples fit across the tile."""
        amp = np.exp(-kk * (N / cycles) ** 2) / (1e-9 + kk) ** (power / 4)
        amp[0, 0] = 0
        f = np.real(np.fft.ifft2(np.fft.fft2(rng.standard_normal((N, N))) * amp))
        return (f - f.min()) / (f.max() - f.min())

    def warp(f, dx, dy, s):
        """f dragged along the flow (dx, dy): the folds of a liquid. Wraps around, so it stays seamless."""
        y, x = np.mgrid[0:N, 0:N].astype(np.float64)
        xs, ys = (x + (dx - 0.5) * s) % N, (y + (dy - 0.5) * s) % N
        x0, y0 = xs.astype(int), ys.astype(int)
        fx, fy = xs - x0, ys - y0
        x1, y1 = (x0 + 1) % N, (y0 + 1) % N
        return (f[y0, x0] * (1 - fx) * (1 - fy) + f[y0, x1] * fx * (1 - fy)
                + f[y1, x0] * (1 - fx) * fy + f[y1, x1] * fx * fy)

    # the surface: a few long waves (whole numbers of cycles per tile, so it repeats), each bent by smooth noise so the
    # folds sweep and slide over each other like satin, not like bumps
    yy, xx = np.mgrid[0:N, 0:N].astype(np.float64) / N
    h = np.zeros((N, N))
    for (kx, ky), amp, bend in (((1, 1), 1.0, 0.26), ((3, 2), 0.5, 0.28), ((2, 3), 0.42, 0.28), ((5, 4), 0.16, 0.34), ((7, 6), 0.06, 0.4)):
        w = field(2.4, 2.2) - 0.5
        h += amp * np.sin(2 * np.pi * (kx * xx + ky * yy + bend * 2 * w) + rng.uniform(0, 2 * np.pi))
    h = (h - h.min()) / (h.max() - h.min())

    gx = (np.roll(h, -1, 1) - np.roll(h, 1, 1)) / 2
    gy = (np.roll(h, -1, 0) - np.roll(h, 1, 0)) / 2
    k = 1.15 / np.sqrt(gx.std() ** 2 + gy.std() ** 2)
    gx, gy = gx * k, gy * k
    nrm = np.sqrt(gx ** 2 + gy ** 2 + 1)
    nx, ny, nz = -gx / nrm, -gy / nrm, 1 / nrm

    light = np.array([-0.55, -0.62, 0.56])
    light /= np.linalg.norm(light)
    diffuse = np.clip(nx * light[0] + ny * light[1] + nz * light[2], 0, 1)
    half = light + np.array([0, 0, 1.0])
    half /= np.linalg.norm(half)
    ndh = np.clip(nx * half[0] + ny * half[1] + nz * half[2], 0, 1)
    broad, crest = ndh ** 9, ndh ** 60
    broad /= np.percentile(broad, 99.5)
    crest /= np.percentile(crest, 99.5)

    # thin film: thickness changes slowly across the picture and a little with the slope
    tint = field(2.2, 2.0)
    d = 140 + 400 * np.clip(0.15 + 0.7 * tint + 0.28 * (gx / 3) + 0.14 * (gy / 3), 0, 1)
    n_oil = 1.45
    wl = np.linspace(400, 700, 31)

    def g(x, mu, s1, s2):
        return np.where(x < mu, np.exp(-0.5 * ((x - mu) / s1) ** 2), np.exp(-0.5 * ((x - mu) / s2) ** 2))
    # CIE 1931 colour matching, multi-lobe Gaussian fit (Wyman, Sloan, Shirley 2013)
    xb = 1.056 * g(wl, 599.8, 37.9, 31.0) + 0.362 * g(wl, 442.0, 16.0, 26.7) - 0.065 * g(wl, 501.1, 20.4, 26.2)
    yb = 0.821 * g(wl, 568.8, 46.9, 40.5) + 0.286 * g(wl, 530.9, 16.3, 31.1)
    zb = 1.217 * g(wl, 437.0, 11.8, 36.0) + 0.681 * g(wl, 459.0, 26.0, 13.8)
    refl = 0.5 - 0.5 * np.cos(4 * np.pi * n_oil * d[..., None] / wl)
    X, Y, Z = (refl @ xb) / yb.sum(), (refl @ yb) / yb.sum(), (refl @ zb) / yb.sum()
    lin = np.clip(np.stack([3.2406 * X - 1.5372 * Y - 0.4986 * Z,
                            -0.9689 * X + 1.8758 * Y + 0.0415 * Z,
                            0.0557 * X - 0.2040 * Y + 1.0570 * Z]), 0, None)
    lin = lin - lin.min(axis=0, keepdims=True) * 0.5
    lin = lin / np.percentile(lin.max(axis=0), 99.0)
    grey = lin.mean(axis=0, keepdims=True)
    film = np.clip(grey + (lin - grey) * (1 - MUTE), 0, 1.2)           # the colour, held back toward grey

    # where the colour may show: some regions of the water carry more oil than others
    cover = field(3.0, 1.8)
    region = np.clip((cover - 0.2) / 0.55, 0, 1) ** 1.2 * 0.7 + 0.3

    light_amt = (HAZE * broad ** 0.7 + CREST * crest) * region
    dd = (diffuse - diffuse.mean()) / diffuse.std()
    base = np.array(BASE, dtype=np.float64)[:, None, None] + np.clip(RELIEF * dd, -BASE[1] + 2, None)[None] \
        * np.array([0.9, 1.0, 1.15])[:, None, None]
    sheen = SHEEN * (broad ** 1.3 * 0.8 + crest * 0.5)
    rgb = base + sheen[None] * np.array([0.8, 0.95, 1.1])[:, None, None] + film * light_amt[None] * 150
    rgb += rng.normal(0, 0.9, rgb.shape)                                # a whisper of noise: no steps in the dark
    img = np.clip(rgb, 0, 255).transpose(1, 2, 0)
    buf = io.BytesIO()
    Image.fromarray((img + 0.5).astype(np.uint8)).save(
        buf, format="JPEG", quality=QUALITY, optimize=True, progressive=True)
    return buf.getvalue()


def css_line(jpeg: bytes) -> str:
    return "--oil-img: url(data:image/jpeg;base64," + base64.b64encode(jpeg).decode() + ");"


def main(argv: list[str]) -> int:
    print(css_line(texture_jpeg()))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
