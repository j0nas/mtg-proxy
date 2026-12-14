"""The check after the sensor's fit, on the debug sensor (a2): every mark judged against blank paper
read round that same mark on the same load (``driver.check_a2``). A laminated sheet's brightness
moves by half from patch to patch, so the check has to pass a right frame wherever the patches fall,
and still refuse a frame that landed off the marks: shifted a millimetre or more, or on the pouch's
band, the paper's edge or a card's print.

The sheet is the one ``a2_sheet.Laminate`` simulates, read through a spot fitted to the profiles of
the 2026-11-11 test sheet."""

from dataclasses import replace

import pytest

from a2_sheet import BOX, SHEET_3X3, Laminate, cards, conditions, corners
from mtgproxy.cameo import driver, sensing, session
from test_cameo_survey import record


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


WRONG = {  # (fit kwargs, sheet kwargs, the mark that must fail; None: any)
    "1 mm right": ({"shift": (1, 0)}, {}, None),
    "1 mm up": ({"shift": (0, -1)}, {}, None),
    "2 mm left": ({"shift": (-2, 0)}, {}, None),
    "2 mm down": ({"shift": (0, 2)}, {}, None),
    "1 mm both ways": ({"shift": (1, 1)}, {}, None),
    "top-right L on the paper's edge": ("edge across", {}, "top-right"),
    "top-right L past it, on the sealed border": ("past across", {"border": True}, "top-right"),
    "bottom-left L on the paper's edge": ("edge down", {}, "bottom-left"),
    "every mark above the paper, on the sealed border": ({"shift": (0, -11)}, {"border": True}, None),
    "the square on a card's print": ({"shift": (25.0, 25.0)}, {"cards": True}, "top-left"),
}


@pytest.mark.parametrize("f", [BOX, SHEET_3X3], ids=["deck box", "3x3"])
@pytest.mark.parametrize("condition", conditions(BOX))
@pytest.mark.parametrize("wrong", WRONG)
def test_a_wrong_frame_fails_whatever_the_film_does(f, condition, wrong):
    # each condition of a2_sheet.conditions (patches, a slope across the marks, a blurred spot, the
    # quiet point on another patch), and a frame a millimetre or two off, on the pouch, on the paper's
    # edge or on a card's print
    fit_kw, sheet_kw, mark = WRONG[wrong]
    art = (cards(f) or (((20.0, 20.0, 80.0, 90.0), 0.4),)) if sheet_kw.get("cards") else ()
    sheet = Laminate(f, art=art, border=sheet_kw.get("border", False), **conditions(f)[condition])
    w, h = f.page_w - f.inset, f.page_h - f.top  # the paper's right and bottom edges, from the top-left mark
    fit = (
        {
            "edge across": lambda: sheet.fit(across=w / f.width),
            "past across": lambda: sheet.fit(across=(w + 2.5) / f.width),
            "edge down": lambda: sheet.fit(down=h / f.height),
        }[fit_kw]()
        if isinstance(fit_kw, str)
        else sheet.fit(**fit_kw)
    )
    failed, _ = checked(sheet, fit)
    marks = {line.split(",")[0] for line in failed}
    if (
        "shift" in str(fit_kw)
        and mark is None
        and wrong != "every mark above the paper, on the sealed border"
    ):
        # a leg across the shift misses its ink, at both Ls but where one L's paper points span 0.56-1.0
        # of each other (a bright patch on one, beyond the 0.63-1.0 of the sheets that cut): the palest
        # of them can pass that L's leg read 0.75 mm off as ink, and the other L fails alone
        assert marks & {"top-right", "bottom-left"}, failed
    assert failed and (mark is None or mark in marks), failed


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
