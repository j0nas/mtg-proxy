"""Reading the printed marks back with the machine's own sensor, after the scan.

The machine never says where it found the marks (cameo-re NOTES.md), so a misread only showed in
the cut: on 2026-10-25 one laminated 3x3 sheet registered "found" in a normal 11 s and cut shifted.
TB63 (protocol.sense) reads the light the spot under the head reflects. After the scan, a move goes
through the registered frame, so the head can be sent to where each mark should be and asked what
it sees: ink where the frame says a mark is, paper beside it. A frame that disagrees with the print
is a misread, found before the blade goes down.

``profiles`` was the first experiment (``cut-proxies --sense``): rows of readings across each mark's
edges. On a laminated 3x3 sheet (2026-10-25) ink read 255 every time, the most light TB63 can give
without the sensor passing half scale, and paper 151-242. Every mark read where the registered
frame put it, within 0.25 mm, and a 1 mm leg read 255 across its middle 0.5-0.75 mm.

``checks`` is what a cut reads before the blade goes down (``cut-proxies`` runs it unless told
not to): ink in the middle of the square and on each L leg's centre line, paper just outside the
square. A frame off by about half a millimetre or more fails it. A leg needs no paper reading: it
is 1 mm wide, so its centre reads paper once the frame is off by about 0.4 mm across it, and
nothing else printed comes within 3 mm of it. The 5 mm square needs its four. On the debug sensor
(a2), after the sensor's own fit, each mark is measured again where the fit puts it instead
(``measures``, ``driver.check_a2``).

``quiet`` is blank paper beside each mark, read before the scan where the placement found the
sheet: on TB63 it must read as paper, or the sheet lifts off the mat at that corner and an ink reading
at that mark would prove nothing (``Flatness``). On the debug sensor (a2) one reading can't tell that
from a dim patch of film: the readings are logged, and only one that came back as no number stops the
run, as the link it is (``no_reading``).
``lifts_by_square`` reads the same out of the check's paper readings beside the square, after the scan
(``LIFT``).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace

from .proof import L_MARKS, SQUARE
from .session import CutError, Frame

SQUARE_STEP = 0.5  # mm between readings across the 5 mm square
SQUARE_REACH = 2.5  # mm read past each of its edges
LEG_STEP = 0.25  # mm between readings across a 1 mm L leg
LEG_REACH = 2.0  # mm read either side of its centre line

INK = 250  # at or above: ink. Ink read 255 on 2026-10-25 (253 where the spot was half on it)
FULL = 255  # what TB63 gives over black ink, the most it gives (238-255 over the deck box's dim ink)
PAPER = 245  # at or below: paper. Paper read 151-242, 242 only half a mm from a leg
OUTSIDE_SQUARE = 1.25  # mm from the square's edge to its paper checks (it read 0.5 mm wide each side)
NUDGE = 0.25  # mm either side of a leg's centre line, read when the centre itself isn't ink
# A leg that reads no ink at all still passes as a faint one when it is a narrow dark line: CONTRAST
# above the paper SIDE mm away on both sides. On double-sided glossy (2026-10-26) a correctly placed
# leg peaked at 239 with paper at 91-132 beside it, while a scan latched onto the edge of a shadow
# read dark on one side only.
CONTRAST = 40
SIDE = 1.25
# Ink on paper that reads dark. On the paper deck box's sheet (Epson Premium Glossy 220 gsm in an
# 80 µm pouch, 2026-10-26) blank paper read 116-152 and the 5 mm square 238-255 inside it, where
# proxy paper reads 150-242 and ink 255: INK alone failed the square's middle at 242 and 246 on a
# sheet placed right. Beside a mark whose blank paper read as paper, ink is also anything DIM_INK
# above that paper, and paper only what reads below that (``thresholds``).
DIM_INK = 100


def thresholds(paper: int | None) -> tuple[int, int]:
    """(ink at or above, paper at or below) beside a mark whose blank paper read ``paper``: INK and
    PAPER, or lower where that paper reads dark enough (DIM_INK). None: no paper to go by."""
    if paper is None or paper > PAPER:
        return INK, PAPER
    ink = min(INK, paper + DIM_INK)
    return ink, min(PAPER, ink - 1)


# --- two scales: TB63 (ink high, 0-255) and the debug sensor's a2 (ink low, paper ~580) ------------
#
# The readings before the scan go through a ``Scale`` so that one body of logic (the placement, its
# hunt, the flatness check) serves both. TB63's judgments are the absolute numbers above. a2's are
# differences from the paper read beside the mark on the same load, never a level or a share of paper
# (``A2``, and the comment above A2_CONTRAST): the paper's level and the light added to it move from
# patch to patch and load to load.


class Tb63:
    """TB63 readings: ink 250-255, paper to 245 (the constants above)."""

    name = "TB63"
    nominal_paper = PAPER
    follows_paper = True  # an edge's paper is the palest reading taken there so far

    def blank(self, level: int | None) -> bool:
        """Reads as paper."""
        return level is not None and level <= PAPER

    def reads(self, level: int | None, paper: int | None = None) -> bool | None:
        """True ink, False paper, None neither (between, or no reading); ``paper`` is what blank paper
        beside the mark read (``thresholds``)."""
        if level is None:
            return None
        ink, blank_ = thresholds(paper)
        return True if level >= ink else False if level <= blank_ else None

    def dim(self, level: int | None, paper: int | None) -> bool:
        """Stands out from the paper but isn't ink: a dim square's reading, worth a second try."""
        return level is not None and paper is not None and level >= paper + CONTRAST

    def halfway(self, paper: int) -> float:
        """The level halfway from paper to full ink: an edge lies where readings cross it."""
        return (FULL + paper) / 2

    def cut(self, paper: int, ink: int) -> float:
        """The level an edge crosses: halfway from ``paper`` to full ink, not to ``ink``, a middle near
        the square's edge reading dim (``driver.locate``)."""
        return self.halfway(paper)

    def inkward(self, level: int, cut: float) -> bool:
        """``level`` lies on the ink side of ``cut``."""
        return level >= cut

    def paler(self, a: int, b: int) -> int:
        """The one that reads more like paper."""
        return min(a, b)

    def paper_under(self, paper: int, level: int) -> int:
        """The paper level to judge a dim ``level`` against: below it, so it stands out."""
        return min(paper, level - CONTRAST)

    def inkiest(self, levels: list[int]) -> int:
        """The reading most like ink."""
        return max(levels)

    def faint_line(self, peak: int, side: int | None, paper: int | None) -> bool:
        """A leg that reads ``peak`` at its darkest still passes as a faint narrow line when blank
        paper ``side`` SIDE mm off it reads as paper and ``peak`` beats it by CONTRAST."""
        return side is not None and self.reads(side, paper) is False and peak - side >= CONTRAST

    def lifted(self, level: int | None, reference: int | None) -> bool:
        """Blank paper beside a mark that reads like ink: the sheet lifts there."""
        return not self.blank(level) or (level is not None and level > UNREADABLE)

    def low_contrast(self, level: int | None, reference: int | None) -> bool:
        return self.blank(level) and level is not None and level > LOW_CONTRAST


