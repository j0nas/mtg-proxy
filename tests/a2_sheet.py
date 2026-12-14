"""A laminated sheet as the debug sensor (a2) reads it, shared by the tests of the sensor's own
registration: the survey (``survey.own_*``) and the check after its fit (``driver.check_a2``).

The sheet is read the way the sensor reads a laminated sheet: a Gaussian spot (SPOT), print that
spreads past its edges (SPREAD), and blank paper 580, black ink 100 (0.17 of it), the pouch's band
past the paper's edge 140, all clipped at the ADC's top (616). Across a leg it reads 0.34 of the
paper on the centre line, then 0.54, 0.71, 0.86 and 0.95 at 0.5, 0.75, 1 and 1.25 mm off it, where
the 2026-11-11 test sheet read 0.26, 0.53, 0.74, 0.88 and 0.96 (output/cut/a2-test4).

What moves on a laminated sheet, each a function of where on the page it is read: ``gain``, how
bright the film reads there, ink and paper alike (patches x0.4 to x1.5 from corner to corner on the
sheets of 2026-12-14, ``corners``; a slope across a mark, ``slope``; a bright or dim spot where the
quiet point is read, ``spot``; a bump or a step in brightness a millimetre or two from a mark, ``bump``,
``step``), ``offset``, light added to ink and paper alike (glare: Kelsien's top-left on 2026-12-14 read
paper clipped at 614-616 and the square at 335, an ink share of at least 0.54 where black ink on even
film reads 0.17, ``glare``), ``blur``, how much wider the spot reads there than on a sheet lying flat (a
sheet lifting off the mat by less than the eye can see), and ``noise``, what one reading wanders by
(repeat readings of one point on one load differed by 2 levels, median, and 7 at the 95th percentile:
a spread of about 2.5 levels).
The sensor reads clip(gain x reflectance + offset)."""

import math
import random
from collections.abc import Callable

from mtgproxy.cameo import proof, sensing, session

# The paper deck box: landscape A4, marks 5 mm in, 287 x 200 mm apart, 9.4 mm legs.
BOX = session.Frame(page_w=297, page_h=210, inset=5, width=287, height=200, length=9.4)
# a4-standard-3x3: portrait A4, the square 3.5 mm in and 9 mm down, 6 mm legs, nine cards.
SHEET_3X3 = session.Frame(page_w=210, page_h=297, inset=3.5, width=203, height=279, length=6.0, inset_y=9.0)
CARDS_3X3 = [(9.2287 + c * 64.262, 15.24 + r * 89.2387) for c in range(3) for r in range(3)]
BLEED = 0.7  # mm the engine prints each card past its outline
PAPER, INK, BAND, CLIP = 580, 100, 140, 616
SPOT = 0.45  # mm: the Gaussian spot's sigma
SPREAD = 0.075  # mm the print runs past each edge: a 1 mm leg prints about 1.15 mm wide
AT = (12.0, 8.0)  # where the paper's corner lies on the mat

Field = Callable[[float, float], float]  # page (x, y) mm → a factor


def _phi(v: float) -> float:
    return 0.5 * (1 + math.erf(v / math.sqrt(2)))


def _cover(box: tuple[float, float, float, float], x: float, y: float, spot: float) -> float:
    """How much of the spot at (x, y) falls on ``box`` (x0, y0, x1, y1)."""
    x0, y0, x1, y1 = box
    return (_phi((x1 - x) / spot) - _phi((x0 - x) / spot)) * (_phi((y1 - y) / spot) - _phi((y0 - y) / spot))


def marks(f: session.Frame) -> list[tuple[str, tuple[float, float, float, float]]]:
    """Each printed mark's rectangles, page mm, by mark: the square, and each L as its upright leg
    and the rest of its level leg (so the corner isn't counted twice)."""
    t, e = f.thickness / 2 + SPREAD, SPREAD
    x0, y0 = f.inset, f.top
    out = [("top-left", (x0 - e, y0 - e, x0 + proof.SQUARE + e, y0 + proof.SQUARE + e))]
    for name, (i, j), (sx, sy) in proof.L_MARKS:
        cx, cy = f.inset + i * f.width, f.top + j * f.height
        ey = cy + sy * (f.length + e)
        out.append((name, (cx - t, min(cy - t, ey), cx + t, max(cy + t, ey))))
        ex, near = cx + sx * (f.length + e), cx - sx * t
        out.append((name, (min(near, ex), cy - t, max(near, ex), cy + t)))
    return out


