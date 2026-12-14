"""The check after the sensor's fit, on the debug sensor (a2): every mark judged against blank paper
read round that same mark on the same load (``driver.check_a2``). A laminated sheet's brightness
moves by half from patch to patch, so the check has to pass a right frame wherever the patches fall,
and still refuse a frame that landed off the marks: shifted a millimetre or more, or on the pouch's
band, the paper's edge or a card's print.

The sheet here is read the way the sensor reads a laminated sheet: a Gaussian spot (SPOT), print
that spreads past its edges (SPREAD), and blank paper 580, black ink 100 (0.17 of it), the pouch's
band past the paper's edge 140, all clipped at the ADC's top (616). Across a leg it reads 0.34 of the
paper on the centre line, then 0.54, 0.71, 0.86 and 0.95 at 0.5, 0.75, 1 and 1.25 mm off it, where the
2026-11-11 test sheet read 0.26, 0.53, 0.74, 0.88 and 0.96 (output/cut/a2-test4)."""

import math
from dataclasses import replace

import pytest

from mtgproxy.cameo import driver, proof, sensing, session
from test_cameo_survey import FRAME as SHEET_3X3
from test_cameo_survey import record

# The paper deck box: landscape A4, marks 5 mm in, 287 x 200 mm apart, 9.4 mm legs.
BOX = session.Frame(page_w=297, page_h=210, inset=5, width=287, height=200, length=9.4)
PAPER, INK, BAND, CLIP = 580, 100, 140, 616
SPOT = 0.45  # mm: the Gaussian spot's sigma
SPREAD = 0.075  # mm the print runs past each edge: a 1 mm leg prints about 1.15 mm wide
AT = (12.0, 8.0)  # where the paper's corner lies on the mat


def _phi(v: float) -> float:
    return 0.5 * (1 + math.erf(v / math.sqrt(2)))


def _cover(box: tuple[float, float, float, float], x: float, y: float) -> float:
    """How much of the spot at (x, y) falls on ``box`` (x0, y0, x1, y1)."""
    x0, y0, x1, y1 = box
    return (_phi((x1 - x) / SPOT) - _phi((x0 - x) / SPOT)) * (_phi((y1 - y) / SPOT) - _phi((y0 - y) / SPOT))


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


class Laminate:
    """A laminated sheet as a2 reads it (mat mm): its paper's corner ``at``; ``gain`` (page x, y) →
    how bright the film reads there, the same for paper and ink; ``faint`` the marks printed faint,
    with the share of light each reflects (black ink 0.17); ``art`` grey rectangles of card print.
    Past the paper's edge lies the pouch's dark band (a2-test3: 133-152), or with ``border`` the
    pouch's sealed border, which reads brighter than the ADC's top, behind a dark line about a
    millimetre wide at the paper's edge (the 3x3 sheets of 2026-12-13: 160-210, then 616)."""

    def __init__(self, f=BOX, gain=lambda x, y: 1.0, faint=None, art=(), at=AT, border=False):
        self.f, self.gain, self.at, self.border = f, gain, at, border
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

    def level(self, mx: float, my: float) -> int:
        x, y = mx - self.at[0], my - self.at[1]
        on_paper = _cover((0, 0, self.f.page_w, self.f.page_h), x, y)
        light = on_paper + (1 - on_paper) * (1.2 if self.border else BAND / PAPER)
        light -= sum((1 - shade) * _cover(box, x, y) for box, shade in self.boxes)
        return min(CLIP, round(PAPER * self.gain(x, y) * light))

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


class Sensor:
    def __init__(self, sheet: Laminate):
        self.sheet, self.read = sheet, []

    def sense(self, y: float, x: float) -> tuple[int, str]:
        level = self.sheet.level(x, y)
        self.read.append((x, y))
        return level, f"{level:5d}"


class Machine:
    def __init__(self, sheet: Laminate):
        self.sensor = Sensor(sheet)


def checked(sheet: Laminate, fit: session.Fit) -> tuple[list[str], list]:
    """What ``check_marks`` on a2 refuses through ``fit``, and its log."""
    events, log = record()
    flat = sensing.Flatness((), None, sensing.A2_SCALE)
    frame = replace(sheet.f, fit=fit)
    failed = driver.check_marks(Machine(sheet), frame, log, flat, scale=sensing.A2_SCALE)
    return failed, events


def corners(tl: float, tr: float, bl: float, ripple: float = 0.0):
    """A gain per corner of the sheet, and within each a ripple of ``ripple`` either way every few mm
    (blank paper round one mark read 0.63-1.0 of its palest on sheets that cut)."""

    def gain(x: float, y: float) -> float:
        g = tl if x < 148 and y < 105 else tr if y < 105 else bl
        return g * (1 + ripple * math.sin(x / 1.7) * math.cos(y / 2.3))

    return gain


# --- a right frame passes, wherever the patches fall -------------------------------------------