# a2: higher is more light back, so paper is HIGH. Measured on a laminated glossy sheet at the light
# level in ``reading`` (2026-11-11, output/cut/a2-test3, a2-test4, g9-scale): blank paper 545-615, black
# ink and the 1 mm legs 65-160, the bare mat beside the pouch about 140, the pouch's border above the
# paper 616 (saturated), the ADC's top near 616. An edge goes from paper to ink in about a millimetre.
# Those levels belong to that sheet. A reading is clip(gain x reflectance + offset), and on laminated
# film both move from patch to patch and with every reload: gain by x0.4 to x1.5, and glare adds light to
# ink and paper alike (2026-12-14: one corner's blank paper read 217-259 on one load with its ink at 28-52,
# and clipped at 614-616 on another with the square at 335, an ink share of 0.54 or more where black ink
# on even film reads 0.17). So on a2 nothing is judged against a fixed level, a share of paper, or the
# palest or darkest of readings taken round a mark: a reading stands out by A2_CONTRAST levels under the
# paper read beside it, and every mark lies where readings cross halfway between its ink and the paper
# read either side of it, on the same load (``survey.own_*``). A reading at the ADC's top (616) says
# the level is at least that; one that gave no number says nothing. Until 2026-12-14 the survey, the check
# after it and the placement judged readings as shares of paper (ink under half of it, a faint mark under
# 0.75 of it) or against fixed levels (A2_INK 100, A2_PAPER 550, A2_PAPER_MIN 300) or the palest paper
# round a mark, and passed fits a millimetre off on a patchy sheet (docs/lessons.md, 2026-12-14).
#
# A reading stands out from the paper beside it, on a2, when that paper reads A2_CONTRAST levels or more
# over it. Repeat readings of one point on one load differ by 2 levels (median of 120 pairs in output/cut)
# and 7 at the 95th percentile, up to 38 on an edge, where 0.01 mm moves the reading; the faintest mark
# the logs read stood 74 levels under the paper beside it (Kelsien's top-right upright on 2026-12-14 at
# 14:27: 267 beside 341), 114 the next. Blank paper itself differs by more than that over a few
# millimetres (up to 149 levels round one square), which is why a mark is a line or a square of the
# right width with paper either side, never one reading.
A2_CONTRAST = 40
# The ADC's top as the debug sensor reads it: glare and bright patches clip blank paper at 614-616
# (output/cut, 2026-12-14). A reading there means at least that much light, so paper read there stands
# at least that far over its ink, and a depth measured against it is only a least.
A2_TOP = 614

# The check after a fit on a2 (``driver.check_a2``) measures each mark again, with the survey's own
# method (``survey.own_square``, ``own_line``), at two places along it away from where the survey measured
# it, and refuses the fit where a measured middle lies more than A2_CHECK_TOL from it, or the two places
# lie more than A2_CHECK_TOL apart. Three marks give the fit six numbers and it has six, so it passes
# through whatever the survey measured: a mark misfound by a millimetre shows only as 0.35-0.5 % of
# stretch or 0.2-0.29° of shear, inside what printers and pouches do. Only measuring each mark again
# shows it, and only at another place along it: a speck of print beside a leg, taken for the leg,
# measures the same where the survey took it however often it is measured there (a review, 2026-12-14:
# one 0.8 mm across, 2.2 mm right of the bottom-left upright, passed and put the corners 2.2 mm off). In
# the simulators a right fit's marks measure again within 0.1 mm of it (0.13 where glare clips the paper on
# one side of a mark: halfway to a clipped reading lies too near the ink), and the misfinds the reviews
# found were 0.75-2 mm.
A2_CHECK_TOL = 0.35
A2_CHECK_REACH = 2.0  # mm either side of the fit a leg is looked for, when it isn't where the fit puts it
# Where along each mark: the square across through rows CHECK_ROWS mm above and below its middle (its
# ink and paper readings 1.3 mm or more inside its top and bottom edges) and down through columns as far
# left and right of it; each leg across at CHECK_ALONG mm from its L's corner line (1.2 mm clear of the
# other leg's ink) and CHECK_END_CLEAR mm short of its free end: 1.75 and 4.5 mm on the 3x3's 6 mm legs,
# where the survey measured at 3, 1.75 and 7.9 on the deck box's 9.4 mm, where it measured at 4.7.
CHECK_ROWS = 1.25
CHECK_ALONG = 1.75
CHECK_END_CLEAR = 1.5
# A leg is a line that ends: the paper's edge, the pouch's sealed border and a card's print run on. Past
# each leg's free end, on its centre line, the readings LEG_END mm on and LEG_END_AGAIN mm on stand under
# the paper either side of them (SIDE mm off) by more than END_DEPTH of the leg's own depth, and by
# A2_CONTRAST, at both, or the fit is on such a line. One dip in the paper there isn't a line: a faint leg
# is shallow, and a dip of 40-60 levels at one place refused a right fit (a review, 2026-12-14).
LEG_END = 1.5
LEG_END_AGAIN = 2.5
END_DEPTH = 0.5


