"""Registering a sheet with the sensor alone: find each mark where it lies, fit the page to them,
and cut through that fit instead of the scan's frame.

The scan (TB123) finds the square by an area search, then walks two fixed passes from it: down
to the bottom-left L half a leg right of its upright leg, and across to the top-right L half a
leg below its level leg, each starting 10 mm short of the L (cameo-re NOTES.md). On a 3x3 sheet
those legs are 6 mm, so the passes cross them 3 mm from their corners, and a sheet turned on the
mat moves the far Ls sideways off the passes: about 0.4° is all the scan takes either way. The
passes also ran 2 mm beside the bottom-left and top-right cards' print, which the simulator says a
sheet turned 0.2-0.45° clockwise brings onto the bottom-left pass (``driver.run_ups`` now starts
them past it). A laminated sheet goes on the mat by its pouch, which has to reach the tack, and the
paper inside the pouch is as crooked as it lies. All of this is from the simulator and the
firmware, not an observed failure: the misreads of 2026-10-31 that prompted it came from sheets
printed with another layout (docs/lessons.md).

The sensor (TB63) reads the one spot under the head wherever it is sent, so here each mark is
looked for where it actually is: the square by its right and bottom edges and, where the paper
beside them reads clean, its left and top ones; each L's legs by both edges of each, halfway along
the leg. Edges are pinned by halving between ink and blank paper and then
interpolating between the last two readings; a line's centre is the middle of its two edges, so
the ink's spread and the spot's blur cancel. The bottom-left L's upright leg is looked for up to
TILT_REACH either side (about 1.2° of turn), and it says how the sheet is turned, which places
the other legs' searches. A reading takes about 2.5 s on paper and 4.5 s on ink, so a survey is
about 30 readings and 100 s, against the scan's 12 s: a cut falls back to it when the scan finds
nothing, or a frame the print disagrees with (``driver.cut``).

Every reading is in the machine's frame as it stands, and so is the fit: whatever a scan left
installed, the cut goes through the same frame the readings did. A line that isn't a mark (a
pouch's dark band, a card's print, glare) shows as the wrong width and is passed over; the fit is
refused unless the page's two edges come out square to each other and the marks as far apart as
printed, within what a printer and a pouch do to a sheet.

On the debug sensor (a2) a reading is clip(gain x reflectance + offset), and on laminated film gain and
offset both move from patch to patch and from load to load: gain by x0.4 to x1.5, and glare adds light
to ink and paper alike (Kelsien's square read 335 beside paper clipped at 616 on 2026-12-14, an ink
share of 0.54 or more where even film reads 0.17). So nothing here judges an a2 reading against a fixed
level, a share of paper, or one reading taken elsewhere: every edge lies where the readings cross halfway
between the ink and the paper read either side of it, a few tenths of a millimetre away on the same load,
and a reading stands out only by A2_CONTRAST levels over the paper beside it (``own_line``, ``own_search``,
``own_square_side``). Each mark is measured again from where its first measure put it until the readings
it is measured from sit on its ink and its paper, so where a search started doesn't move it.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass

from . import proof, sensing
from .session import CutError, Fit, Frame, SessionLog

# A page point (x, y) mm → (y, x) mm as a move takes it, where the mark is expected (roughly).
Where = Callable[[float, float], tuple[float, float]]
# (y, x) mm as a move takes it → the level TB63 reads there (None: no reading).
Read = Callable[[float, float], int | None]

STEP = 0.75  # mm between search readings: a 1 mm leg reads as ink within about 0.4 mm of its centre
# A search gives up once this many readings have none that reads as paper: on 2026-11-01 a sheet
# whose bottom-left corner didn't lie flat read 221-255 all round its L, for 4.5 minutes of searching.
BLIND = 5
TILT_REACH = 6.0  # mm either side the bottom-left L's upright leg is looked for: about 1.2° of turn
REACH = 2.5  # mm either side the top-right L's level leg is looked for, once the turn is known
LOST_REACH = 7.0  # mm either side an L's other leg is looked for when the first isn't where expected
LEG_EDGE = 1.75  # mm from an ink reading on a leg to where blank paper is taken to lie, either side
LEG_HALVINGS = 2  # each edge of a leg to 0.44 mm, then interpolated
SQUARE_EDGE = proof.SQUARE + 1.0  # mm from an ink reading in the square to blank paper past it
SQUARE_HALVINGS = 4  # the square's far edge to 0.38 mm, then interpolated
SQUARE_HUNT = 3.0  # mm between the readings that look for the square when its middle isn't ink
FAR_EDGE = 0.75  # mm either side of where the square's size puts its near edge
FAR_HALVINGS = 2
LEG_WIDTH = (0.4, 2.4)  # mm a leg may measure: 1 mm printed, blurred by the spot either side
SQUARENESS = 0.4  # degrees the page's left edge may differ from square to its top edge
STRETCH = 0.015  # the marks' spacing may differ from the print's by this fraction
# (degrees off square, lowest and highest; the fraction of stretch either way) a fit may come out
Limits = tuple[tuple[float, float], float]
TB63_LIMITS: Limits = ((-SQUARENESS, SQUARENESS), STRETCH)
# Those limits for readings taken through a frame a scan misread: they see the page through that
# frame's own unknown shear and stretch, which a misread of up to 10 mm makes 2.8° and 3.6 %.
THROUGH_SCAN: Limits = ((-3.0, 3.0), 0.05)
# On the debug sensor, from the fits the logs hold (output/cut, 2026-11-11 to 12-14: 182 a2 fits, 134 of
# them cut). Every one came out 0.02° to 0.36° off square (the machine's own shear and the printer's,
# 0.21° the median), and its marks -0.22 % to +0.29 % as far apart as printed (+0.13 % down, the
# median: what's left of the feed's calibration). A 1 mm misfind of one mark moves the fit 0.2-0.29° or
# 0.35-0.5 %, so these limits are not what tells a misfind (``driver.check_a2`` is): they keep a fit
# whose mark lies on the paper's edge or the pouch's border from passing with nothing else wrong, and
# pass every logged fit with 0.12° and 0.21 % to spare.
A2_LIMITS: Limits = ((-0.1, 0.5), 0.005)


@dataclass(frozen=True)
class Mode:
    """How a survey reads: which scale (``sensing.Scale``) and how fine it looks. TB63 takes 1.7-4.1 s
    a reading, so it looks coarsely and gives up early (``blind``); the debug sensor's a2 takes 0.19 s
    with its move, so it steps finer and measures every mark against what it reads round it on the same
    load (``own``), its edges to GAP between readings."""

    scale: sensing.Scale = sensing.TB63
    step: float = STEP
    blind: int = BLIND  # TB63: readings with none paper before a search gives up
    leg_halvings: int = LEG_HALVINGS  # TB63
    square_halvings: int = SQUARE_HALVINGS  # TB63
    far_halvings: int = FAR_HALVINGS  # TB63
    lost_reach: float = LOST_REACH  # mm either side an L's other leg is looked for, the first missing

    @property
    def own(self) -> bool:
        """Every mark measured against its own ink and paper on this load: the debug sensor."""
        return self.scale is sensing.A2_SCALE


TB63_MODE = Mode()
# a2: legs read 1.1-1.25 mm wide at half level, so readings 0.5 mm apart always land on one. Once the
# square and the bottom-left L are found, the top-right L's level leg lies within a few tenths of where
# they put it, and each L's other leg within the fit's STRETCH of where the print does: A2_LOST_REACH,
# not LOST_REACH, which reached the paper's edge on the 3x3 and the deck box alike (Kelsien 14:42 on
# 2026-12-14 took the paper's top edge for the top-right L's level leg).
A2_LOST_REACH = 2.0
A2_MODE = Mode(sensing.A2_SCALE, step=0.5, lost_reach=A2_LOST_REACH)
OWN_SIDE = 1.25  # mm from a leg's centre line to the paper read either side of it: 0.65 mm clear of its edge
# mm from the square's edge to its ink inside it and its paper past it: an edge goes from paper to ink in
# about a millimetre, 1.25 mm with the spot blurred by half again (a sheet lifting off the mat), and the
# paper's own edge lies 3.5 mm or more from the square on every sheet.
PLATEAU = 1.25
# mm: an edge's two readings either side of its halfway level, before interpolating between them. The
# logs' edges are as sharp as a 0.15 mm spread (the square's top and bottom edges on kotis-addons 10:30,
# 2026-11-18, 401 to 148 in 0.19 mm), where interpolating across 0.6 mm put the square 0.04 mm off on
# most replayed runs; the simulator's spot (0.45 mm) hid it.
GAP = 0.35
ROUGH_GAP = 0.75  # the same, for the square's first, rough far edge
# A mark is measured again about where its last measure put its middle until that moves less than this
# (mm): its readings then sit on its ink and its paper, wherever the first one landed (``own_line``,
# ``own_square``). A leg's paper 1.25 mm off a centre the first reading missed by a quarter of a
# millimetre lies in its blur, and moved it 0.04 mm.
RECENTRE = 0.05
# A side of a line (or of the square) whose paper stands over the ink under BALANCE of the other side's is
# no edge of it: its paper lies on something dark (the pouch's band beside the square), or glare rises across
# the line by more than its own depth, and halfway between the two is no longer where it ends. In the
# simulator a leg at 0.86 of its paper under glare rising across it by twice its depth measured 0.31 mm
# off, and the check, measuring the same way, agreed; the pouch's band 0.6 mm from the square put it 0.24
# mm off. The 34 legs the logs read 1.25 mm either side of (faint ones, 2026-12-13 and 14) stood at least
# 0.78 of the deeper side's depth on the shallower, and the square's paper 1.25 mm past each edge 0.67.
BALANCE = 0.5
LINE_PASSES = 3
SQUARE_RECENTRE = 0.15
SQUARE_PASSES = 4
SQUARE_WIDTH = (4.4, 5.9)  # mm the square may measure at halfway: 5.15 printed, give or take 0.75
SQUARE_ROW = 0.75  # mm off its middle row the square's width was measured, past which it is measured again
# Readings an a2 survey takes at one mark before it says it can't find it: about twice what a mark
# takes in the simulator's worst conditions (``Spent``).
A2_BUDGET = {"top-left": 100, "top-right": 60, "bottom-left": 60}


@dataclass(frozen=True)
class Line:
    """A mark's line found across one axis: its centre and width, mm, along that axis; on a2, also the
    ink and the paper it was measured against (``own_line``)."""

    centre: float
    width: float
    ink: int | None = None
    paper: float | None = None


def hit(level: int | None, paper: int | None, mode: Mode = TB63_MODE) -> bool:
    """A reading that stands out as ink against ``paper``: ink by ``sensing.thresholds``, or a
    narrow line's blur at least CONTRAST above the paper (on a2: between ink and paper)."""
    if level is None:
        return False
    sc = mode.scale
    return sc.reads(level, paper) is True or sc.dim(level, paper)


