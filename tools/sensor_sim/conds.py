"""Random and targeted sheet conditions."""

from __future__ import annotations

import math
import random

import sim

EXPECTED = {"box": (5.5, 2.75), "3x3": (5.0, -1.75)}


def card_art(rng: random.Random, g: sim.Geometry, style=None):
    """The 3x3's cards near the marks: border style and random content in each card's corner."""
    rects = []
    style = style or rng.choice(["black", "black", "white", "borderless"])
    bleed = 0.7
    for cx, cy in sim.CARDS_3X3:
        x0, y0, x1, y1 = cx - bleed, cy - bleed, cx + 63 + bleed, cy + 88 + bleed
        # only cards whose corners are near a mark matter
        if style == "black":
            rects.append((x0, y0, x1, y1, rng.uniform(0.07, 0.15)))
            bw = rng.uniform(2.6, 3.4) + bleed
            inner = (x0 + bw, y0 + bw, x1 - bw, y1 - bw)
        elif style == "white":
            rects.append((x0, y0, x1, y1, rng.uniform(0.9, 1.0)))
            bw = rng.uniform(2.6, 3.4) + bleed
            inner = (x0 + bw, y0 + bw, x1 - bw, y1 - bw)
        else:
            inner = (x0, y0, x1, y1)
        rects.append((*inner, rng.uniform(0.2, 0.9)))
        # random content blocks and thin frame lines in each corner
        for (ax, ay) in ((inner[0], inner[1]), (inner[2], inner[1]), (inner[0], inner[3]), (inner[2], inner[3])):
            for _ in range(6):
                w, h = rng.uniform(0.3, 8), rng.uniform(0.3, 8)
                px = ax + (rng.uniform(0, 12) if ax == inner[0] else -rng.uniform(0, 12) - w)
                py = ay + (rng.uniform(0, 12) if ay == inner[1] else -rng.uniform(0, 12) - h)
                rects.append((px, py, px + w, py + h, rng.uniform(0.05, 1.0)))
    return rects


def box_art(rng: random.Random, g: sim.Geometry, quiet=4.0):
    """The deck box's print: random panels with edges beyond ``quiet`` mm of every mark."""
    rects = []
    cs = sim.corners(g)
    for name, (cx, cy) in cs.items():
        for _ in range(5):
            w, h = rng.uniform(2, 30), rng.uniform(2, 30)
            for _try in range(30):
                px = cx + rng.uniform(-12, 20)
                py = cy + rng.uniform(-12, 20) if name != "bottom-left" else cy + rng.uniform(-30, 5)
                if name == "top-right":
                    px = cx - rng.uniform(0, 30)
                box = (px, py, px + w, py + h)
                if _clear(box, g, quiet):
                    rects.append((*box, rng.uniform(0.05, 0.95)))
                    break
    return rects


def _clear(box, g, quiet):
    """The box keeps ``quiet`` mm from every mark's rectangles and stays on the paper."""
    x0, y0, x1, y1 = box
    if x0 < 0 or y0 < 0 or x1 > g.page_w or y1 > g.page_h:
        return False
    sh = sim.Sheet.__new__(sim.Sheet)
    sh.g, sh.spread = g, 0.0
    for _n, _p, (a, b, c, d) in sim.Sheet.mark_rects(sh):
        if not (x1 < a - quiet or x0 > c + quiet or y1 < b - quiet or y0 > d + quiet):
            return False
    return True


def random_sheet(rng: random.Random, kind: str, seed: int, harsh: float = 1.0, **over):
    g = sim.BOX_G if kind == "box" else sim.G3X3
    ex = EXPECTED[kind]
    X0 = ex[0] + rng.uniform(-3.0, 3.0)
    Y0 = ex[1] + rng.uniform(-3.0, 3.0)
    theta = rng.uniform(-1.0, 1.0)
    cs = sim.corners(g)
    gains = [sim.patches(g, rng, 0.4, 1.5)]
    if rng.random() < 0.6 * harsh:
        gains.append(sim.texture(rng, amp=rng.uniform(0.05, 0.3), scale=rng.uniform(1.0, 6.0)))
    if rng.random() < 0.4 * harsh:  # a brightness step within a few mm of a mark
        name = rng.choice(list(cs))
        cx, cy = cs[name]
        ax = rng.choice("xy")
        pos = (cx if ax == "x" else cy) + rng.uniform(-6, 12) * (1 if name == "top-left" else rng.choice((1, -1)))
        r = rng.uniform(0.6, 1.5)
        gains.append(sim.step(pos, ax, 1.0, r, width=rng.choice((0.0, 0.3, 1.0))))
    if rng.random() < 0.3 * harsh:  # a slope
        gains.append(sim.ramp(rng.choice("xy"), rng.uniform(-10, 300), rng.uniform(-0.04, 0.04)))
    gain = sim.product(*gains)
    offs = []
    if rng.random() < 0.4 * harsh:  # glare
        name = rng.choice(list(cs))
        cx, cy = cs[name]
        bx, by = cx + rng.uniform(-4, 10), cy + rng.uniform(-4, 10)
        if name == "top-right":
            bx = cx - rng.uniform(-4, 10)
        if name == "bottom-left":
            by = cy - rng.uniform(-4, 10)
        if rng.random() < 0.5:
            offs.append(sim.gauss_bump(bx, by, rng.uniform(0.7, 5.0), rng.uniform(80, 450)))
        else:
            offs.append(sim.disc(bx, by, rng.uniform(1, 6), rng.uniform(80, 400), soft=rng.uniform(0.1, 1.5)))
    offset = sim.total(*offs) if offs else sim.const(0.0)
    faint = {}
    if rng.random() < 0.3 * harsh:
        faint[rng.choice(["top-right", "bottom-left", "top-left"])] = rng.uniform(0.55, 0.7)
    sig = {k: rng.uniform(0.12, 0.35) for k in cs}
    if rng.random() < 0.2 * harsh:  # lifted corner
        k = rng.choice(list(cs))
        sig[k] *= rng.uniform(1.2, 1.6)
    halo = (rng.uniform(0.05, 0.25), rng.uniform(0.6, 1.5)) if rng.random() < 0.5 else (0.0, 1.0)
    pouch = rng.choice(["band", "border", "none"])
    art = card_art(rng, g) if kind == "3x3" else (box_art(rng, g) if rng.random() < 0.7 else [])
    kw = dict(
        X0=X0,
        Y0=Y0,
        theta=theta,
        r_ink=rng.uniform(0.08, 0.25),
        faint=faint,
        sigma=sig,
        halo=halo,
        gain=gain,
        offset=offset,
        pouch=pouch,
        pouch_margin=rng.uniform(2.0, 5.0) if kind == "3x3" else rng.uniform(2.0, 4.0),
        edge_line=(rng.uniform(0.5, 1.4), rng.uniform(0.2, 0.5)),
        art=art,
        noise=2.5,
        jitter=0.02,
        seed=seed,
    )
    kw.update(over)
    return g, sim.Sheet(g, **kw), ex