@dataclass(frozen=True)
class Measure:
    """One mark the check after a fit takes on a2 measures (``driver.check_a2``): ``mark``'s square across
    ("x") or down ("y"), or one of its legs across its centre line, at each of the page points ``at``; and
    for a leg, the points past its free end on its centre line (``end``)."""

    mark: str
    what: str
    axis: str
    at: tuple[tuple[float, float], ...]
    places: tuple[str, ...]  # each of ``at`` in words: "above its middle", "near its corner"
    end: tuple[tuple[float, float], ...] = ()


def measures(frame: Frame) -> list[Measure]:
    """What the check after a fit on a2 measures, mark by mark: the square across and down, then each
    L's legs, at the places CHECK_ROWS, CHECK_ALONG and CHECK_END_CLEAR say."""
    x0, y0, mid, r = frame.inset, frame.top, SQUARE / 2, CHECK_ROWS
    out = [
        Measure(
            "top-left",
            "the square across",
            "x",
            ((x0 + mid, y0 + mid - r), (x0 + mid, y0 + mid + r)),
            ("above its middle", "below its middle"),
        ),
        Measure(
            "top-left",
            "the square down",
            "y",
            ((x0 + mid - r, y0 + mid), (x0 + mid + r, y0 + mid)),
            ("left of its middle", "right of its middle"),
        ),
    ]
    along = (CHECK_ALONG, frame.length - CHECK_END_CLEAR)
    places = ("near its corner", "near its end")
    ends = (frame.length + LEG_END, frame.length + LEG_END_AGAIN)
    for name, (i, j), (sx, sy) in L_MARKS:
        cx, cy = frame.inset + i * frame.width, frame.top + j * frame.height
        out.append(
            Measure(
                name,
                "the vertical leg",
                "x",
                tuple((cx, cy + sy * d) for d in along),
                places,
                tuple((cx, cy + sy * d) for d in ends),
            )
        )
        out.append(
            Measure(
                name,
                "the horizontal leg",
                "y",
                tuple((cx + sx * d, cy) for d in along),
                places,
                tuple((cx + sx * d, cy) for d in ends),
            )
        )
    return out


class A2:
    """Debug-sensor readings before the survey (the placement and its hunt): paper high, ink low, and a
    reading ink only where it stands A2_CONTRAST under the paper read beside it on the same load."""

    name = "a2"
    nominal_paper = None  # no level stands for a2's paper: what wasn't read is unknown
    follows_paper = False  # the paper an edge is judged against is the one read beside the mark

    def blank(self, level: int | None) -> bool:
        """Can stand for the paper beside a mark: any reading that answered."""
        return level is not None

    def reads(self, level: int | None, paper: int | None = None) -> bool | None:
        """True: ``level`` stands A2_CONTRAST or more under ``paper``, the paper read beside it (the square's
        ink, or its edge under the spot: what follows measures which); False: it doesn't; None: either
        is unknown. Until 2026-12-14 ink read under half the paper: a square under glare (335 beside paper
        clipped at 616, Kelsien 14:27) or at 0.54-0.58 of it (a laminated 3x3 at 21:12 on 2026-12-13)
        wasn't, and the run hunted or stopped."""
        if level is None or paper is None:
            return None
        return paper - level >= A2_CONTRAST

    def dim(self, level: int | None, paper: int | None) -> bool:
        """Nothing reads between on a2: a reading stands out or it doesn't (``reads``)."""
        return False

    def cut(self, paper: int, ink: int) -> float:
        """The level an edge between ``ink`` and ``paper``, both read on this load, crosses: halfway."""
        return (paper + ink) / 2

    def inkward(self, level: int, cut: float) -> bool:
        return level <= cut

    def paler(self, a: int, b: int) -> int:
        return max(a, b)

    def low_contrast(self, level: int | None, reference: int | None) -> bool:
        return False


Scale = Tb63 | A2
TB63, A2_SCALE = Tb63(), A2()


@dataclass(frozen=True)
class Point:
    """One reading's place: page mm, and how far along its profile it sits from the line it
    crosses (the square's near edge, or a leg's centre line), in the profile's direction."""

    profile: str
    x: float
    y: float
    offset: float


def _steps(start: float, stop: float, step: float) -> list[float]:
    n = round((stop - start) / step)
    return [round(start + i * step, 4) for i in range(n + 1)]


