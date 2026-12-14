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
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from itertools import pairwise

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
# Those limits for readings taken through a frame a scan misread: they see the page through that
# frame's own unknown shear and stretch, which a misread of up to 10 mm makes 2.8° and 3.6 %.
THROUGH_SCAN = (3.0, 0.05)


@dataclass(frozen=True)
class Mode:
    """How a survey reads: which scale (``sensing.Scale``) and how fine it looks. TB63 takes 1.7-4.1 s
    a reading, so it looks coarsely and gives up early (``blind``); the debug sensor's a2 takes 0.19 s
    with its move, so it steps finer and runs each search its whole reach."""

    scale: sensing.Scale = sensing.TB63
    step: float = STEP
    blind: int = BLIND  # TB63: readings with none paper before a search gives up (not ``own``)
    leg_halvings: int = LEG_HALVINGS
    square_halvings: int = SQUARE_HALVINGS
    far_halvings: int = FAR_HALVINGS
    # every mark measured against its own darkest reading and the paper read beside it on this load,
    # and nothing read before the survey (``own_line``, ``own_search``, ``own_square_side``)
    own: bool = False


TB63_MODE = Mode()
# a2: legs read 1.1-1.25 mm wide at half level, so readings 0.5 mm apart always land on one; each leg
# edge to 0.16 mm by halving, then interpolated (2026-11-11: edges are sharp, repeating within 0.005 mm).
# The square: its far edge first to 0.75 mm, then each edge to 0.31 mm between readings PLATEAU either
# side of it, then interpolated.
# Every mark against its own ink and paper, read on this load (``own_line``, ``own_search``,
# ``own_square_side``), and nothing read before the survey: a laminated sheet's brightness moves by
# half from patch to patch, ink with it, and the patches move with every reload. The quiet point read
# beside each mark before the survey, and A2_INK, measured on one sheet, put a faint leg's halfway
# level anywhere from above its paper to just over its darkest reading: on 2026-12-13 legs at 0.55-0.7
# of their paper never reached it and were passed by; on 2026-12-14 Kelsien's top-right legs (0.53-0.7)
# crossed it by 6-16 levels, measured 0.02-0.35 mm wide, and were passed by too, three times, the
# search taking the paper's edge for one of them once. The square, measured halfway to the quiet point
# above it, came out 0.26-0.45 mm narrower than the next try on six sheets whose paper round the square
# read 0.56-0.83 of that point (docs/lessons.md, 2026-12-14). No search gives up early on a2 (``blind``
# is TB63's): what reads as paper is only known against the paper beside it, and blank paper on a dim
# patch reads as low as ink on a bright one, so a search runs its reach, at most 29 readings and 6 s.
A2_MODE = Mode(sensing.A2_SCALE, step=0.5, leg_halvings=3, square_halvings=3, far_halvings=3, own=True)
# mm from the square's edge to the readings its own ink and paper are taken from (``own_square_side``):
# an edge goes from paper to ink in about a millimetre, 1.25 mm with the spot blurred by half again (a
# sheet lifting off the mat), and the paper's own edge lies 3.5 mm or more from the square on every sheet.
PLATEAU = sensing.OUTSIDE_SQUARE
OWN_SIDE = sensing.SIDE
# mm a leg's middle may lie from its darkest reading before its paper is read again either side of it
RECENTRE = 0.05