def clipped(f, lo, hi):
    import numpy as np
    return lambda X, Y: np.clip(f(X, Y), lo, hi)


def spec_sheet(rng: random.Random, kind: str, seed: int, **over):
    """A sheet within what the task says must still register: gain x0.4-1.5 patch to patch, glare to
    clip paper with the square near 335, slopes and steps within a few mm, slight lift, faint legs
    0.55-0.7, the pouch's band or border, card art, turned within 1 degree, laid within 3 mm."""
    g = sim.BOX_G if kind == "box" else sim.G3X3
    ex = EXPECTED[kind]
    cs = sim.corners(g)
    gains = [sim.patches(g, rng, 0.45, 1.4)]
    if rng.random() < 0.5:
        gains.append(sim.texture(rng, amp=rng.uniform(0.03, 0.15), scale=rng.uniform(1.0, 6.0)))
    if rng.random() < 0.4:  # a brightness step within a few mm of a mark
        name = rng.choice(list(cs))
        cx, cy = cs[name]
        ax = rng.choice("xy")
        pos = (cx if ax == "x" else cy) + rng.uniform(-6, 12) * (1 if name == "top-left" else rng.choice((1, -1)))
        gains.append(sim.step(pos, ax, 1.0, rng.uniform(0.7, 1.35), width=rng.choice((0.0, 0.3, 1.0))))
    if rng.random() < 0.3:
        gains.append(sim.ramp(rng.choice("xy"), rng.uniform(-10, 300), rng.uniform(-0.03, 0.03)))
    gain = clipped(sim.product(*gains), 0.4, 1.5)
    offs = []
    if rng.random() < 0.35:  # glare
        name = rng.choice(list(cs))
        cx, cy = cs[name]
        bx, by = cx + rng.uniform(-4, 10), cy + rng.uniform(-4, 10)
        if name == "top-right":
            bx = cx - rng.uniform(-4, 10)
        if name == "bottom-left":
            by = cy - rng.uniform(-4, 10)
        if rng.random() < 0.5:
            offs.append(sim.gauss_bump(bx, by, rng.uniform(1.0, 6.0), rng.uniform(60, 280)))
        else:
            offs.append(sim.disc(bx, by, rng.uniform(1.5, 8), rng.uniform(60, 260), soft=rng.uniform(0.3, 2.0)))
    offset = sim.total(*offs) if offs else sim.const(0.0)
    faint = {}
    if rng.random() < 0.3:
        faint[rng.choice(["top-right", "bottom-left"])] = rng.uniform(0.55, 0.7)
    sig = {k: rng.uniform(0.12, 0.32) for k in cs}
    if rng.random() < 0.15:  # a corner lifting slightly: blur and dim
        k = rng.choice(list(cs))
        sig[k] *= rng.uniform(1.15, 1.5)
    halo = (rng.uniform(0.05, 0.2), rng.uniform(0.6, 1.2)) if rng.random() < 0.5 else (0.0, 1.0)
    pouch = rng.choice(["band", "border", "none"])
    art = card_art(rng, g) if kind == "3x3" else (box_art(rng, g) if rng.random() < 0.7 else [])
    kw = dict(
        X0=ex[0] + rng.uniform(-3.0, 3.0),
        Y0=ex[1] + rng.uniform(-3.0, 3.0),
        theta=rng.uniform(-1.0, 1.0),
        shear=rng.uniform(0.02, 0.36),
        stretch=(rng.uniform(-0.002, 0.002), rng.uniform(0.0, 0.0029)),
        r_ink=rng.uniform(0.08, 0.2),
        faint=faint,
        sigma=sig,
        halo=halo,
        gain=gain,
        offset=offset,
        pouch=pouch,
        pouch_margin=rng.uniform(2.0, 5.0) if kind == "3x3" else rng.uniform(2.0, 4.0),
        edge_line=(rng.uniform(0.5, 1.4), rng.uniform(0.2, 0.5)),
        art=art,
        noise=2.5,
        jitter=0.02,
        seed=seed,
    )
    kw.update(over)
    return g, sim.Sheet(g, **kw), ex