def edge(
    read: Callable[[float], int | None],
    ink_t: float,
    ink: int,
    paper_t: float,
    paper: int,
    cut: float,
    halvings: int,
    mode: Mode = TB63_MODE,
) -> float | None:
    """Where the level crosses ``cut`` between ink reading ``ink`` at ``ink_t`` and paper taken to
    read ``paper`` at ``paper_t`` (not read): halved ``halvings`` times, then interpolated between
    the two readings either side. None when a reading fails, or none of them reads as paper: the
    ink runs on past ``paper_t``, so this is no edge of the line looked for."""
    li, lp, bounded = ink, paper, False
    for _ in range(halvings):
        mid = (ink_t + paper_t) / 2
        level = read(mid)
        if level is None:
            return None
        if mode.scale.inkward(level, cut):
            ink_t, li = mid, level
        else:
            paper_t, lp, bounded = mid, level, True
    if not bounded:
        return None
    if li == lp or not mode.scale.inkward(li, lp):
        return (ink_t + paper_t) / 2
    f = min(1.0, max(0.0, (li - cut) / (li - lp)))
    return ink_t + f * (paper_t - ink_t)


def line(
    read: Callable[[float], int | None],
    t: float,
    level: int,
    paper: int,
    reach: float,
    halvings: int,
    mode: Mode = TB63_MODE,
) -> Line | None:
    """Both edges of the line that reads ``level`` at ``t``, each looked for within ``reach``, where
    the level crosses halfway from ``paper`` to full ink. A reading short of halfway is the line's
    blurred edge: the reading half a STEP to either side that passes it stands in, and with none,
    None. A side whose readings never reach paper gives the line the whole reach on that side and an
    infinite width, so it is passed over as too wide. TB63 only: on the debug sensor, ``own_line``."""
    sc = mode.scale
    cut = sc.halfway(paper)
    if not sc.inkward(level, cut):
        for t2 in (t - mode.step / 2, t + mode.step / 2):
            l2 = read(t2)
            if l2 is not None and sc.inkward(l2, cut):
                t, level = t2, l2
                break
        else:
            return None
    return _edges(read, t, level, paper, paper, cut, reach, halvings, mode)