@dataclass(frozen=True)
class Line:
    """A mark's line found across one axis: its centre and width, mm, along that axis."""

    centre: float
    width: float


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
    infinite width, so it is passed over as too wide. On the debug sensor, ``own_line``."""
    if mode.own:
        return own_line(read, t, level, halvings, mode)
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


def own_line(
    read: Callable[[float], int | None], t: float, level: int, halvings: int, mode: Mode
) -> Line | None:
    """``line`` on the debug sensor, against what this line reads on this load: blank paper read
    OWN_SIDE either side of it (SIDE, where the check reads a faint leg's paper), and its edges where the
    readings cross halfway between that paper and its own darkest reading, each within OWN_SIDE
    (``own_edge``). Where ``level`` isn't ink against the palest of the two (``sensing.check_ink``) the
    readings half a STEP either side are read too, and the darkest stands in, with the paper read again
    either side of it. None when the darkest isn't under A2_FAINT of that paper: nothing stands out
    there. Where both sides read as blank paper (each at least A2_CHECK_PAPER of the palest), paper's
    level runs in a line between them and halfway follows it, so a sheet that reads brighter on one side
    of the leg doesn't move it (in the simulator a slope of 50 % over 10 mm moved a leg 0.05 mm, a faint
    one 0.19 mm, with the palest standing for both); otherwise the palest stands for both, as a side on
    the pouch's band or the paper's edge says nothing of the paper by the leg. The darkest reading lies
    up to a quarter of a step off the leg's middle, which puts one side's paper reading in the leg's
    blur: where the edges put the middle more than RECENTRE from it, the paper is read again either side
    of the middle and the edges taken again from the readings already made (``crossing``); on a clean
    simulated leg that took the error from 0.04 mm to under 0.01. Replayed on profiles fitted to the
    133 logged runs that cut, a leg's centre comes out within 0.03 mm of where the run put it (95th
    percentile). Until 2026-12-14 the paper was read 1.75 mm out, and on the 3x3 sheet, where that
    reading lies 1.25 mm from the quiet point inside the L, a patch on the quiet point moved the
    simulated fit by up to 0.13 mm."""
    seen = [(t, level)]  # every reading of this line, for its edges against paper read again

    def rd(u: float) -> int | None:
        v = read(u)
        if v is not None:
            seen.append((u, v))
        return v

    def paper_by(c: float) -> tuple[float, float, int, int, int] | None:
        """The paper OWN_SIDE either side of ``c``: where, what each read, and the palest."""
        a, b = c - OWN_SIDE, c + OWN_SIDE
        sides = [rd(a), rd(b)]
        palest = max((v for v in sides if v is not None), default=None)
        if palest is None:
            return None
        lo, hi = (palest if v is None else v for v in sides)
        return a, b, lo, hi, palest

    got = paper_by(t)
    if got is None:
        return None
    if not sensing.check_ink(level, got[4]):
        t0 = t
        for t2 in (t - mode.step / 2, t + mode.step / 2):
            l2 = rd(t2)
            if l2 is not None and l2 < level:
                t, level = t2, l2
        if t != t0:  # the paper either side of the darker reading
            got = paper_by(t)
            if got is None:
                return None
    if not level < sensing.A2_FAINT * got[4]:
        return None

    def halfway(a: float, b: float, lo: int, hi: int, paper: int) -> Callable[[float], float]:
        sloped = min(lo, hi) >= sensing.A2_CHECK_PAPER * paper

        def blank(m: float) -> float:
            return lo + (hi - lo) * (m - a) / (b - a) if sloped else paper

        share = level / blank(t)
        return lambda m: blank(m) * (1 + share) / 2

    a, b, lo, hi, _ = got
    cut = halfway(*got)
    e_lo = own_edge(rd, t, level, a, lo, cut, halvings)
    e_hi = own_edge(rd, t, level, b, hi, cut, halvings)
    if e_lo is None or e_hi is None:
        x, y = a if e_lo is None else e_lo, b if e_hi is None else e_hi
        return Line((x + y) / 2, math.inf)
    c = (e_lo + e_hi) / 2
    if abs(c - t) > RECENTRE:
        # The darkest reading lay off the line's middle, so one side's paper reading lay nearer the line
        # and read some of its ink: the paper again either side of the middle, and each edge where the
        # readings already taken cross halfway to it.
        again = paper_by(c)
        if again is not None:
            cut = halfway(*again)
            e_lo = crossing(seen, cut, t, -1) or e_lo
            e_hi = crossing(seen, cut, t, 1) or e_hi
    return Line((e_lo + e_hi) / 2, e_hi - e_lo)


def crossing(
    readings: list[tuple[float, int]], cut: Callable[[float], float], t: float, way: int
) -> float | None:
    """Where ``readings`` (place, level) first cross ``cut`` going ``way`` (+1 or -1) from ink at ``t``,
    interpolated between the two either side. None when none does."""
    side = sorted((u, v) for u, v in readings if (u - t) * way >= 0)
    if way < 0:
        side.reverse()
    for (u0, v0), (u1, v1) in pairwise(side):
        d0, d1 = v0 - cut(u0), v1 - cut(u1)
        if d0 <= 0 < d1:
            return u0 + (u1 - u0) * -d0 / (d1 - d0)
    return None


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
        return own_search(read, guess, reach, width, edge_reach, halvings, mode)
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


def own_search(
    read: Callable[[float], int | None],
    guess: float,
    reach: float,
    width: tuple[float, float],
    edge_reach: float,
    halvings: int,
    mode: Mode,
) -> Line | None:
    """``search`` on the debug sensor, against what this load reads round each reading. A reading is
    measured as a line (``own_line``) once it reads under A2_FAINT of the palest reading taken within
    ``edge_reach`` of it, and no darker than the readings a step either side of it, once those are
    read: a line is judged against paper beside it however bright the sheet reads there, and measured
    from its darkest reading, not its flank. A reading taken before that paper was read is measured when
    it is: a faint leg reads 0.7 of its paper at its darkest and 0.8 half a millimetre off, so a search
    that starts on it reads no paper until it has passed it. Readings are measured nearest the guess
    first. Until 2026-12-14 the first reading was judged against the quiet point read beside the mark
    before the survey, and the search gave up after eight readings with none above halfway from A2_INK
    to that point: blank paper on a patch half as bright as the quiet point's read like ink there."""
    n = math.floor(reach / mode.step + 1e-9)
    order = [0, *(k * s for k in range(1, n + 1) for s in (1, -1))]  # in steps from the guess
    passed: list[tuple[float, float]] = []
    seen: list[tuple[float, int]] = []  # every reading this search took, the lines' own included
    taken: dict[int, int | None] = {}  # the search's own, by steps from the guess, in the order taken
    tried: set[int] = set()

    def tracked(t: float) -> int | None:
        level = read(t)
        if level is not None:
            seen.append((t, level))
        return level

    def in_passed(t: float) -> bool:
        return any(a <= t <= b for a, b in passed)

    def candidate(k: int, level: int) -> bool:
        t = guess + k * mode.step
        if level >= sensing.A2_FAINT * max(v for u, v in seen if abs(u - t) <= edge_reach):
            return False
        for j in (k - 1, k + 1):
            if abs(j) > n or in_passed(guess + j * mode.step):
                continue
            if j not in taken:
                return False  # not read yet: this may be the line's flank
            v = taken[j]
            if v is not None and v < level:
                return False
        return True

    for k in order:
        if in_passed(guess + k * mode.step):
            continue
        taken[k] = tracked(guess + k * mode.step)
        for j, lv in taken.items():
            if lv is None or j in tried or in_passed(guess + j * mode.step) or not candidate(j, lv):
                continue
            tried.add(j)
            found = own_line(tracked, guess + j * mode.step, lv, halvings, mode)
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