def cards(f: session.Frame, shade: float = 0.45) -> tuple:
    """The 3x3 sheet's nine cards as grey print with their bleed (``Laminate``'s ``art``); none on
    another sheet."""
    if f != SHEET_3X3:
        return ()
    return tuple(((x - BLEED, y - BLEED, x + 63 + BLEED, y + 88 + BLEED), shade) for x, y in CARDS_3X3)


def even(x: float, y: float) -> float:
    return 1.0


class Laminate:
    """A laminated sheet as a2 reads it. Page mm (``page_level``), or mat mm with its paper's corner
    ``at`` (``level``); ``gain`` and ``blur`` as above; ``faint`` the marks printed faint, with the
    share of light each reflects (black ink 0.17); ``art`` grey rectangles of card print. Past the
    paper's edge lies the pouch's dark band (a2-test3: 133-152), or with ``border`` the pouch's
    sealed border, which reads brighter than the ADC's top, behind a dark line about a millimetre
    wide at the paper's edge (the 3x3 sheets of 2026-12-13: 160-210, then 616)."""

    def __init__(
        self,
        f: session.Frame = BOX,
        gain: Field = even,
        faint: dict[str, float] | None = None,
        art: tuple = (),
        at: tuple[float, float] = AT,
        border: bool = False,
        blur: Field = even,
        offset: Field | None = None,
        noise: float = 0.0,
    ):
        self.f, self.gain, self.at, self.border, self.blur = f, gain, at, border, blur
        self.offset, self.noise = offset, noise
        faint = faint or {}
        self.boxes = [(box, faint.get(name, INK / PAPER)) for name, box in marks(f)]
        self.boxes += [(box, shade) for box, shade in art]
        if border:  # the paper's edge: 0.3 mm inside it to 0.7 mm past it, on all four sides
            w, h = f.page_w, f.page_h
            self.boxes += [
                ((w - 0.3, -1, w + 0.7, h + 1), 0.3),
                ((-0.7, -1, 0.3, h + 1), 0.3),
                ((0.3, -0.7, w - 0.3, 0.3), 0.3),
                ((0.3, h - 0.3, w - 0.3, h + 0.7), 0.3),
            ]

    def page_level(self, x: float, y: float) -> int:
        spot = SPOT * self.blur(x, y)
        on_paper = _cover((0, 0, self.f.page_w, self.f.page_h), x, y, spot)
        light = on_paper + (1 - on_paper) * (1.2 if self.border else BAND / PAPER)
        light -= sum((1 - shade) * _cover(box, x, y, spot) for box, shade in self.boxes)
        level = PAPER * self.gain(x, y) * light + (0.0 if self.offset is None else self.offset(x, y))
        if self.noise:  # the same point reads the same every time, as a replayed log would
            level += random.Random(hash((round(x, 3), round(y, 3)))).gauss(0.0, self.noise)
        return max(0, min(CLIP, round(level)))

    def level(self, mx: float, my: float) -> int:
        return self.page_level(mx - self.at[0], my - self.at[1])

    def at_mat(self):
        """What a survey reads at (y, x) mat mm: ``level``, its arguments as ``survey.Read`` takes them."""
        return lambda y, x: self.level(x, y)

    def fit(self, shift=(0.0, 0.0), across=1.0, down=1.0) -> session.Fit:
        """The fit that puts the page where it lies, ``shift`` (x, y) mm off, its marks ``across`` and
        ``down`` times as far apart."""
        f = self.f
        return session.Fit(
            (f.inset, f.top),
            (self.at[0] + f.inset + shift[0], self.at[1] + f.top + shift[1]),
            (across, 0.0),
            (0.0, down),
        )


# --- how a laminated sheet's brightness moves ----------------------------------------------------


def corners(tl: float, tr: float, bl: float, ripple: float = 0.0) -> Field:
    """A gain per corner of the sheet, and within each a ripple of ``ripple`` either way every few mm
    (blank paper round one mark read 0.63-1.0 of its palest on sheets that cut)."""

    def gain(x: float, y: float) -> float:
        g = tl if x < 148 and y < 105 else tr if y < 105 else bl
        return g * (1 + ripple * math.sin(x / 1.7) * math.cos(y / 2.3))

    return gain


def mark_centres(f: session.Frame) -> list[tuple[float, float]]:
    """The square's middle and each L's corner, page mm."""
    out = [(f.inset + proof.SQUARE / 2, f.top + proof.SQUARE / 2)]
    out += [(f.inset + i * f.width, f.top + j * f.height) for _, (i, j), _ in proof.L_MARKS]
    return out