def _edges(
    read: Callable[[float], int | None],
    t: float,
    level: int,
    paper_lo: int,
    paper_hi: int,
    cut: float,
    reach: float,
    halvings: int,
    mode: Mode,
) -> Line:
    """The line through ink ``level`` at ``t`` from its two edges (``edge``) within ``reach``, where
    the readings cross ``cut``, paper taken to read ``paper_lo`` and ``paper_hi`` at the reach's ends."""
    lo = edge(read, t, level, t - reach, paper_lo, cut, halvings, mode)
    hi = edge(read, t, level, t + reach, paper_hi, cut, halvings, mode)
    if lo is None or hi is None:
        a, b = t - reach if lo is None else lo, t + reach if hi is None else hi
        return Line((a + b) / 2, math.inf)
    return Line((lo + hi) / 2, hi - lo)


def search(
    read: Callable[[float], int | None],
    guess: float,
    reach: float,
    paper: int | None,
    width: tuple[float, float],
    edge_reach: float,
    halvings: int,
    mode: Mode = TB63_MODE,
) -> Line | None:
    """The first line of ``width`` within ``reach`` of ``guess``, readings ``mode.step`` apart from the
    guess outwards, nearest first; a line of the wrong width is passed over. Readings are judged against
    ``paper``, blank paper's level beside the mark; on the debug sensor, ``own_search``."""
    if mode.own:
        return own_search(read, guess, reach, width, edge_reach, mode)
    sc = mode.scale
    n = math.floor(reach / mode.step + 1e-9)
    order = [0.0, *(k * s * mode.step for k in range(1, n + 1) for s in (1, -1))]
    passed: list[tuple[float, float]] = []
    base = sc.nominal_paper if paper is None else paper
    cut = sc.halfway(base)
    levels: list[int | None] = []

    def tracked(t: float) -> int | None:
        level = read(t)
        levels.append(level)
        return level

    for off in order:
        if len(levels) >= mode.blind and not any(v is not None and not sc.inkward(v, cut) for v in levels):
            return None  # nothing here reads as paper: no line can be told from it
        t = guess + off
        if any(a <= t <= b for a, b in passed):
            continue
        level = tracked(t)
        if not hit(level, paper, mode):
            continue
        assert level is not None
        found = line(tracked, t, level, sc.paper_under(base, level), edge_reach, halvings, mode)
        if found is None:
            continue
        if width[0] <= found.width <= width[1]:
            return found
        half = edge_reach if math.isinf(found.width) else found.width / 2
        passed.append((found.centre - half, found.centre + half))
    return None