PATCHES = [  # (top-left, top-right, bottom-left): how bright each corner reads, x0.4 to x1.5
    (1.0, 1.0, 1.0),
    (0.4, 1.5, 1.0),  # Kelsien 14:10: the bottom-left's paper read 217-259 beside legs at 28-52
    (1.5, 0.4, 0.7),
    (0.7, 1.0, 0.4),
    (1.5, 1.5, 0.4),
    (0.4, 0.4, 1.5),
    (0.6, 0.8, 1.5),
]


@pytest.mark.parametrize("f", [BOX, SHEET_3X3], ids=["deck box", "3x3"])
@pytest.mark.parametrize("gains", PATCHES)
@pytest.mark.parametrize("ripple", [0.0, 0.15])
def test_a_right_frame_passes_on_a_patchy_sheet(f, gains, ripple):
    sheet = Laminate(f, gain=corners(*gains, ripple))
    failed, events = checked(sheet, sheet.fit())
    assert failed == []
    # each mark judged against its own paper, not one level for the sheet
    papers = {fields["mark"]: fields["paper"] for e, fields in events if e == "check"}
    assert len(papers) == 3 and (gains == (1.0, 1.0, 1.0) or len(set(papers.values())) > 1)


@pytest.mark.parametrize("gains", [g for g in PATCHES if g[1] <= 1.0])
def test_a_faint_top_right_l_on_a_patchy_sheet_passes_as_faint(gains):
    # the faint legs of 2026-12-13 and 12-14: 0.53-0.7 of the paper beside them. On a patch that
    # reads x1.5 such a leg reads past the ADC's top, like its paper, and nothing can tell it.
    sheet = Laminate(gain=corners(*gains, 0.15), faint={"top-right": 0.62})
    failed, events = checked(sheet, sheet.fit())
    assert failed == []
    faint = [f["msg"] for e, f in events if e == "note" and "reads faint" in f.get("msg", "")]
    assert len(faint) == 2 and all(m.startswith("check: top-right") for m in faint)


def test_the_check_reads_each_marks_paper_first_and_passes_each_mark_once():
    sheet = Laminate()
    machine = Machine(sheet)
    events, log = record()
    driver.check_marks(
        machine, replace(BOX, fit=sheet.fit()), log, sensing.Flatness((), None), scale=sensing.A2_SCALE
    )
    order = [(f["mark"], f["ink"]) for e, f in events if e == "check"]
    assert order == [
        (m, ink)
        for m in ("top-left", "top-right", "bottom-left")
        for ink in [False] * 4 + [True] * (1 if m == "top-left" else 2)
    ]
    corners_ = [x < 148 and y < 105 for x, y in machine.sensor.read]  # the head leaves the top-left once
    assert corners_ == sorted(corners_, reverse=True)


# --- a wrong frame fails ---------------------------------------------------------------------------

SHIFTS = [(1, 0), (-1, 0), (0, 1), (0, -1), (2, 0), (-2, 0), (0, 2), (0, -2), (1, 1)]


@pytest.mark.parametrize("f", [BOX, SHEET_3X3], ids=["deck box", "3x3"])
@pytest.mark.parametrize("shift", SHIFTS)
@pytest.mark.parametrize("gains", [(1.0, 1.0, 1.0), (0.4, 1.5, 1.0), (1.5, 0.7, 0.4)])
def test_a_frame_a_millimetre_or_more_off_fails(f, shift, gains):
    sheet = Laminate(f, gain=corners(*gains, 0.15))
    failed, _ = checked(sheet, sheet.fit(shift))
    # the legs across the shift miss their ink: every L fails, on whichever axis it moved
    assert {line.split(",")[0] for line in failed} >= {"top-right", "bottom-left"}


def test_a_faint_leg_a_millimetre_off_fails():
    sheet = Laminate(faint={"top-right": 0.62})
    failed, _ = checked(sheet, sheet.fit((1, 0)))
    assert any(line.startswith("top-right, the vertical leg: read") for line in failed)


@pytest.mark.parametrize("shift", [(0.5, 0), (0, 0.5), (-0.5, 0), (0, -0.5)])
def test_a_frame_half_a_millimetre_off_passes_as_it_did_before(shift):
    # The check's resolution: a leg's centre line half a millimetre off still has ink NUDGE from it,
    # and the square's paper points lie 0.75 mm clear. Both the earlier rule and this one refuse from
    # about 0.75 mm. What bounds a smaller error is the survey (edges to 0.2 mm, the fit's squareness
    # and stretch), not this second look.
    sheet = Laminate()
    assert checked(sheet, sheet.fit(shift))[0] == []