def profiles(frame: Frame) -> list[Point]:
    """Rows of readings across every mark, page mm: the square across x and across y through its
    middle, and each L's two legs across their centre lines halfway along them."""
    x0, y0 = frame.inset, frame.top
    mid = SQUARE / 2
    out = [
        Point("square across x", x0 + d, y0 + mid, d)
        for d in _steps(-SQUARE_REACH, SQUARE + SQUARE_REACH, SQUARE_STEP)
    ]
    out += [
        Point("square across y", x0 + mid, y0 + d, d)
        for d in _steps(-SQUARE_REACH, SQUARE + SQUARE_REACH, SQUARE_STEP)
    ]
    half = frame.length / 2
    for name, (i, j), (sx, sy) in L_MARKS:
        cx, cy = frame.inset + i * frame.width, frame.top + j * frame.height
        across = _steps(-LEG_REACH, LEG_REACH, LEG_STEP)
        out += [Point(f"{name} vertical leg across x", cx + d, cy + sy * half, d) for d in across]
        out += [Point(f"{name} horizontal leg across y", cx + sx * half, cy + d, d) for d in across]
    return out


def registered(frame: Frame, pt: Point | Check) -> tuple[float, float]:
    """(y, x) mm in the registered frame, as a move takes them (``Frame.machine``): no cut bias,
    which is the blade's."""
    return frame.machine(pt.x, pt.y)


@dataclass(frozen=True)
class Check:
    """One reading a cut takes: where (page mm), what it should see, and, for a leg's centre line,
    which way to nudge (dx, dy per mm) when the centre itself isn't ink."""

    mark: str
    what: str
    x: float
    y: float
    ink: bool
    nudge: tuple[float, float] | None = None
    line: bool = False  # a 1 mm leg: may pass as a faint line against the paper either side of it

    def nudged(self, k: float) -> Check:
        """This check moved ``k`` mm along its nudge direction (a leg's crossing)."""
        assert self.nudge is not None
        return replace(self, x=self.x + k * self.nudge[0], y=self.y + k * self.nudge[1])

    def reads(self, level: int | None, paper: int | None = None, scale: Scale = TB63) -> bool | None:
        """True ink, False paper, None neither (a reading between the two, or none); ``paper`` is
        what blank paper beside the mark read (``thresholds``), on ``scale``."""
        return scale.reads(level, paper)


def placement(frame: Frame) -> Check:
    """The square's middle, page mm, read before the scan in the loaded mat's own frame
    (``driver.read_loaded``), where the default scan start is too (``driver.default_start``): a
    sheet placed where the marks expect it has ink here; within about 2 mm of it, the scan's own
    window."""
    return Check(
        "top-left",
        "the square, before the scan",
        frame.inset + SQUARE / 2,
        frame.top + SQUARE / 2,
        True,
        nudge=(1, 0),
    )


BESIDE = 6.0  # mm right of the square's middle: past its right edge however far off it lies, if ink is under its middle
# mm right of the square's middle the paper is read again on a2 where the paper BESIDE doesn't stand out
# over the middle: 0.75 mm past the right edge of a square whose middle it is, on a glare patch over the
# square that ends short of BESIDE (a review's simulator, 2026-12-14; Kelsien's square read 335 beside
# paper clipped at 616).
BESIDE_NEAR = SQUARE / 2 + 0.75


def beside(frame: Frame) -> Check:
    """Blank paper BESIDE right of the square's middle, read before the scan with ``placement``: when
    that middle reads ink, the square ends at least 1 mm short of it, and nothing else is printed
    there on any sheet (``driver.locate``). The paper the readings near the square are judged against."""
    c = placement(frame)
    return replace(c, what="blank paper right of the square", x=c.x + BESIDE, ink=False, nudge=None)


def beside_near(frame: Frame) -> Check:
    """Blank paper BESIDE_NEAR right of the square's middle: ``beside`` on a2 when that doesn't stand out
    over the middle (``driver.check_placement``)."""
    c = placement(frame)
    return replace(c, what="blank paper just right of the square", x=c.x + BESIDE_NEAR, ink=False, nudge=None)


def turned(frame: Frame) -> Check | None:
    """Where ``placement`` lies on a landscape sheet loaded as it leaves the printer, mm from that
    sheet's top-left corner: print-sheet turns a landscape page a quarter clockwise onto portrait
    paper (``printing.make_upright``), so page (x, y) prints at (page_h − y, x), the square
    top-right. Read like ``placement`` (``driver.read_loaded``), only when that finds no ink. None
    on a portrait sheet, which goes on the mat as it prints."""
    if frame.page_w <= frame.page_h:
        return None
    c = placement(frame)
    return replace(c, what="the square, on a sheet loaded portrait", x=frame.page_h - c.y, y=c.x)


def turned_beside(t: Check) -> Check:
    """Blank paper beside the square of a sheet loaded portrait (``turned``): BESIDE right of its middle
    on the page, which lies BESIDE below it as the sheet is loaded. The a2 reading at ``t`` is judged
    against it (``driver.check_placement``)."""
    return replace(
        t,
        what="blank paper beside the square, on a sheet loaded portrait",
        y=t.y + BESIDE,
        ink=False,
        nudge=None,
    )


LEG_PAPER = 2.5  # mm from a leg's centre line to the blank paper read beside it: a 1 mm leg reads
# about 1.2 mm wide at half level, so this is 1.3 mm clear of it
LEG_PAPER_MIN = 1.75  # ... and no nearer, where the paper's edge is near
PAGE_EDGE_CLEAR = 1.5  # mm those points keep inside the paper's edge (the pouch's border reads as ink)