def _cross(p: tuple[float, float], d: tuple[float, float], q: tuple[float, float], e: tuple[float, float]):
    """Where the line through ``p`` along ``d`` meets the line through ``q`` along ``e``."""
    den = d[0] * e[1] - d[1] * e[0]
    s = ((q[0] - p[0]) * e[1] - (q[1] - p[1]) * e[0]) / den
    return p[0] + s * d[0], p[1] + s * d[1]


def _unit(a: tuple[float, float], b: tuple[float, float]) -> tuple[float, float]:
    dx, dy = b[0] - a[0], b[1] - a[1]
    n = math.hypot(dx, dy)
    return dx / n, dy / n


def fit_lines(
    frame: Frame,
    left_edge: tuple[float, float],
    top_edge: tuple[float, float],
    upright_bl: tuple[float, float],
    level_bl: tuple[float, float],
    level_tr: tuple[float, float],
    upright_tr: tuple[float, float],
) -> Fit:
    """The page's fit from points (x, y, machine mm) on the marks' lines, as the firmware builds its
    frame (cameo-re NOTES.md, "Origin and model"): the page's left edge runs through the square's
    left edge and the bottom-left L's upright leg, its top edge through the square's top edge and
    the top-right L's level leg; the far corners are where the other two legs meet those."""
    down = _unit(left_edge, upright_bl)
    across = _unit(top_edge, level_tr)
    origin = _cross(left_edge, down, top_edge, across)
    bl = _cross(left_edge, down, level_bl, across)
    tr = _cross(top_edge, across, upright_tr, down)
    w, h = frame.width, frame.height
    return Fit(
        (frame.inset, frame.top),
        origin,
        ((tr[0] - origin[0]) / w, (tr[1] - origin[1]) / w),
        ((bl[0] - origin[0]) / h, (bl[1] - origin[1]) / h),
    )


def judge(fit: Fit, scale: tuple[float, float] = (1.0, 1.0), limits: Limits = TB63_LIMITS) -> str | None:
    """Why the fit can't be the sheet's: its edges not square to each other, or the marks not as
    far apart as printed, ``scale`` (across, down) being what a printed mm measures in the frame the
    readings were in. ``limits``: ((lowest, highest) degrees off square, fraction of stretch either
    way). None when it can be."""
    (ax, ay), (dx, dy) = fit.across, fit.down
    off_square = 90 - math.degrees(math.atan2(ax * dy - ay * dx, ax * dx + ay * dy))
    (lo, hi), most = limits
    if not lo <= off_square <= hi:
        return (
            f"its left edge comes out {off_square:.2f}° off square to its top edge ({lo:g}° to {hi:g}° pass)"
        )
    for name, (vx, vy), k in (("across", fit.across, scale[0]), ("down", fit.down, scale[1])):
        stretch = math.hypot(vx, vy) / k - 1
        if abs(stretch) > most:
            more = "further apart" if stretch > 0 else "closer"
            return f"the marks come out {abs(stretch) * 100:.2f} % {more} {name} than printed"
    return None


def square_side(
    read: Callable[[float], int | None], t: float, level: int, paper: int, mode: Mode = TB63_MODE
) -> float | None:
    """The square's middle along one axis, from ``t`` inside it: its far edge (right, or bottom),
    past which only blank paper lies on every sheet, then its near one within FAR_EDGE of where
    the 5 mm square puts it. Past the near edge lies the paper's own edge, which a pouch reads as
    dark as ink, as close as 3.5 mm on the first 3x3 layout: when no reading there comes out
    paper, the near edge is taken from the square's size. None when the far edge isn't found
    (the ink runs on: a pouch's band, a card), or the near one isn't where the size says. TB63 only: on
    the debug sensor, ``own_square_side``."""
    cut = mode.scale.halfway(paper)
    if not mode.scale.inkward(level, cut):
        return None
    far = edge(read, t, level, t + SQUARE_EDGE, paper, cut, mode.square_halvings, mode)
    if far is None:
        return None
    guess = far - proof.SQUARE
    near = edge(read, guess + FAR_EDGE, level, guess - FAR_EDGE, paper, cut, mode.far_halvings, mode)
    return (guess + far) / 2 if near is None else (near + far) / 2


# --- the debug sensor (a2): every mark against its own ink and paper, read on this load --------------


class Row:
    """The a2 readings along one row across a mark, each place read once and kept, so that every edge
    measured along the row uses all of them. A place that gave no reading is unknown: whatever needed
    it fails, and nothing stands in for it as ink or as paper."""

    def __init__(self, read: Callable[[float], int | None]):
        self.read = read
        self.at: dict[float, int | None] = {}

    def __call__(self, t: float) -> int | None:
        k = round(t, 3)
        if k not in self.at:
            self.at[k] = self.read(k)
        return self.at[k]