def slope(f: session.Frame, per_mm: float, degrees: float, base: Field = even) -> Field:
    """``base`` times a brightness that rises ``per_mm`` (a share) each mm towards ``degrees`` (0: right,
    90: down) across every mark, through 1 at the mark's middle or corner, and stays where it got to
    from 8 mm on: 0.05 is 50 % over 10 mm."""
    ux, uy = math.cos(math.radians(degrees)), math.sin(math.radians(degrees))
    centres = mark_centres(f)

    def gain(x: float, y: float) -> float:
        cx, cy = min(centres, key=lambda c: math.dist(c, (x, y)))
        return base(x, y) * (1 + per_mm * max(-8.0, min(8.0, (x - cx) * ux + (y - cy) * uy)))

    return gain


def spot(points: list[tuple[float, float]], inside: float, outside: float, radius: float = 1.0) -> Field:
    """``inside`` within ``radius`` mm of each of ``points``, ``outside`` everywhere else, with a soft
    edge: a bright or dim patch where the quiet points are read, the marks on another. A quiet point
    lies 3 mm from its mark's edge or centre line, so the patch ends 1.4-2 mm from the ink."""

    def gain(x: float, y: float) -> float:
        d = min(math.dist(p, (x, y)) for p in points)
        return outside + (inside - outside) * _phi((radius - d) / 0.3)

    return gain


def quiet_points(f: session.Frame) -> list[tuple[float, float]]:
    """Where the readings before the survey take blank paper beside each mark (``sensing.quiet``)."""
    return [(c.x, c.y) for c in sensing.quiet(f)]


def lifted(f: session.Frame, factor: float) -> Field:
    """A spot up to ``factor`` times as wide round every mark, unevenly: as wide as on a flat sheet a
    few millimetres up and left of the mark, ``factor`` times as wide a few millimetres down and right,
    half way between across the mark itself. The sheet lifting off the mat round each mark, by less
    than the eye can see and more on one side than the other."""
    centres = mark_centres(f)

    def blur(x: float, y: float) -> float:
        cx, cy = min(centres, key=lambda c: math.dist(c, (x, y)))
        return 1 + (factor - 1) * _phi(((x - cx) + (y - cy)) / 2.0)

    return blur


def glare(f: session.Frame, level: float, radius: float = 8.0, base: Field = even) -> Field:
    """Light ``level`` added round every mark, within ``radius`` mm of its middle or corner and fading
    over a millimetre past it: the film throwing the sensor's light back to it there."""
    centres = mark_centres(f)

    def offset(x: float, y: float) -> float:
        d = min(math.dist(c, (x, y)) for c in centres)
        return level * base(x, y) * _phi((radius - d) / 1.0)

    return offset


def ramp(f: session.Frame, level: float, degrees: float, width: float = 2.0) -> Field:
    """Light that rises from nothing to ``level`` across ``width`` mm towards ``degrees`` (0: right, 90:
    down), centred on every mark's middle or corner: glare on one side of each mark only."""
    ux, uy = math.cos(math.radians(degrees)), math.sin(math.radians(degrees))
    centres = mark_centres(f)

    def offset(x: float, y: float) -> float:
        cx, cy = min(centres, key=lambda c: math.dist(c, (x, y)))
        return level * _phi(((x - cx) * ux + (y - cy) * uy) / (width / 4))

    return offset


def bump(
    f: session.Frame, peak: float, away: float, degrees: float, sigma: float = 1.2, base: Field = even
) -> Field:
    """``base`` times a bright (``peak`` over 1) or dim (under 1) bump ``sigma`` mm wide, ``away`` mm from
    every mark's middle or corner towards ``degrees``: brightness that isn't a line nor a slope."""
    ux, uy = math.cos(math.radians(degrees)), math.sin(math.radians(degrees))
    spots = [(cx + away * ux, cy + away * uy) for cx, cy in mark_centres(f)]

    def gain(x: float, y: float) -> float:
        d = min(math.dist(p, (x, y)) for p in spots)
        return base(x, y) * (1 + (peak - 1) * math.exp(-0.5 * (d / sigma) ** 2))

    return gain


def step(f: session.Frame, ratio: float, away: float, degrees: float, base: Field = even) -> Field:
    """``base`` times ``ratio`` past a line ``away`` mm from every mark's middle or corner, square to
    ``degrees``, with a 0.3 mm soft edge: a crease or a fold in the film's sheen beside a mark."""
    ux, uy = math.cos(math.radians(degrees)), math.sin(math.radians(degrees))
    centres = mark_centres(f)

    def gain(x: float, y: float) -> float:
        cx, cy = min(centres, key=lambda c: math.dist(c, (x, y)))
        past = _phi(((x - cx) * ux + (y - cy) * uy - away) / 0.3)
        return base(x, y) * (1 + (ratio - 1) * past)

    return gain