def leg_paper_offset(to_edge: float) -> float:
    """How far from a leg's centre line its paper points lie, ``to_edge`` mm from the leg to the page's
    edge on that side: LEG_PAPER, less where that would leave them under PAGE_EDGE_CLEAR from the edge
    (the 3x3 sheet's marks are 3.5 mm in: 2.0)."""
    return max(LEG_PAPER_MIN, min(LEG_PAPER, to_edge - PAGE_EDGE_CLEAR))


def checks(frame: Frame) -> list[Check]:
    """The readings a cut takes after the scan, page mm: the square's middle and a paper point
    OUTSIDE_SQUARE beyond each of its edges, then each L leg's centre line halfway along it, then
    blank paper either side of every leg (``leg_paper_offset``)."""
    x0, y0 = frame.inset, frame.top
    mid, far = SQUARE / 2, SQUARE + OUTSIDE_SQUARE
    out = [
        Check("top-left", "the square", x0 + mid, y0 + mid, True, nudge=(1, 0)),
        Check("top-left", "left of the square", x0 - OUTSIDE_SQUARE, y0 + mid, False),
        Check("top-left", "right of the square", x0 + far, y0 + mid, False),
        Check("top-left", "above the square", x0 + mid, y0 - OUTSIDE_SQUARE, False),
        Check("top-left", "below the square", x0 + mid, y0 + far, False),
    ]
    half = frame.length / 2
    for name, (i, j), (sx, sy) in L_MARKS:
        cx, cy = frame.inset + i * frame.width, frame.top + j * frame.height
        out += [
            Check(name, "the vertical leg", cx, cy + sy * half, True, nudge=(1, 0), line=True),
            Check(name, "the horizontal leg", cx + sx * half, cy, True, nudge=(0, 1), line=True),
        ]
    # Then blank paper either side of every leg: a leg is a thin line with paper beside it. One ink
    # reading on a leg proves nothing where everything off the paper (the pouch's border, the mat)
    # reads as dark as ink: on 2026-11-11 a scan that took its retry registered the top-right L too
    # far out, every leg reading passed, and the sheet miscut.
    for name, (i, j), (sx, sy) in L_MARKS:
        cx, cy = frame.inset + i * frame.width, frame.top + j * frame.height
        ox = leg_paper_offset(min(cx, frame.page_w - cx))
        oy = leg_paper_offset(min(cy, frame.page_h - cy))
        out += [
            Check(name, "left of the vertical leg", cx - ox, cy + sy * half, False),
            Check(name, "right of the vertical leg", cx + ox, cy + sy * half, False),
            Check(name, "above the horizontal leg", cx + sx * half, cy - oy, False),
            Check(name, "below the horizontal leg", cx + sx * half, cy + oy, False),
        ]
    return out


def legs(frame: Frame, near: tuple[float, float] | None = None) -> list[Check]:
    """The two leg readings of ``checks`` on the L whose corner lies nearest ``near`` (page mm;
    None: the top-right L): one across x and one across y, which together see the whole frame move."""

    def far(m: tuple) -> float:
        (i, j) = m[1]
        return (
            0.0
            if near is None
            else math.dist((frame.inset + i * frame.width, frame.top + j * frame.height), near)
        )

    name = min(L_MARKS, key=far)[0]  # ties (no ``near``) keep L_MARKS' order: the top-right first
    return [c for c in checks(frame) if c.line and c.mark == name]


# --- does the sheet lie flat? Blank paper beside each mark, read before the scan ------------------
#
# On glossy film the sensor reads the light the film mirrors back, so it sees the film's angle: on
# 2026-10-26 a laminated sheet that didn't lie flat read 255, like black ink, on blank paper along
# its top strip, inside the top-right L and around both its legs, while flat paper mid-top read 171.
# The scan then misread or found nothing, and the check's top-right leg readings passed only because
# everything there read 255. Paper read 95-223 beside the marks of sheets that registered and cut
# (output/cut to 2026-10-28, tests/test_cameo_lifting.py), 91-132 on double-sided paper; 205-243
# beside the legs of one that misread on every scan.
#
# These points are read where the placement found the sheet (driver.check_placement), never where
# the frame first expected it: on 2026-10-28 two Betor runs stopped here with 255 inside the
# bottom-left L because the sheet lay 3 mm right of the frame, which put that point on the L's own
# leg. A point that reads like ink there is the sheet lifting off the mat at that corner.

QUIET = 3.0  # mm from a mark to the blank paper read beside it: 2.5 mm clear of a 1 mm leg's edge
LOW_CONTRAST = 220  # above: paper that barely stands out from ink (210 the most a sheet that registered read)
# Above: paper beside a mark that no scan or survey can tell from its ink. No sheet that registered
# read more than 223 there (output/cut to 2026-10-28); on 2026-11-01 one read 238 inside its
# bottom-left L, the scan found nothing, and the survey read 221-255 all round the L for 4.5 minutes.
UNREADABLE = 235


def quiet(frame: Frame) -> list[Check]:
    """Blank paper beside each mark, page mm: QUIET above the square's top edge at its middle, and
    inside each L's elbow, QUIET along both legs from its corner, between the legs and clear of the
    cards (which start past the marks' frame)."""
    x0, y0 = frame.inset, frame.top
    out = [Check("top-left", f"{QUIET:g} mm above the square", x0 + SQUARE / 2, y0 - QUIET, False)]
    for name, (i, j), (sx, sy) in L_MARKS:
        cx, cy = frame.inset + i * frame.width, frame.top + j * frame.height
        out.append(Check(name, f"inside the {name} L", cx + sx * QUIET, cy + sy * QUIET, False))
    return out