def judge(
    fit: Fit, scale: tuple[float, float] = (1.0, 1.0), limits: tuple[float, float] = (SQUARENESS, STRETCH)
) -> str | None:
    """Why the fit can't be the sheet's: its edges not square to each other, or the marks not as
    far apart as printed, ``scale`` (across, down) being what a printed mm measures in the frame the
    readings were in. ``limits``: (degrees off square, fraction of stretch). None when it can be."""
    (ax, ay), (dx, dy) = fit.across, fit.down
    off_square = 90 - math.degrees(math.atan2(ax * dy - ay * dx, ax * dx + ay * dy))
    if abs(off_square) > limits[0]:
        return f"its left edge comes out {abs(off_square):.2f}° off square to its top edge"
    for name, (vx, vy), k in (("across", fit.across, scale[0]), ("down", fit.down, scale[1])):
        stretch = math.hypot(vx, vy) / k - 1
        if abs(stretch) > limits[1]:
            more = "further apart" if stretch > 0 else "closer"
            return f"the marks come out {abs(stretch) * 100:.1f} % {more} {name} than printed"
    return None


def square_side(
    read: Callable[[float], int | None], t: float, level: int, paper: int, mode: Mode = TB63_MODE
) -> float | None:
    """The square's middle along one axis, from ``t`` inside it: its far edge (right, or bottom),
    past which only blank paper lies on every sheet, then its near one within FAR_EDGE of where
    the 5 mm square puts it. Past the near edge lies the paper's own edge, which a pouch reads as
    dark as ink, as close as 3.5 mm on the first 3x3 layout: when no reading there comes out
    paper, the near edge is taken from the square's size. None when the far edge isn't found
    (the ink runs on: a pouch's band, a card), or the near one isn't where the size says."""
    cut = mode.scale.halfway(paper)
    if not mode.scale.inkward(level, cut):
        return None
    far = edge(read, t, level, t + SQUARE_EDGE, paper, cut, mode.square_halvings, mode)
    if far is None:
        return None
    guess = far - proof.SQUARE
    near = edge(read, guess + FAR_EDGE, level, guess - FAR_EDGE, paper, cut, mode.far_halvings, mode)
    return (guess + far) / 2 if near is None else (near + far) / 2