def crossing(
    row: Row, ink_t: float, paper_t: float, cut: Callable[[float], float], gap: float
) -> float | None:
    """Where the readings along ``row`` first rise past ``cut`` going from ``ink_t`` (on the mark) to
    ``paper_t`` (past its edge): the two readings either side are halved to within ``gap`` of each other,
    then interpolated between. None when no reading on the way rises past it, the one at ``ink_t``
    already does, or one on the way is unknown."""
    ink_t, paper_t = round(ink_t, 3), round(paper_t, 3)  # as the row keeps its places
    way = 1 if paper_t > ink_t else -1
    if row(ink_t) is None or row(paper_t) is None:
        return None
    while True:
        on = sorted(
            ((u, v) for u, v in row.at.items() if 0 <= (u - ink_t) * way <= (paper_t - ink_t) * way + 1e-9),
            key=lambda uv: (uv[0] - ink_t) * way,
        )
        before = None
        for u, v in on:
            if v is None:
                return None
            if v > cut(u):
                break
            before = (u, v)
        else:
            return None
        if before is None:
            return None
        (u0, v0), (u1, v1) = before, (u, v)
        if abs(u1 - u0) <= gap + 1e-9:
            d0, d1 = v0 - cut(u0), v1 - cut(u1)
            return u0 + (u1 - u0) * -d0 / (d1 - d0)
        if row((u0 + u1) / 2) is None:
            return None


def own_line(read: Callable[[float], int | None] | Row, t: float) -> Line | None:
    """The line through or near ``t`` on the debug sensor (a2): the reading at its middle and the paper
    OWN_SIDE either side, and each edge where the readings cross halfway between that middle and the
    paper, its level running in a line from one side to the other, so that a sheet reading brighter on
    one side moves neither edge. Measured again about the middle that gives until it moves under
    RECENTRE, at most LINE_PASSES times: a middle reading a quarter of a millimetre off puts one side's
    paper in the line's blur. None when the paper on either side stands under A2_CONTRAST over the
    middle (nothing stands out there) or under BALANCE of the other side's, an edge isn't found, a
    reading is unknown, or it won't settle."""
    row = read if isinstance(read, Row) else Row(read)
    c = t
    for _ in range(LINE_PASSES):
        m, a, b = row(c), row(c - OWN_SIDE), row(c + OWN_SIDE)
        if m is None or a is None or b is None:
            return None
        if min(a, b) - m < sensing.A2_CONTRAST or min(a, b) - m < BALANCE * (max(a, b) - m):
            return None

        def cut(u: float, a: int = a, b: int = b, c: float = c, m: int = m) -> float:
            return (a + (b - a) * (u - c + OWN_SIDE) / (2 * OWN_SIDE) + m) / 2

        lo = crossing(row, c, c - OWN_SIDE, cut, GAP)
        hi = crossing(row, c, c + OWN_SIDE, cut, GAP)
        if lo is None or hi is None:
            return None
        middle = (lo + hi) / 2
        if abs(middle - c) <= RECENTRE:
            return Line(middle, hi - lo, m, (a + b) / 2)
        c = middle
    return None


def own_search(
    read: Callable[[float], int | None],
    guess: float,
    reach: float,
    width: tuple[float, float],
    edge_reach: float,
    mode: Mode = TB63_MODE,
) -> Line | None:
    """``search`` on the debug sensor: readings ``mode.step`` apart from ``guess`` outwards, nearest
    first, and the first line of ``width`` (``own_line``) within ``reach``. A reading is measured as a
    line once no reading a step either side is darker, and a reading within ``edge_reach`` on each side
    stands A2_CONTRAST over it (or that side lies past the reach): a line is measured from its darkest
    reading, never its flank, and paper read on a dim patch, however dim, stands over a line on it. A
    reading whose neighbours aren't read yet waits for them. A line of the wrong width is passed over."""
    step = mode.step
    n = math.floor(reach / step + 1e-9)
    order = [0, *(k * s for k in range(1, n + 1) for s in (1, -1))]  # in steps from the guess
    span = math.floor(edge_reach / step + 1e-9)
    row = Row(read)
    taken: dict[int, int | None] = {}
    tried: set[int] = set()
    passed: list[tuple[float, float]] = []

    def at(k: int) -> float:
        return guess + k * step

    def in_passed(k: int) -> bool:
        return any(a <= at(k) <= b for a, b in passed)

    def candidate(k: int) -> bool | None:
        """True: measure it; False: never; None: not yet (a neighbour isn't read)."""
        v = taken[k]
        if v is None:
            return False
        for j in (k - 1, k + 1):
            if abs(j) > n or in_passed(j):
                continue
            if j not in taken:
                return None
            if taken[j] is None or taken[j] < v:
                return False
        for side in (-1, 1):
            near = [j for j in range(k + side, k + side * (span + 1), side) if abs(j) <= n]
            if any(taken.get(j) is not None and taken[j] - v >= sensing.A2_CONTRAST for j in near):
                continue
            if any(j not in taken for j in near):
                return None
            if near:
                return False
        return True

    for k in order:
        if in_passed(k):
            continue
        taken[k] = row(at(k))
        for j in sorted(taken, key=lambda j: (abs(j), -j)):
            if j in tried or in_passed(j):
                continue
            if candidate(j) is not True:
                continue
            tried.add(j)
            found = own_line(row, at(j))
            if found is None:
                continue
            if width[0] <= found.width <= width[1]:
                return found
            passed.append((found.centre - found.width / 2, found.centre + found.width / 2))
    return None