def reference(frame: Frame) -> Check:
    """Blank paper in the middle of the top margin, level with the square's quiet point: what the
    paper reads where nothing printed is near, for the messages and ``lifts_by_square``."""
    return Check("top", "in the middle of the top margin", frame.page_w / 2, frame.top - QUIET, False)


def blank(level: int | None) -> bool:
    """Reads as paper."""
    return level is not None and level <= PAPER


# --- a sheet lifting off the mat ------------------------------------------------------------------
#
# Paper that lifts off the mat comes nearer the sensor, reads darker and blurs the ink beside it
# over it. On 2026-10-26 Meren's sheet read 213-223 on all four sides of the square, 1.25 mm out
# (the check after the scan), against 110 mid-top, darker on each rescan; pressed down, it cut. On
# 2026-10-28 a Betor box on a worn mat read 255, 185, 213 and 202 there against 101 mid-top, and
# rescanned three times; its --diagnose read 201-255 round the square and 96-130 elsewhere.
#
# The four points straddle the square by 7.5 mm across each axis, so a misread frame puts at most
# two of them (one of each pair) on its 5 mm of ink: three or more reading LIFT above the top
# margin's paper is the sheet, never the scan. Validated on every check in output/cut that has a
# top-margin reading (tests/test_cameo_lifting.py): the two lifted sheets read 84-154 above it on
# all four sides, every scan; on the sheets that registered and cut, one side at most ever read LIFT
# above it (Orah's 74, a box outline's 78) and the third-darkest never more than 46, and
# box.123310's misreads put one and then two sides there.
LIFT = 70
LIFTED_SIDES = 3
BESIDE_SQUARE = ("left of the square", "right of the square", "above the square", "below the square")


def lifts_by_square(beside: dict[str, int | None], reference: int | None) -> bool:
    """The check's paper readings beside the square (``BESIDE_SQUARE``, by what each reads) say the
    sheet lifts there: LIFTED_SIDES or more read LIFT or more above ``reference``, the top margin's
    blank paper. No reference that reads as paper: nothing to say it by."""
    if not blank(reference):
        return False
    assert reference is not None
    return sum(
        level is not None and level >= reference + LIFT for level in map(beside.get, BESIDE_SQUARE)
    ) >= (LIFTED_SIDES)


def corners(names: list[str]) -> str:
    """'top-left corner', 'top-right and bottom-left corners'."""
    return f"{' and '.join(names)} corner{'s' if len(names) > 1 else ''}"


def mark_name(mark: str) -> str:
    """A mark as the operator sees it on the sheet: 'the top-left square', 'the top-right mark'."""
    return "the top-left square" if mark == "top-left" else f"the {mark} mark"


def no_reading(names: list[str], why: str) -> CutError:
    """The stop for a debug-sensor reading (a2) at the corners ``names`` that came back as no number: the
    link to the Cameo, not the sheet (``Flatness.stop``)."""
    return CutError(
        f"The Cameo's sensor gave no reading by the {corners(names)}. Nothing was cut.\n"
        "Switch the Cameo off and on, reload the mat and try again.",
        why,
    )


def press_down(names: list[str], why: str) -> CutError:
    """The stop for a sheet that lifts off the mat at the corners ``names``, ``why`` the readings
    that say so. A rescan can't help: on 2026-10-26 and 10-28 every rescan read darker."""
    it = "it" if len(names) == 1 else "them"
    return CutError(
        f"The sheet lifts off the mat at its {corners(names)}. Nothing was cut.\n"
        f"Press {it} down onto the mat, with the mat on a table; if it won't stay down, re-tack the mat "
        "or use its other side. Reload and try again.",
        why,
    )