def own_edge(
    read: Callable[[float], int | None],
    ink_t: float,
    ink: int,
    paper_t: float,
    paper: int,
    cut: Callable[[float], float],
    halvings: int,
) -> float | None:
    """``edge`` between ``ink`` read at ``ink_t`` and ``paper`` read at ``paper_t``, where the readings
    cross ``cut``, a level that may change along the way (``own_line``, ``own_square_side``): halved
    ``halvings`` times, then interpolated between the two readings either side. None when a reading
    fails, or neither ``paper`` nor any reading on the way comes out above the cut: the ink runs on, or
    something as dark lies at ``paper_t``, and this is no edge of the line looked for."""
    di, dp = ink - cut(ink_t), paper - cut(paper_t)
    bounded = dp > 0
    for _ in range(halvings):
        mid = (ink_t + paper_t) / 2
        level = read(mid)
        if level is None:
            return None
        if level <= cut(mid):
            ink_t, di = mid, level - cut(mid)
        else:
            paper_t, dp, bounded = mid, level - cut(mid), True
    if not bounded:
        return None
    if dp <= di:
        return (ink_t + paper_t) / 2
    return ink_t + min(1.0, max(0.0, -di / (dp - di))) * (paper_t - ink_t)


def own_square_side(
    read: Callable[[float], int | None], t: float, level: int | None, mode: Mode
) -> float | None:
    """``square_side`` on the debug sensor, against what the square and the paper round it read on this
    load. The paper past the far edge (``SQUARE_EDGE`` on, blank on every sheet) says whether ``level``,
    at ``t``, stands out at all (under A2_FAINT of it), and halving to halfway between the two finds the
    far edge to ``mode.square_halvings``. Then four readings PLATEAU either side of each edge, the near
    one where the square's size puts it: the square's ink just inside each edge and the paper just past
    it. Paper's level runs in a line between the two paper readings, ink is the same share of it as
    those two ink readings are, and each edge lies where the readings cross halfway between the two
    (``own_edge``, each to ``mode.far_halvings``): a sheet that reads brighter on one side of the square,
    ink and paper alike, moves neither edge. Paper past the near edge that reads under A2_CHECK_PAPER of
    the paper past the far edge isn't blank paper (the pouch's band against the square), and the near
    edge is taken from the square's size, as ``square_side`` does; the check after the fit holds the
    paper round the square to the same share. None when nothing stands out, or the ink runs on past
    the far edge (a pouch's band, a card)."""
    if level is None:
        return None
    far_paper = read(t + SQUARE_EDGE)
    if far_paper is None or not level < sensing.A2_FAINT * far_paper:
        return None
    half = (level + far_paper) / 2
    rough = own_edge(read, t, level, t + SQUARE_EDGE, far_paper, lambda _: half, mode.square_halvings)
    if rough is None:
        return None
    guess = rough - proof.SQUARE
    fi, fo = read(rough - PLATEAU), read(rough + PLATEAU)
    ni, no = read(guess + PLATEAU), read(guess - PLATEAU)
    if fi is None or fo is None or not fi < sensing.A2_FAINT * fo:
        return None
    if ni is None or no is None or no < sensing.A2_CHECK_PAPER * fo or not ni < sensing.A2_FAINT * no:
        ni = no = None  # no blank paper past the near edge: the size places it
    a, b = guess - PLATEAU, rough + PLATEAU  # where the two paper readings lie

    def paper(m: float) -> float:
        return fo if no is None else no + (fo - no) * (m - a) / (b - a)

    shares = [fi / paper(rough - PLATEAU)] + ([] if ni is None else [ni / paper(guess + PLATEAU)])
    share = sum(shares) / len(shares)

    def cut(m: float) -> float:
        return paper(m) * (1 + share) / 2

    far = own_edge(read, rough - PLATEAU, fi, rough + PLATEAU, fo, cut, mode.far_halvings)
    if far is None:
        return None
    if ni is None or no is None:
        return far - proof.SQUARE / 2
    near = own_edge(read, guess + PLATEAU, ni, guess - PLATEAU, no, cut, mode.far_halvings)
    return far - proof.SQUARE / 2 if near is None else (near + far) / 2


