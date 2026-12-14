"""An independent model of the a2 sensor over a laminated sheet, written from the task's description
and the logged profiles, not from tests/a2_sheet.py.

Physical model: a level is clip(spot * (P * gain(x,y) * R(x,y) + offset(x,y)) + noise), where the
spot is a 2D kernel (core Gaussian + optional halo), R the printed reflectance (paper 1.0, black ink
r_ink), gain and offset arbitrary fields (steps, bumps, slopes) applied BEFORE the spot (light
reflected under the spot is integrated), clipping AFTER the spot (the ADC), noise per read, head
position jitter per read. Everything is in page mm; the sheet lies on the mat at (X0, Y0) turned
theta degrees (clockwise on the mat, y down).

Rasters: each mark's neighbourhood is rasterised in page mm at RES and blurred with FFTs; a reading
outside every window is the unblurred field at that point.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass, field
from typing import Callable

import numpy as np

RES = 0.025
HALF = 15.0  # mm half-size of a window round each mark corner
CLIP = 616

Fn = Callable[[np.ndarray, np.ndarray], np.ndarray]  # page X, Y arrays -> array


def const(v: float) -> Fn:
    return lambda X, Y: np.full_like(X, v, dtype=float)


@dataclass
class Geometry:
    page_w: float
    page_h: float
    inset: float
    top: float
    width: float
    height: float
    length: float
    thickness: float = 1.0


BOX_G = Geometry(297, 210, 5, 5, 287, 200, 9.4)
G3X3 = Geometry(210, 297, 3.5, 9.0, 203, 279, 6.0)
CARDS_3X3 = [(9.2287 + c * 64.262, 15.24 + r * 89.2387) for c in range(3) for r in range(3)]


def corners(g: Geometry):
    return {
        "top-left": (g.inset, g.top),
        "top-right": (g.inset + g.width, g.top),
        "bottom-left": (g.inset, g.top + g.height),
    }


@dataclass
class Sheet:
    g: Geometry
    X0: float = 8.0  # mat mm of the paper's top-left corner
    Y0: float = 4.0
    theta: float = 0.0  # degrees
    shear: float = 0.2  # degrees the machine's axes are off square (a right fit's off_square)
    stretch: tuple[float, float] = (0.0, 0.0013)  # machine mm per page mm - 1, across and down
    P: float = 580.0  # paper level at gain 1
    r_ink: float = 0.12  # black ink's reflectance
    faint: dict = field(default_factory=dict)  # mark -> ink reflectance (e.g. 0.6) ; or (mark, part)
    spread: float = 0.06  # mm the print runs past each edge
    sigma: dict | float = 0.25  # core Gaussian sigma, or per mark
    halo: tuple[float, float] = (0.0, 1.0)  # (weight, sigma)
    gain: Fn = field(default_factory=lambda: const(1.0))
    offset: Fn = field(default_factory=lambda: const(0.0))
    pouch: str = "band"  # band | border | none
    pouch_margin: float = 4.0  # mm of pouch past the paper (band = mat through film; border = sealed)
    band_R: float = 0.24
    border_R: float = 1.25
    edge_line: tuple[float, float] = (1.0, 0.3)  # border case: dark line width and R at the paper edge
    mat_R: float = 0.22
    art: list = field(default_factory=list)  # (x0,y0,x1,y1,R) rectangles, page mm, painted in order
    extra: list = field(default_factory=list)  # extra (x0,y0,x1,y1,R) painted after marks (e.g. a blot)
    erase: list = field(default_factory=list)  # rectangles of mark that didn't print (R -> paper)
    noise: float = 2.5
    jitter: float = 0.02
    none_prob: float = 0.0
    seed: int = 0
    reach_left: float = 1.7  # mat x below which the sensor can't go
    marks_on: bool = True

    def __post_init__(self):
        self.rng = random.Random(self.seed)
        self.t = math.radians(self.theta)
        self.c, self.s = math.cos(self.t), math.sin(self.t)
        phi = -math.radians(self.shear)
        ax, ay = (self.c * (1 + self.stretch[0]), self.s * (1 + self.stretch[0]))
        dx, dy = (-math.sin(self.t + phi) * (1 + self.stretch[1]), math.cos(self.t + phi) * (1 + self.stretch[1]))
        self.A = (ax, dx, ay, dy)  # mat = A @ page + T
        det = ax * dy - dx * ay
        self.Ai = (dy / det, -dx / det, -ay / det, ax / det)
        self.windows = {}
        self.reads = 0
        self.log: list = []
        for name, (cx, cy) in corners(self.g).items():
            self.windows[name] = self._raster(name, cx, cy)

    # page <-> mat
    def mat(self, x: float, y: float) -> tuple[float, float]:
        a, b, c, d = self.A
        return self.X0 + a * x + b * y, self.Y0 + c * x + d * y

    def page(self, mx: float, my: float) -> tuple[float, float]:
        a, b, c, d = self.Ai
        u, v = mx - self.X0, my - self.Y0
        return a * u + b * v, c * u + d * v

    def mark_rects(self):
        g, e = self.g, self.spread
        t = g.thickness / 2
        x0, y0 = g.inset, g.top
        out = [("top-left", "square", (x0 - e, y0 - e, x0 + 5 + e, y0 + 5 + e))]
        for name, (i, j), (sx, sy) in (("top-right", (1, 0), (-1, 1)), ("bottom-left", (0, 1), (1, -1))):
            cx, cy = g.inset + i * g.width, g.top + j * g.height
            ey = cy + sy * (g.length + e)
            out.append((name, "upright", (cx - t - e, min(cy - t - e, ey), cx + t + e, max(cy + t + e, ey))))
            ex = cx + sx * (g.length + e)
            out.append((name, "level", (min(cx - t - e, ex), cy - t - e, max(cx + t + e, ex), cy + t + e)))
        return out

    def R(self, X: np.ndarray, Y: np.ndarray) -> np.ndarray:
        g = self.g
        on = (X >= 0) & (X <= g.page_w) & (Y >= 0) & (Y <= g.page_h)
        R = np.full_like(X, self.mat_R, dtype=float)
        m = self.pouch_margin
        inpouch = (X >= -m) & (X <= g.page_w + m) & (Y >= -m) & (Y <= g.page_h + m)
        if self.pouch == "band":
            R[inpouch] = self.band_R
        elif self.pouch == "border":
            R[inpouch] = self.border_R
        R[on] = 1.0
        if self.pouch == "border":
            w, r = self.edge_line
            d = np.minimum.reduce([np.abs(X), np.abs(Y), np.abs(X - g.page_w), np.abs(Y - g.page_h)])
            line = inpouch & (d <= w / 2) & (X >= -w) & (Y >= -w) & (X <= g.page_w + w) & (Y <= g.page_h + w)
            R[line] = r
        for x0, y0, x1, y1, r in self.art:
            R[(X >= x0) & (X <= x1) & (Y >= y0) & (Y <= y1) & on] = r
        if self.marks_on:
            for name, part, (x0, y0, x1, y1) in self.mark_rects():
                r = self.faint.get((name, part), self.faint.get(name, self.r_ink))
                if r is None:
                    continue
                R[(X >= x0) & (X <= x1) & (Y >= y0) & (Y <= y1)] = r
        for x0, y0, x1, y1 in self.erase:
            R[(X >= x0) & (X <= x1) & (Y >= y0) & (Y <= y1)] = 1.0
        for x0, y0, x1, y1, r in self.extra:
            R[(X >= x0) & (X <= x1) & (Y >= y0) & (Y <= y1)] = r
        return R

    def light(self, X, Y):
        return self.P * self.gain(X, Y) * self.R(X, Y) + self.offset(X, Y)

    def _sigma(self, name):
        return self.sigma[name] if isinstance(self.sigma, dict) else self.sigma

    def _raster(self, name, cx, cy):
        n = int(round(2 * HALF / RES)) + 1
        xs = cx - HALF + RES * np.arange(n)
        ys = cy - HALF + RES * np.arange(n)
        X, Y = np.meshgrid(xs, ys)
        L = self.light(X, Y)
        out = (1 - self.halo[0]) * _blur(L, self._sigma(name))
        if self.halo[0]:
            out += self.halo[0] * _blur(L, self.halo[1])
        return (xs[0], ys[0], n, out)

    def page_level(self, x: float, y: float) -> float:
        for name, (x0, y0, n, A) in self.windows.items():
            fx, fy = (x - x0) / RES, (y - y0) / RES
            if 2 <= fx < n - 3 and 2 <= fy < n - 3:
                i, j = int(fy), int(fx)
                a, b = fy - i, fx - j
                return float(
                    A[i, j] * (1 - a) * (1 - b) + A[i + 1, j] * a * (1 - b) + A[i, j + 1] * (1 - a) * b + A[i + 1, j + 1] * a * b
                )
        X, Y = np.array([[x]]), np.array([[y]])
        return float(self.light(X, Y)[0, 0])

    def read(self, my: float, mx: float) -> int | None:
        """The sensor over mat (y, x): None out of reach (the caller decides) or by none_prob."""
        self.reads += 1
        if self.none_prob and self.rng.random() < self.none_prob:
            return None
        jx, jy = self.rng.gauss(0, self.jitter), self.rng.gauss(0, self.jitter)
        x, y = self.page(mx + jx, my + jy)
        v = self.page_level(x, y) + self.rng.gauss(0, self.noise)
        return int(max(0, min(CLIP, round(v))))


def _blur(A: np.ndarray, sigma: float) -> np.ndarray:
    if sigma <= 0:
        return A.copy()
    n = A.shape[0]
    pad = int(4 * sigma / RES) + 2
    B = np.pad(A, pad, mode="edge")
    m = B.shape[0]
    f = np.fft.rfftfreq(m, d=RES)
    k = np.exp(-2 * (math.pi * f * sigma) ** 2)
    B = np.fft.irfft(np.fft.rfft(B, axis=0) * k[:, None], n=m, axis=0)
    B = np.fft.irfft(np.fft.rfft(B, axis=1) * k[None, :], n=m, axis=1)
    return B[pad : pad + n, pad : pad + n]


# --- fields --------------------------------------------------------------------------------------


def step(x0: float, axis: str, lo: float, hi: float, width: float = 0.0) -> Fn:
    """A field that is ``lo`` before page coordinate x0 on ``axis`` and ``hi`` past it."""

    def f(X, Y):
        t = (X if axis == "x" else Y) - x0
        if width <= 0:
            return np.where(t < 0, lo, hi).astype(float)
        return lo + (hi - lo) * np.clip(t / width + 0.5, 0, 1)

    return f


def disc(cx, cy, r, v, base=0.0, soft=0.2) -> Fn:
    def f(X, Y):
        d = np.hypot(X - cx, Y - cy)
        return base + v * np.clip((r - d) / soft + 0.5, 0, 1)

    return f


def gauss_bump(cx, cy, s, v, base=0.0) -> Fn:
    return lambda X, Y: base + v * np.exp(-((X - cx) ** 2 + (Y - cy) ** 2) / (2 * s * s))


def ramp(axis: str, x0: float, per_mm: float, base: float = 1.0) -> Fn:
    return lambda X, Y: base + per_mm * ((X if axis == "x" else Y) - x0)


def product(*fs: Fn) -> Fn:
    def f(X, Y):
        out = np.ones_like(X, dtype=float)
        for g in fs:
            out = out * g(X, Y)
        return out

    return f


def total(*fs: Fn) -> Fn:
    def f(X, Y):
        out = np.zeros_like(X, dtype=float)
        for g in fs:
            out = out + g(X, Y)
        return out

    return f


def patches(g: Geometry, rng: random.Random, lo=0.4, hi=1.5, cell=None) -> Fn:
    """A gain field: each mark's corner neighbourhood its own level, plus a random smooth texture."""
    lv = {k: rng.uniform(lo, hi) for k in corners(g)}
    cs = corners(g)

    def f(X, Y):
        out = np.zeros_like(X, dtype=float)
        wsum = np.zeros_like(X, dtype=float)
        for k, (cx, cy) in cs.items():
            w = 1 / (1 + ((X - cx) ** 2 + (Y - cy) ** 2) / 400.0) ** 2
            out += w * lv[k]
            wsum += w
        return out / wsum

    return f


def texture(rng: random.Random, amp=0.25, scale=3.0, n=12) -> Fn:
    """A smooth random brightness texture (sum of random cosines), mean 1, features ~scale mm."""
    waves = [
        (rng.uniform(0, 2 * math.pi), rng.uniform(0.5, 1.5) / scale, rng.uniform(0, 2 * math.pi), rng.gauss(0, 1))
        for _ in range(n)
    ]
    norm = amp / math.sqrt(n / 2)

    def f(X, Y):
        out = np.ones_like(X, dtype=float)
        for ang, k, ph, a in waves:
            out = out + norm * a * np.cos(2 * math.pi * k * (X * math.cos(ang) + Y * math.sin(ang)) + ph)
        return np.maximum(out, 0.05)

    return f