@dataclass(frozen=True)
class Flatness:
    """The quiet points' readings, each with its Check, and the reference's, on ``scale``."""

    readings: tuple[tuple[Check, int | None], ...]
    reference: int | None
    scale: Scale = TB63

    def _lifted(self, level: int | None) -> bool:
        """TB63 only: on a2 one reading beside a mark can't tell a sheet lifting off the mat from a dim
        patch of film, nor say what an ink reading means (``stop``)."""
        return self.scale is TB63 and TB63.lifted(level, self.reference)

    def paper_beside(self, mark: str) -> bool:
        """Blank paper beside ``mark`` read as paper on TB63, so an ink reading on that mark means ink. A
        mark without a quiet point has nothing to compare with: False. On a2 nothing is judged by it
        (``driver.check_marks`` judges TB63's ink by the paper it reads round each mark itself)."""
        return any(c.mark == mark and not self._lifted(level) for c, level in self.readings)

    def paper_here(self, mark: str) -> int | None:
        """What blank paper beside ``mark`` read, on this flatness's own scale, when it read as paper."""
        return next((level for c, level in self.readings if c.mark == mark and not self._lifted(level)), None)

    def paper_at(self, mark: str) -> int | None:
        """What blank paper beside ``mark`` read, when it read as paper: the level its ink and paper
        readings are judged against (``Check.reads``). TB63 levels only: the checks after the scan
        read TB63, so a flatness read on a2 has none to give (the callers' defaults then stand)."""
        if self.scale is not TB63:
            return None
        return next((level for c, level in self.readings if c.mark == mark and blank(level)), None)

    def _mid(self) -> str:
        return f"mid-top: {'no reading' if self.reference is None else self.reference}"

    def stop(self) -> CutError | None:
        """Why the scan can't be trusted, when blank paper beside a mark doesn't read as paper on TB63:
        the sheet lifts off the mat at that mark's corner (``press_down``). On a2 only a reading that came
        back as no number stops the run, and as what it is, the link and not the sheet (``no_reading``):
        one reading beside a mark can't tell a sheet lifting off the mat from a dim patch of film, and
        judged against the top margin it stopped fine sheets (2026-12-13: a laminated 3x3 twice for its
        top margin at 279 and 287, the quiet points at 1.25-1.87 times that, which cut on the next load;
        Raggadragga's top-right at 0.48 of the top margin, which cut two loads later at 0.58)."""
        if self.scale is A2_SCALE:
            none = [c for c, level in self.readings if level is None]
            if not none:
                return None
            return no_reading(
                [c.mark for c in none],
                "the debug sensor's reading (a2) of blank paper "
                + " and ".join(c.what for c in none)
                + " came back as no number",
            )
        dark = [(c, level) for c, level in self.readings if self._lifted(level)]
        if not dark:
            return None
        (c0, l0), *rest = [(c.what, "nothing" if level is None else str(level)) for c, level in dark]
        why = " and ".join([f"blank paper {c0} reads {l0}", *(f"{c} {lv}" for c, lv in rest)])
        return press_down([c.mark for c, _ in dark], f"{why}, like ink; {self._mid()}")

    def notes(self) -> list[str]:
        """Blank paper beside a mark that reads paper, but only just: the scan may misread there."""
        return [detail for _, detail in self.warnings()]

    def warnings(self) -> list[tuple[str, str]]:
        """``notes`` for the operator: what to tell them, and the reading behind it. Paper reads
        darker the nearer it lies to the sensor, so a sheet lifting at that corner is the likely cause."""
        return [
            (
                f"The paper by {mark_name(c.mark)} reads dark: the sheet may lift there, and the mark may misread",
                f"low contrast {c.what} (blank paper: {level}, {self._mid()})",
            )
            for c, level in self.readings
            if self.scale.low_contrast(level, self.reference)
        ]

    def lines(self) -> list[str]:
        """Every reading, one line."""
        each = [f"{c.what} {'?' if level is None else level}" for c, level in self.readings]
        mid = "?" if self.reference is None else self.reference
        return [f"blank paper beside the marks: {', '.join(each)}; in the middle of the top margin {mid}"]


# --- diagnose: rows across every mark before any scan (cut-proxies --diagnose) -------------------

DIAG_STEP = 0.5  # mm between readings
DIAG_SQUARE = (-2.5, SQUARE + 2.5)  # mm across the square from its near edge: its whole width at 2 mm off
DIAG_LEG = 2.0  # mm read either side of where a leg should be, after the square's shift


@dataclass(frozen=True)
class Row:
    """Readings across one mark, page mm, read in the loaded mat's frame (``driver.read_loaded``).
    Each point's offset is from where a correctly placed sheet has the mark's near edge (square) or
    centre line (leg); ``middle`` is the offset of a correctly placed mark's middle."""

    mark: str
    what: str
    axis: str
    points: tuple[Point, ...]
    middle: float


def square_rows(frame: Frame) -> list[Row]:
    """The square across x and across y through its middle: where the sheet sits."""
    x0, y0, mid = frame.inset, frame.top, SQUARE / 2
    sq = _steps(*DIAG_SQUARE, DIAG_STEP)
    return [
        Row("square", "across x", "x", tuple(Point("square across x", x0 + d, y0 + mid, d) for d in sq), mid),
        Row("square", "across y", "y", tuple(Point("square across y", x0 + mid, y0 + d, d) for d in sq), mid),
    ]


def leg_rows(frame: Frame, dx: float = 0.0, dy: float = 0.0) -> list[Row]:
    """Each L leg across its centre line halfway along it, centred on where it sits if the whole
    sheet moved as the square did (``dx``, ``dy``), so a misplaced sheet's legs stay in their rows."""
    half = frame.length / 2
    rows = []
    for name, (i, j), (sx, sy) in L_MARKS:
        cx, cy = frame.inset + i * frame.width, frame.top + j * frame.height
        xs = [round(dx + d, 4) for d in _steps(-DIAG_LEG, DIAG_LEG, DIAG_STEP)]
        ys = [round(dy + d, 4) for d in _steps(-DIAG_LEG, DIAG_LEG, DIAG_STEP)]
        v = tuple(Point(f"{name} vertical leg", cx + o, cy + dy + sy * half, o) for o in xs)
        h = tuple(Point(f"{name} horizontal leg", cx + dx + sx * half, cy + o, o) for o in ys)
        rows += [
            Row(f"{name} L", "vertical leg", "x", v, 0.0),
            Row(f"{name} L", "horizontal leg", "y", h, 0.0),
        ]
    return rows


@dataclass(frozen=True)
class Seen:
    """What one row shows: the mark's peak and the paper's median and range beside it, and how far
    the mark's middle sits from a correctly placed one's (mm, + right or down; None: no mark found
    whole within the row)."""

    row: Row
    levels: tuple[int | None, ...]
    peak: int | None
    paper: int | None
    paper_range: tuple[int, int] | None
    shift: float | None
    faint: bool = False  # nothing stood out: the paper read nearly as dark as the darkest reading
    span: float | None = None  # mm from the mark's first reading to its last, when it lies whole in the row
    scale: Scale = TB63  # the readings' (TB63: ink high; a2: ink low)