def own_square(read: Callable[[float], int | None] | Row, c: float) -> float | None:
    """The square's middle along one axis on the debug sensor, measured about ``c``: four readings
    PLATEAU either side of each edge the square's size puts there, its ink just inside each and the
    paper just past it; paper's level runs in a line between the two paper readings and ink's between the
    two ink readings, and each edge lies where the readings cross halfway between them, so a sheet that
    reads brighter on one side of the square, or with glare added, moves neither edge. Measured again
    about the middle that gives until it moves under SQUARE_RECENTRE, at most SQUARE_PASSES times. A side
    whose paper stands under A2_CONTRAST over its ink, or under BALANCE of the other side's, has no edge
    of the square between its two readings (both on the square, both off it, or its paper on the pouch's
    band): the middle goes where the other side's edge and the square's size put it, and is measured
    again there; it is never taken from the size. None when neither side has an edge, the square
    measures outside SQUARE_WIDTH, a reading is unknown, or it won't settle."""
    row = read if isinstance(read, Row) else Row(read)
    h = proof.SQUARE / 2
    for _ in range(SQUARE_PASSES):
        places = (c - h - PLATEAU, c - h + PLATEAU, c + h - PLATEAU, c + h + PLATEAU)
        pl, il, ir, pr = (row(u) for u in places)
        if pl is None or il is None or ir is None or pr is None:
            return None
        dl, dr = pl - il, pr - ir  # each side's depth: its paper over its ink
        left = dl >= sensing.A2_CONTRAST and dl >= BALANCE * dr
        right = dr >= sensing.A2_CONTRAST and dr >= BALANCE * dl
        if left and right:

            def cut(u: float, pl=pl, il=il, ir=ir, pr=pr, p0=places[0], i0=places[1]) -> float:
                paper = pl + (pr - pl) * (u - p0) / (proof.SQUARE + 2 * PLATEAU)
                ink = il + (ir - il) * (u - i0) / (proof.SQUARE - 2 * PLATEAU)
                return (paper + ink) / 2

            lo = crossing(row, places[1], places[0], cut, GAP)
            hi = crossing(row, places[2], places[3], cut, GAP)
        else:  # one side only: its own paper and ink, to find where the square's middle lies
            lo = crossing(row, places[1], places[0], lambda _u, v=(pl + il) / 2: v, GAP) if left else None
            hi = crossing(row, places[2], places[3], lambda _u, v=(pr + ir) / 2: v, GAP) if right else None
        if lo is not None and hi is not None:
            if not SQUARE_WIDTH[0] <= hi - lo <= SQUARE_WIDTH[1]:
                return None
            middle = (lo + hi) / 2
            if abs(middle - c) <= SQUARE_RECENTRE:
                return middle
            c = middle
        elif hi is not None:
            c = hi - h
        elif lo is not None:
            c = lo + h
        else:
            return None
    return None


def own_square_side(read: Callable[[float], int | None], t: float, level: int | None) -> float | None:
    """``square_side`` on the debug sensor, from ``level`` read at ``t``: the paper SQUARE_EDGE on, past
    the square's far edge on every sheet when ``t`` lies on it, says whether ``level`` stands out at all
    (A2_CONTRAST), and halving to halfway between the two puts the far edge roughly (ROUGH_GAP). From
    there ``own_square`` measures the square, about where that edge and its size put its middle. A
    first reading in the blur just past the square's edge puts that rough edge a millimetre or two out,
    and the readings about the middle it gives then lie on the square on one side: ``own_square``
    moves to them and measures again, where until 2026-12-14 the near edge came from the square's size
    and the fit went a millimetre off. None when nothing stands out, or the square isn't found."""
    if level is None:
        return None
    row = Row(read)
    row.at[round(t, 3)] = level
    far = row(t + SQUARE_EDGE)
    if far is None or far - level < sensing.A2_CONTRAST:
        return None
    rough = crossing(row, t, t + SQUARE_EDGE, lambda _u: (level + far) / 2, ROUGH_GAP)
    if rough is None:
        return None
    return own_square(row, rough - proof.SQUARE / 2)


class Spent(Exception):
    """An a2 survey read a mark A2_BUDGET times without finding it."""


def _own_square(
    sq: Callable[[str, str, float], Callable[[float], int | None]],
    gx: float,
    gy: float,
    grid: list[tuple[float, float]],
) -> tuple[float, float, float] | None:
    """The square on the debug sensor, from where it is expected (``gx``, ``gy``) and then each start
    of ``grid`` round it: its middle across (``own_square_side``) on the start's row, then down that
    middle's column, and across again through the middle row when the start's row lay SQUARE_ROW or
    more off it, where its blurred top or bottom edge reads paler. (across, the row it was measured on,
    down), or None."""
    for dx, dy in grid:
        hy, hx = gy + dy, gx + dx
        read = sq("the square across", "x", hy)
        across = own_square_side(read, hx, read(hx))
        if across is None:
            continue
        down_at = sq("the square down", "y", across)
        down = own_square_side(down_at, hy, down_at(hy))
        if down is None:
            continue
        row = hy
        if abs(down - hy) > SQUARE_ROW:
            again = own_square(sq("the square across", "x", down), across)
            if again is None:
                continue
            across, row = again, down
        return across, row, down
    return None