def conditions(f: session.Frame) -> dict[str, dict]:
    """What moves on a laminated sheet, alone and together, as ``Laminate``'s keywords for frame ``f``:
    the patches of 2026-12-14 (x0.4 to x1.5 a corner, clipped at the ADC's top), a slope across every
    mark (30-50 % over 10 mm), a spot blurred by half again (a sheet lifting by less than the eye can
    see), the quiet point read before the survey on a brighter or dimmer patch than its mark (the six
    fits of 2026-11-24 to 12-02 that came out 0.26-0.45 mm narrow), glare added over every mark or on
    one side of it (Kelsien's paper clipped at 616 round a square at 335), a bump or a step in
    brightness a millimetre or two from a mark, the noise of a reading, and faint marks (0.62 of the
    light: 0.7 of their paper at their darkest, the faintest of 2026-12-13 and 12-14)."""
    q = quiet_points(f)
    return {
        "even": {},
        "corners x0.4 x1.5 x1": {"gain": corners(0.4, 1.5, 1.0, 0.15)},
        "corners x1.5 x0.4 x0.7": {"gain": corners(1.5, 0.4, 0.7, 0.15)},
        "slope 50% right": {"gain": slope(f, 0.05, 0)},
        "slope 50% down-left": {"gain": slope(f, 0.05, 135)},
        "slope 30% up": {"gain": slope(f, 0.03, 270)},
        "spot x1.5": {"blur": lambda x, y: 1.5},
        "lifted unevenly to x1.5": {"blur": lifted(f, 1.5)},
        "quiet bright, marks dim": {"gain": spot(q, 1.3, 0.75)},
        "quiet dim, marks bright": {"gain": spot(q, 0.6, 1.3)},
        "corners, slope, lifted": {
            "gain": slope(f, 0.04, 30, corners(0.5, 1.3, 0.8)),
            "blur": lifted(f, 1.5),
        },
        "quiet bright, slope, lifted": {
            "gain": slope(f, 0.04, 200, spot(q, 1.3, 0.75)),
            "blur": lifted(f, 1.5),
        },
        "quiet dim, x1.5 clipped, slope": {"gain": slope(f, 0.05, 60, spot(q, 0.6, 1.5))},
        "glare: paper clipped, square at 335": {"gain": lambda x, y: 0.6, "offset": glare(f, 275)},
        "glare on one side of each mark": {"gain": lambda x, y: 0.8, "offset": ramp(f, 180, 20)},
        "glare from below, lifted": {"offset": ramp(f, 150, 100), "blur": lifted(f, 1.5)},
        "bright bump beside each mark": {"gain": bump(f, 1.4, 2.5, 0)},
        "dim bump beside each mark": {"gain": bump(f, 0.65, 2.0, 135)},
        "step in brightness beside each mark": {"gain": step(f, 0.7, 1.8, 0)},
        "step across the marks, glare": {"gain": step(f, 1.35, 0.0, 45), "offset": glare(f, 60)},
        "noise": {"noise": 2.5},
        "faint marks": {"faint": {"top-right": 0.62, "bottom-left": 0.62}},
        "faint marks, dim, noise": {
            "faint": {"top-right": 0.62, "bottom-left": 0.62},
            "gain": corners(0.6, 0.5, 0.6, 0.1),
            "noise": 2.5,
        },
        "glare, bump, slope, lifted, noise": {
            "gain": slope(f, 0.03, 300, bump(f, 1.3, 2.0, 210, base=lambda x, y: 0.7)),
            "offset": glare(f, 200),
            "blur": lifted(f, 1.5),
            "noise": 2.5,
        },
    }


# Where glare or a bright patch puts the paper on one side of a mark past the ADC's top (616), that
# paper reads too dim: halfway between it and the ink lies too near the ink, and the edge on that side
# measures up to 0.13 mm towards it; read without the clipping, the same sheets fit within 0.06 mm. Glare
# that rises across a mark within a millimetre or two, by a third of its depth or more, isn't the line
# between the paper either side that each edge's halfway follows, and moves a mark up to 0.12 mm. On
# these conditions a right fit lies within 0.15 mm of the marks, and 0.1 on every other.
CLIPS = {"step across the marks, glare", "bright bump beside each mark", "quiet dim, x1.5 clipped, slope"}
WITHIN_015 = CLIPS | {"glare from below, lifted"}
