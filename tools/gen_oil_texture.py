"""The Oilslick theme's texture (plan V6 A1): oil on dark water, made with real thin-film physics.

A seamless tile: smooth periodic noise gives the film thickness (dragged into swirls), a second noise decides where
the slicks are (the rest stays black water), and each pixel's colour is the light a 120-540 nm oil film (n = 1.45)
reflects, summed over 400-700 nm with the CIE 1931 colour-matching curves -> sRGB. That is why it shows the real
oil colours (gold, magenta, blue, teal) in narrow bands instead of a rainbow. Browser SVG filters work in 8 bit and
showed steps; a pre-made image is smooth and costs nothing to draw (the page only moves it).

    python tools/gen_oil_texture.py > oil.txt    the CSS line  --oil-img: url(data:image/jpeg;base64,...);
                                                 put it in ui/themes.css in place of the old --oil-img line
Needs numpy and Pillow. Fixed seed: the same picture every time (bytes may differ slightly between library versions).
"""
from __future__ import annotations

import base64
import io
import sys

N = 768
SEED = 11
QUALITY = 78


def texture_jpeg(n: int = N, seed: int = SEED) -> bytes:
    import numpy as np
    from PIL import Image
    N = n
    rng = np.random.default_rng(seed)

    def field(scale, power=3.0):
        """Periodic smooth noise (FFT-filtered white noise, so the tile has no seam), 0..1."""
        k = np.fft.fftfreq(N)[:, None] ** 2 + np.fft.fftfreq(N)[None, :] ** 2
        amp = np.exp(-k * (N / scale) ** 2) / (1e-9 + k) ** (power / 4)
        amp[0, 0] = 0
        f = np.real(np.fft.ifft2(np.fft.fft2(rng.standard_normal((N, N))) * amp))
        return (f - f.min()) / (f.max() - f.min())

    def warp(f, dx, dy, s):
        """f dragged along the flow (dx, dy): the swirls of a liquid. Wraps around, so it stays seamless."""
        y, x = np.mgrid[0:N, 0:N].astype(np.float64)
        xs, ys = (x + (dx - 0.5) * s) % N, (y + (dy - 0.5) * s) % N
        x0, y0 = xs.astype(int), ys.astype(int)
        fx, fy = xs - x0, ys - y0
        x1, y1 = (x0 + 1) % N, (y0 + 1) % N
        return (f[y0, x0] * (1 - fx) * (1 - fy) + f[y0, x1] * fx * (1 - fy)
                + f[y1, x0] * (1 - fx) * fy + f[y1, x1] * fx * fy)

    thick = warp(field(14, 2.2), field(4), field(4), N * 0.3)
    thick = 0.55 * thick + 0.45 * warp(field(16), field(6), field(6), N * 0.15)
    thick = (thick - thick.min()) / (thick.max() - thick.min())
    cover = field(14, 1.8)                                      # where the slicks are; the rest is bare water
    mask = np.clip((cover - np.quantile(cover, 0.55)) / 0.16, 0, 1) ** 1.2

    d = 120 + thick * 420                                       # film thickness in nm (1st and 2nd order colours)
    n_oil = 1.45
    wl = np.linspace(400, 700, 31)

    def g(x, mu, s1, s2):
        return np.where(x < mu, np.exp(-0.5 * ((x - mu) / s1) ** 2), np.exp(-0.5 * ((x - mu) / s2) ** 2))
    # CIE 1931 colour matching, multi-lobe Gaussian fit (Wyman, Sloan, Shirley 2013)
    xb = 1.056 * g(wl, 599.8, 37.9, 31.0) + 0.362 * g(wl, 442.0, 16.0, 26.7) - 0.065 * g(wl, 501.1, 20.4, 26.2)
    yb = 0.821 * g(wl, 568.8, 46.9, 40.5) + 0.286 * g(wl, 530.9, 16.3, 31.1)
    zb = 1.217 * g(wl, 437.0, 11.8, 36.0) + 0.681 * g(wl, 459.0, 26.0, 13.8)
    refl = 0.5 - 0.5 * np.cos(4 * np.pi * n_oil * d[..., None] / wl)    # reflectance per wavelength
    X, Y, Z = (refl @ xb) / yb.sum(), (refl @ yb) / yb.sum(), (refl @ zb) / yb.sum()
    lin = np.clip(np.stack([3.2406 * X - 1.5372 * Y - 0.4986 * Z,
                            -0.9689 * X + 1.8758 * Y + 0.0415 * Z,
                            0.0557 * X - 0.2040 * Y + 1.0570 * Z]), 0, None)
    lin = lin - lin.min(axis=0, keepdims=True) * 0.55           # the film's colour, less of the white sheen
    lin = lin / np.percentile(lin.max(axis=0), 99.5) * 0.8
    srgb = np.where(lin <= 0.0031308, 12.92 * lin, 1.055 * lin ** (1 / 2.4) - 0.055)
    img = np.clip(srgb * mask[None] * 0.95, 0, 1).transpose(1, 2, 0)
    buf = io.BytesIO()
    Image.fromarray((img * 255 + 0.5).astype(np.uint8)).save(
        buf, format="JPEG", quality=QUALITY, optimize=True, progressive=True)
    return buf.getvalue()


def css_line(jpeg: bytes) -> str:
    return "--oil-img: url(data:image/jpeg;base64," + base64.b64encode(jpeg).decode() + ");"


def main(argv: list[str]) -> int:
    print(css_line(texture_jpeg()))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