@pytest.mark.parametrize("border", [False, True], ids=["band", "sealed border"])
@pytest.mark.parametrize("f", [BOX, SHEET_3X3], ids=["deck box", "3x3"])
@pytest.mark.parametrize(
    "where",
    [
        "top-right L on the paper's edge",
        "top-right L past it",
        "bottom-left L on the paper's edge",
        "every mark above the paper",
    ],
)
def test_a_frame_on_the_pouch_or_the_papers_edge_fails(f, where, border):
    sheet = Laminate(f, border=border)
    w, h = f.page_w - f.inset, f.page_h - f.top  # the paper's right and bottom edges, from the top-left mark
    fit = {
        "top-right L on the paper's edge": sheet.fit(across=w / f.width),
        "top-right L past it": sheet.fit(across=(w + 2.5) / f.width),
        "bottom-left L on the paper's edge": sheet.fit(down=h / f.height),
        "every mark above the paper": sheet.fit((0, -f.top - 2)),
    }[where]
    failed, _ = checked(sheet, fit)
    mark = where.split(" L")[0] if " L" in where else None
    assert failed and (mark is None or any(line.startswith(mark) for line in failed))


def test_the_square_on_a_cards_print_fails():
    art = (((20.0, 20.0, 80.0, 90.0), 0.4),)  # a card's grey print, past the marks
    sheet = Laminate(art=art)
    failed, _ = checked(sheet, sheet.fit((25.0, 25.0)))
    assert any(line.startswith("top-left,") for line in failed)


# --- the logged readings of 2026-12-14 ----------------------------------------------------------

# Every reading of the check, in ``sensing.checks`` order, and the nudges and sides it read, from the
# session logs in output/cut. The first five refused fits the survey got right: 286.71-286.93 x
# 200.02-200.42 mm, against 286.93 x 200.40 on the try that cut (the last).
LOGGED = {
    "anti-venom-box.20261214-123016": (
        (178, 363, 368, 369, 358, 240, 149, 51, 27, 386, 439, 331, 348, 188, 203, 216, 215),
        {("top-right", "the vertical leg"): ([245, 235], [379, 395])},
    ),
    "kelsien-box.20261214-141058": (
        (138, 320, 406, 338, 401, 248, 185, 52, 28, 555, 575, 543, 504, 217, 258, 259, 226),
        {},
    ),
    "kelsien-box.20261214-142605": (
        (149, 323, 409, 330, 427, 351, 314, 73, 43, 576, 550, 595, 545, 290, 329, 325, 275),
        {
            ("top-right", "the vertical leg"): ([350, 382], [563, 562]),
            ("top-right", "the horizontal leg"): ([307, 329], [561, 553]),
        },
    ),
    "kelsien-box.20261214-142757": (
        (335, 614, 616, 614, 605, 267, 288, 100, 53, 495, 341, 509, 510, 418, 464, 469, 440),
        {
            ("top-left", "the square"): ([336, 317], []),
            ("top-right", "the horizontal leg"): ([314, 308], [483, 505]),
            # Not read: the earlier rule took 267 as ink against the quiet point's 549. Estimated from
            # the survey's readings across that leg on the same load (296.23 mm: 280, 296.67: 255,
            # 296.89: 259, 297.54: 396) and the check's own paper points either side (495, 341).
            ("top-right", "the vertical leg"): ([277, 257], [456, 387]),
        },
    ),
    "kelsien-box.20261214-144030": (
        (125, 327, 387, 361, 385, 378, 320, 120, 60, 589, 558, 541, 573, 496, 513, 509, 489),
        {
            ("top-right", "the vertical leg"): ([367, 380], [587, 565]),
            ("top-right", "the horizontal leg"): ([334, 340], [535, 571]),
        },
    ),
    "kelsien-box.20261214-144627": (
        (92, 274, 362, 316, 383, 405, 355, 101, 56, 615, 583, 614, 606, 389, 443, 460, 441),
        {
            ("top-right", "the vertical leg"): ([397, 400], [608, 597]),
            ("top-right", "the horizontal leg"): ([352, 370], [605, 616]),
        },
    ),
}


class Replay:
    """The sensor as one logged check read it: the fit is the page itself, and each point the
    check takes answers what the log holds for it (a point the log lacks raises)."""

    def __init__(self, levels, extra):
        self.at = {}
        for c, level in zip(sensing.checks(BOX), levels, strict=True):
            self.at[(round(c.x, 3), round(c.y, 3))] = level
            nudged, sides = extra.get((c.mark, c.what), ([], []))
            for k, v in zip((-1, 1), nudged, strict=False):
                self.at[self._key(c.nudged(k * sensing.NUDGE))] = v
            for k, v in zip((-1, 1), sides, strict=False):
                self.at[self._key(c.nudged(k * sensing.SIDE))] = v
        self.sensor = self

    @staticmethod
    def _key(c):
        return (round(c.x, 3), round(c.y, 3))

    def sense(self, y: float, x: float) -> tuple[int, str]:
        level = self.at[(round(x, 3), round(y, 3))]
        return level, f"{level:5d}"


@pytest.mark.parametrize("run", LOGGED)
def test_the_logged_readings_of_the_fits_refused_on_2026_12_14_pass(run):
    _, log = record()
    frame = replace(BOX, fit=session.Fit((5.0, 5.0), (5.0, 5.0), (1.0, 0.0), (0.0, 1.0)))
    assert (
        driver.check_marks(
            Replay(*LOGGED[run]), frame, log, sensing.Flatness((), None), scale=sensing.A2_SCALE
        )
        == []
    )