def survey(
    frame: Frame,
    read_at: Read,
    where: Where,
    log: SessionLog,
    paper: Callable[[str], int | None] = lambda mark: None,
    limits: tuple[float, float] = (SQUARENESS, STRETCH),
    mode: Mode = TB63_MODE,
) -> Fit:
    """Find the square and both edges of each L's legs with the sensor, starting where ``where``
    expects each, and fit the page to them. ``paper(mark)`` is blank paper's level beside that mark
    (``sensing.Flatness.paper_at``); on the debug sensor (``Mode.own``) every mark is judged against what
    is read round it in the survey itself, and ``paper`` goes unused. Raises CutError naming the mark it
    couldn't find, or the fit's flaw (``judge``)."""
    count = [0]

    def at(mark: str, what: str, axis: str, fixed: float) -> Callable[[float], int | None]:
        def read(t: float) -> int | None:
            y, x = (fixed, t) if axis == "x" else (t, fixed)
            level = read_at(y, x)
            count[0] += 1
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

    # The square: its middle where expected, else a grid round it; both edges across, then down.
    x0, y0 = frame.inset, frame.top
    half = proof.SQUARE / 2
    gy, gx = where(x0 + half, y0 + half)
    sq_paper = paper("top-left")
    found = None
    # Every reading round the square, for BLIND: none of them paper means the sheet no longer reads
    # as it did before the scan (2026-11-01: Gisa's paper beside the square read 135-141 before it
    # and 197-224 after, the 125 µm pouch lifted), and no square can be told from it.
    seen: list[int | None] = []
    sc = mode.scale
    blank_below = sc.halfway(sc.nominal_paper if sq_paper is None else sq_paper)

    def sq(what: str, axis: str, fixed: float) -> Callable[[float], int | None]:
        read = at("top-left", what, axis, fixed)

        def tracked(t: float) -> int | None:
            level = read(t)
            seen.append(level)
            return level

        return tracked

    for dx, dy in sorted(
        ((a * SQUARE_HUNT, b * SQUARE_HUNT) for a in (-1, 0, 1) for b in (-1, 0, 1)),
        key=lambda d: (math.hypot(*d), d[1], d[0]),
    ):
        if (
            not mode.own
            and len(seen) >= mode.blind
            and not any(v is not None and not sc.inkward(v, blank_below) for v in seen)
        ):
            raise sensing.press_down(
                ["top-left"],
                f"blank paper round the square reads {min(v for v in seen if v is not None)}-"
                f"{max(v for v in seen if v is not None)}, like ink, where it read "
                f"{'paper' if sq_paper is None else sq_paper} before the scan",
            )
        hy, hx = gy + dy, gx + dx
        level = sq("the square", "x", hy)(hx)
        if mode.own:  # each reading judged against the paper past the square, on this load
            across = own_square_side(sq("the square across", "x", hy), hx, level, mode)
            if across is None:
                continue
            down_at = sq("the square down", "y", across)
            down = own_square_side(down_at, hy, down_at(hy), mode)
            if down is None:
                continue
            found = (across, hy, down)
            break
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
            paper(mark),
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
            paper(mark),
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
        within = along + 0.5
        for first in (upright_first, not upright_first):
            r = reach if first == upright_first else LOST_REACH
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

    ey, ex = expect(x0, y0 + frame.height - along)
    upright_bl, level_bl = ell("bottom-left", True, TILT_REACH)
    turn[0] = (ex - upright_bl[0]) / (ey - cy)  # found left of where expected: turned clockwise
    upright_tr, level_tr = ell("top-right", False, REACH)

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