def survey(
    frame: Frame,
    read_at: Read,
    where: Where,
    log: SessionLog,
    paper: Callable[[str], int | None] | None = None,
    limits: Limits | None = None,
    mode: Mode = TB63_MODE,
) -> Fit:
    """Find the square and both edges of each L's legs with the sensor, starting where ``where``
    expects each, and fit the page to them. On TB63, ``paper(mark)`` is blank paper's level beside that
    mark (``sensing.Flatness.paper_at``); the debug sensor (``Mode.own``) takes none, every mark measured
    against what is read round it in the survey itself. ``limits``: the fit's (``judge``), TB63_LIMITS or
    A2_LIMITS by the mode when None. Raises CutError naming the mark it couldn't find (on a2, also after
    A2_BUDGET readings at it), or the fit's flaw."""
    if mode.own and paper is not None:
        raise ValueError("the debug sensor's survey judges every mark against its own paper: no paper")
    paper_of = paper or (lambda mark: None)
    limits = limits or (A2_LIMITS if mode.own else TB63_LIMITS)
    count = [0]
    spent: dict[str, int] = {}

    def at(mark: str, what: str, axis: str, fixed: float) -> Callable[[float], int | None]:
        def read(t: float) -> int | None:
            if mode.own and spent.get(mark, 0) >= A2_BUDGET[mark]:
                raise Spent(mark)
            y, x = (fixed, t) if axis == "x" else (t, fixed)
            level = read_at(y, x)
            count[0] += 1
            spent[mark] = spent.get(mark, 0) + 1
            log("survey", mark=mark, what=what, x=round(x, 3), y=round(y, 3), level=level)
            return level

        return read

    def missing(mark: str, what: str, where_: tuple[float, float], reach: float) -> CutError:
        y, x = where_
        return CutError(
            f"Couldn't find {sensing.mark_name(mark)}. Nothing was cut.\n"
            "Check it printed cleanly and the sheet lies flat at that corner, then try again.",
            f"the sensor found no {what} within {reach:g} mm of {y:.1f} mm down, {x:.1f} mm in, where the "
            "other marks put it",
        )

    def gave_up(mark: str, where_: tuple[float, float]) -> CutError:
        y, x = where_
        return CutError(
            f"Couldn't find {sensing.mark_name(mark)}. Nothing was cut.\n"
            "Check it printed cleanly and the sheet lies flat at that corner, then try again.",
            f"the sensor read {A2_BUDGET[mark]} times near {y:.1f} mm down, {x:.1f} mm in without finding "
            f"the {mark} mark, its readings' budget",
        )

    # The square: its middle where expected, else a grid round it; both edges across, then down.
    x0, y0 = frame.inset, frame.top
    half = proof.SQUARE / 2
    gy, gx = where(x0 + half, y0 + half)
    sq_paper = paper_of("top-left")
    found = None
    # Every reading round the square, for BLIND: none of them paper means the sheet no longer reads
    # as it did before the scan (2026-11-01: Gisa's paper beside the square read 135-141 before it
    # and 197-224 after, the 125 µm pouch lifted), and no square can be told from it.
    seen: list[int | None] = []
    sc = mode.scale

    def sq(what: str, axis: str, fixed: float) -> Callable[[float], int | None]:
        read = at("top-left", what, axis, fixed)

        def tracked(t: float) -> int | None:
            level = read(t)
            seen.append(level)
            return level

        return tracked

    grid = sorted(
        ((a * SQUARE_HUNT, b * SQUARE_HUNT) for a in (-1, 0, 1) for b in (-1, 0, 1)),
        key=lambda d: (math.hypot(*d), d[1], d[0]),
    )
    if mode.own:  # each reading judged against what is read round it, on this load
        try:
            found = _own_square(sq, gx, gy, grid)
        except Spent:
            raise gave_up("top-left", (gy, gx)) from None
        grid = []
    else:
        blank_below = sc.halfway(sc.nominal_paper if sq_paper is None else sq_paper)
    for dx, dy in grid:
        if len(seen) >= mode.blind and not any(
            v is not None and not sc.inkward(v, blank_below) for v in seen
        ):
            raise sensing.press_down(
                ["top-left"],
                f"blank paper round the square reads {min(v for v in seen if v is not None)}-"
                f"{max(v for v in seen if v is not None)}, like ink, where it read "
                f"{'paper' if sq_paper is None else sq_paper} before the scan",
            )
        hy, hx = gy + dy, gx + dx
        level = sq("the square", "x", hy)(hx)
        if not hit(level, sq_paper, mode):
            continue
        assert level is not None
        base = sc.nominal_paper if sq_paper is None else sc.paper_under(sq_paper, level)
        across = square_side(sq("the square across", "x", hy), hx, level, base, mode)
        if across is None:
            continue
        down = square_side(sq("the square down", "y", across), hy, level, base, mode)
        if down is None:
            continue
        found = (across, hy, down)
        break
    if found is None:
        raise missing("top-left", "square", (gy, gx), SQUARE_HUNT + half)
    cx, row, cy = found
    left_edge, top_edge = (cx - half, row), (cx, cy - half)

    # Where the rest should be: ``where`` moved onto the square, then turned about it.
    shift = (cx - gx, cy - gy)
    turn = [0.0]

    def expect(px: float, py: float) -> tuple[float, float]:
        y, x = where(px, py)
        x, y = x + shift[0], y + shift[1]
        c, s = math.cos(turn[0]), math.sin(turn[0])
        u, v = x - cx, y - cy
        return cy + u * s + v * c, cx + u * c - v * s

    def upright(mark: str, row: float, x: float, reach: float) -> tuple[float, float] | None:
        got = search(
            at(mark, "upright leg", "x", row),
            x,
            reach,
            paper_of(mark),
            LEG_WIDTH,
            LEG_EDGE,
            mode.leg_halvings,
            mode,
        )
        return None if got is None else (got.centre, row)

    def level(mark: str, col: float, y: float, reach: float) -> tuple[float, float] | None:
        got = search(
            at(mark, "level leg", "y", col),
            y,
            reach,
            paper_of(mark),
            LEG_WIDTH,
            LEG_EDGE,
            mode.leg_halvings,
            mode,
        )
        return None if got is None else (col, got.centre)

    along = frame.length / 2

    def ell(mark: str, upright_first: bool, reach: float) -> tuple[tuple[float, float], tuple[float, float]]:
        """The L's (upright, level) leg points. One leg is looked for halfway along it where expected,
        ``reach`` either side, and missing there, the other, LOST_REACH either side. The leg found
        puts the other within its own length: the other's column or row, and the corner at one end."""
        _, (i, j), (sx, sy) = next(m for m in proof.L_MARKS if m[0] == mark)
        cx_, cy_ = x0 + i * frame.width, y0 + j * frame.height
        uy, ux = expect(cx_, cy_ + sy * along)
        ly, lx = expect(cx_ + sx * along, cy_)
        within = along + 0.5 if not mode.own else min(along + 0.5, mode.lost_reach)
        for first in (upright_first, not upright_first):
            r = reach if first == upright_first else mode.lost_reach
            if first:
                up = upright(mark, uy, ux, r)
                if up is None:
                    continue
                col, row = up[0] + sx * along, up[1] - sy * along
                lv = level(mark, col, row, within)
                if lv is None:
                    raise missing(mark, f"{mark} L's level leg", (row, col), within)
                return up, lv
            lv = level(mark, lx, ly, r)
            if lv is None:
                continue
            row, col = lv[1] + sy * along, lv[0] - sx * along
            up = upright(mark, row, col, within)
            if up is None:
                raise missing(mark, f"{mark} L's upright leg", (row, col), within)
            return up, lv
        raise missing(mark, f"{mark} L", (uy, ux), LOST_REACH)

    def ell_within(
        mark: str, upright_first: bool, reach: float
    ) -> tuple[tuple[float, float], tuple[float, float]]:
        try:
            return ell(mark, upright_first, reach)
        except Spent:
            _, (i, j), _ = next(m for m in proof.L_MARKS if m[0] == mark)
            raise gave_up(mark, expect(x0 + i * frame.width, y0 + j * frame.height)) from None

    ey, ex = expect(x0, y0 + frame.height - along)
    upright_bl, level_bl = ell_within("bottom-left", True, TILT_REACH)
    turn[0] = (ex - upright_bl[0]) / (ey - cy)  # found left of where expected: turned clockwise
    upright_tr, level_tr = ell_within("top-right", False, REACH)

    fit = fit_lines(frame, left_edge, top_edge, upright_bl, level_bl, level_tr, upright_tr)
    log(
        "surveyed",
        readings=count[0],
        square=[round(cx, 3), round(cy, 3)],
        upright_bl=[round(v, 3) for v in upright_bl],
        level_bl=[round(v, 3) for v in level_bl],
        level_tr=[round(v, 3) for v in level_tr],
        upright_tr=[round(v, 3) for v in upright_tr],
        origin=[round(v, 3) for v in fit.origin],
        across=[round(v, 6) for v in fit.across],
        down=[round(v, 6) for v in fit.down],
        turn=round(fit.turn(), 3),
    )
    (y0_, x0_), (y1_, x1_), (y2_, x2_) = (
        where(x0, y0),
        where(x0 + frame.width, y0),
        where(x0, y0 + frame.height),
    )
    scale = (math.hypot(x1_ - x0_, y1_ - y0_) / frame.width, math.hypot(x2_ - x0_, y2_ - y0_) / frame.height)
    flaw = judge(fit, scale, limits)
    if flaw:
        raise CutError(
            "The marks the sensor found don't line up, so it misread one. Nothing was cut.\n"
            "Check the sheet lies flat and the marks are clean, then try again.",
            f"the marks the sensor found don't fit together: {flaw}; cut-proxies --diagnose shows what the "
            "sensor sees at each mark",
        )
    return fit