def see(row: Row, levels: list[int | None], scale: Scale = TB63) -> Seen:
    """The mark is the run of readings around the darkest one; each of its edges is where the
    readings fall below halfway to the paper on that side (the median of the row's last three
    readings there: on a good sheet the square had paper at 165 on its left and 232 on its right).
    Its middle is that run's middle; a run that reaches a row's end has none. On a2 ink reads low, so
    the readings are judged turned over, and the peak and paper reported as read."""
    sign = 1 if scale is TB63 else -1  # ink the higher, on either scale
    vals = [(p.offset, sign * v) for p, v in zip(row.points, levels, strict=True) if v is not None]
    if len(vals) < 3:
        return Seen(row, tuple(levels), None, None, None, None, scale=scale)
    k = max(range(len(vals)), key=lambda i: vals[i][1])
    peak = vals[k][1]
    left = sorted(v for _, v in vals[:3])[1]
    right = sorted(v for _, v in vals[-3:])[1]

    def span_of(vs: list[int]) -> tuple[int, int]:
        lo_, hi_ = sign * vs[0], sign * vs[-1]
        return (min(lo_, hi_), max(lo_, hi_))

    if peak - min(left, right) < CONTRAST:  # nothing in this row stands out: no mark
        ranked = sorted(v for _, v in vals)
        return Seen(
            row,
            tuple(levels),
            sign * peak,
            sign * ranked[len(ranked) // 2],
            span_of(ranked),
            None,
            True,
            scale=scale,
        )
    lo = hi = k
    while lo > 0 and vals[lo - 1][1] >= (peak + left) / 2:
        lo -= 1
    while hi < len(vals) - 1 and vals[hi + 1][1] >= (peak + right) / 2:
        hi += 1
    away = sorted(v for i, (_, v) in enumerate(vals) if i < lo - 1 or i > hi + 1) or [min(left, right)]
    whole = lo > 0 and hi < len(vals) - 1
    shift = round((vals[lo][0] + vals[hi][0]) / 2 - row.middle, 2) if whole else None
    span = round(vals[hi][0] - vals[lo][0], 2) if whole else None
    return Seen(
        row,
        tuple(levels),
        sign * peak,
        sign * away[len(away) // 2],
        span_of(away),
        shift,
        span=span,
        scale=scale,
    )


def verdict(seen: list[Seen], frame: Frame, flat: Flatness | None = None) -> list[str]:
    """Plain lines: where the sheet sits, how it is turned and stretched, and which marks will be hard
    for the scan; with ``flat``, whether blank paper beside the marks reads as paper, in the words a cut
    stops or warns with (TB63's lifting stop is the Cameo's own scan's, without the fast reading). Where it sits is news, not advice: a cut finds the square up to
    2.5 mm off without a search, and further off by its hunt (``driver.check_placement``)."""
    by = {(s.row.mark, s.row.what): s for s in seen}
    tb63 = all(s.scale is TB63 for s in seen)
    out = []
    if flat is not None:
        stop = flat.stop()
        why = "" if stop is None or not stop.detail else f" ({stop.detail})"
        # TB63's lifting stop is the scan path's without the fast reading; on a2 only a reading with no number stops
        where = "a cut by the Cameo's own scan stops here" if tb63 else "a cut stops here"
        out += [*([f"{where}: {str(stop).split(chr(10))[0]}{why}"] if stop else []), *flat.notes()]

    def shift(mark: str, what: str) -> float | None:
        s = by.get((mark, what))
        return None if s is None else s.shift

    sx, sy = shift("square", "across x"), shift("square", "across y")
    if sx is not None and sy is not None:
        side = "right" if sx >= 0 else "left"
        down = "down" if sy >= 0 else "up"
        out.append(
            f"the sheet sits {abs(sx):.2f} mm {side} and {abs(sy):.2f} mm {down} of where its marks should be"
        )
    blx, try_ = shift("bottom-left L", "vertical leg"), shift("top-right L", "horizontal leg")

    def turned(rad: float, by: str) -> str:  # page y runs down: turned clockwise moves the right side down
        deg = math.degrees(rad)
        if abs(deg) < 0.005:
            return f"not turned, by {by}"
        return f"turned {abs(deg):.2f}° {'clockwise' if deg > 0 else 'anticlockwise'} by {by}"

    if sx is not None and blx is not None:
        out.append(turned(math.atan2(-(blx - sx), frame.height), "the left edge (bottom-left L vs square)"))
    if sy is not None and try_ is not None:
        out.append(turned(math.atan2(try_ - sy, frame.width), "the top edge (top-right L vs square)"))
    trx, bly = shift("top-right L", "vertical leg"), shift("bottom-left L", "horizontal leg")
    if sx is not None and trx is not None:
        out.append(f"square to top-right L: {frame.width + trx - sx:.2f} mm across (printed {frame.width:g})")
    if sy is not None and bly is not None:
        out.append(
            f"square to bottom-left L: {frame.height + bly - sy:.2f} mm down (printed {frame.height:g})"
        )
    for s in seen:
        name = f"{s.row.mark}, {s.row.what}"
        if s.shift is None and s.faint and s.paper_range is not None:
            lo, hi = s.paper_range
            out.append(
                f"{name}: barely stands out (darkest {s.peak}, everything around it {lo}-{hi}): "
                "hard for the scan to find; look for haze or smudges on the laminate there"
            )
        elif s.shift is None:
            out.append(f"{name}: no clear mark within the row: it may sit further off, or not read at all")
        elif tb63 and s.peak is not None and s.peak < INK:
            out.append(
                f"{name}: never reads as full ink (peak {s.peak}, paper {s.paper}): hard for the scan to find"
            )
        if tb63 and s.paper is not None and s.paper < 135:
            out.append(
                f"{name}: the paper reads unusually bright ({s.paper}): glare, a lifted sheet, or no print behind it"
            )
    if flat is not None:
        out += flat.lines()
    return out
