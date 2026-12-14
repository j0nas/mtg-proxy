"""The check after the sensor's fit, on the debug sensor (a2): every mark measured again at two places
along it, away from where the survey measured it, with the survey's own method, and the fit refused where
a place measures more than ``sensing.A2_CHECK_TOL`` from it, the two places disagree by as much, an L's
legs measure unlike each other, or a leg runs on past its end (``driver.check_a2``).

Three marks give the fit six numbers and it has six, so it passes through whatever the survey measured:
a mark misfound by a millimetre shows only as 0.35-0.5 % of stretch or 0.2-0.29° of shear. So the check
is tested on single marks misfound, each mark on each axis, not only on whole frames shifted, under every
condition the simulator has (``a2_sheet.conditions``: patches, slopes, glare, bumps, steps, a blurred
spot, noise, faint marks). Until 2026-12-14 the check judged brightness at fixed points: it passed a
frame 1-1.25 mm off on a patchy sheet, and every single mark misfound by a millimetre. Then, the same day,
it measured each mark again where the survey had: a speck of print beside a leg, taken for it, measured
the same there and passed (a review's simulator: the fit's corners 2.2 mm off)."""

import collections
import itertools
import math
import re
from dataclasses import replace

import pytest

import a2_sheet
from a2_sheet import BOX, SHEET_3X3, WITHIN_015, Laminate, cards, conditions
from mtgproxy.cameo import driver, proof, reading, sensing, session, survey
from test_cameo_survey import record

FRAMES = {"deck box": BOX, "3x3": SHEET_3X3}


class Sensor:
    def __init__(self, sheet: Laminate, blank=None):
        self.sheet, self.read, self.blank = sheet, [], blank

    def reaches(self, x: float) -> bool:
        return x - reading.SENSOR_RIGHT >= reading.HEAD_LEFT_LIMIT

    def sense(self, y: float, x: float) -> tuple[int | None, str | None]:
        if not self.reaches(x):  # as reading.DebugSensor does
            raise reading.too_far_left(x)
        self.read.append((x, y))
        if self.blank and self.blank(x, y):
            return None, "  ?"
        level = self.sheet.level(x, y)
        return level, f"{level:5d}"


class Machine:
    def __init__(self, sheet: Laminate, blank=None):
        self.sensor = Sensor(sheet, blank)


def checked(sheet: Laminate, fit: session.Fit, blank=None):
    """What the check refuses through ``fit`` (its lines), its log, the machine it read, and what it
    returned. ``blank(x, y)``: where a reading gives no number."""
    events, log = record()
    machine = Machine(sheet, blank)
    result = driver.check_a2(machine, replace(sheet.f, fit=fit), log)
    return [str(r) for r in result.refused], events, machine, result


MARKS = {"square x": "top-left", "square y": "top-left", "tr x": "top-right", "tr y": "top-right"}
MARKS |= {"bl x": "bottom-left", "bl y": "bottom-left"}


def misfit(sheet: Laminate, which: str, d: float) -> session.Fit:
    """The fit the survey makes (``survey.fit_lines``) from the six numbers where each mark lies, one of
    them ``d`` mm off: the square's middle across or down, or one L's upright (x) or level (y) leg."""
    f, (ax, ay) = sheet.f, sheet.at
    cx, cy = f.inset + proof.SQUARE / 2 + ax, f.top + proof.SQUARE / 2 + ay
    ubl = [f.inset + ax, f.top + f.height - f.length / 2 + ay]
    lbl = [f.inset + f.length / 2 + ax, f.top + f.height + ay]
    ltr = [f.inset + f.width - f.length / 2 + ax, f.top + ay]
    utr = [f.inset + f.width + ax, f.top + f.length / 2 + ay]
    if which == "square x":
        cx += d
    elif which == "square y":
        cy += d
    else:
        leg = {"tr x": utr, "tr y": ltr, "bl x": ubl, "bl y": lbl}[which]
        leg[0 if which.endswith("x") else 1] += d
    half = proof.SQUARE / 2
    return survey.fit_lines(
        f, (cx - half, cy), (cx, cy - half), tuple(ubl), tuple(lbl), tuple(ltr), tuple(utr)
    )


def sheet_for(f: session.Frame, condition: str, **kw) -> Laminate:
    return Laminate(f, art=cards(f), **{**conditions(f)[condition], **kw})


# --- a right frame passes, wherever the patches fall ---------------------------------------------


@pytest.mark.parametrize("f", FRAMES.values(), ids=FRAMES)
@pytest.mark.parametrize("condition", conditions(BOX))
def test_a_right_frame_passes_whatever_the_film_does(f, condition):
    sheet = sheet_for(f, condition)
    failed, events, _, result = checked(sheet, sheet.fit())
    assert failed == []
    measures = [fields for e, fields in events if e == "check_a2"]
    assert len(measures) == 12  # the square across and down, and four legs, each at two places
    # each mark measures again within 0.1 mm of where it lies (a2_sheet.WITHIN_015: 0.15)
    most = 0.15 if condition in WITHIN_015 else 0.1
    measured = [m for m in measures if m["measured"] is not None]
    assert all(abs(m["measured"] - m["fitted"]) <= most for m in measured), measures
    # Glare rising across a leg by more than its depth near its corner, where these ramps centre, is
    # measured at neither place by the survey's rules; the other place measures it.
    assert len(measured) == 12 or condition in RAMPS, measures
    assert all(len(v) >= 1 for v in result.offs.values()) and len(result.offs) == 6


RAMPS = {"glare on one side of each mark", "glare from below, lifted"}


def test_the_check_measures_each_mark_at_two_places_away_from_the_surveys():
    # The survey measures the square through its middle row and column, each leg halfway along it: the
    # check measures 1.25 mm either side of the square's middle, each leg 1.75 mm from its corner and
    # 1.5 mm short of its end, so that a speck of print the survey took for a mark isn't under either.
    sheet = Laminate(SHEET_3X3)
    _, events, machine, _ = checked(sheet, sheet.fit())
    at = [
        (fields["mark"], fields["what"], fields["place"], fields["x"], fields["y"])
        for e, fields in events
        if e == "check_a2"
    ]
    f = SHEET_3X3
    assert [a for a in at if a[0] == "top-left"] == [
        ("top-left", "the square across", "above its middle", 6.0, 10.25),
        ("top-left", "the square across", "below its middle", 6.0, 12.75),
        ("top-left", "the square down", "left of its middle", 4.75, 11.5),
        ("top-left", "the square down", "right of its middle", 7.25, 11.5),
    ]
    assert ("bottom-left", "the vertical leg", "near its corner", f.inset, f.top + f.height - 1.75) in at
    assert ("bottom-left", "the vertical leg", "near its end", f.inset, f.top + f.height - 4.5) in at
    # The head visits each corner once, from the top-right L, where the survey ends, through the square
    # to the bottom-left L: two long moves (driver.VISIT).
    corner = [
        "top-right" if x > 105 else "top-left" if y < 148 else "bottom-left" for x, y in machine.sensor.read
    ]
    assert [c for c, _ in itertools.groupby(corner)] == ["top-right", "top-left", "bottom-left"]
    assert len(machine.sensor.read) == 96  # the verify path's, below


@pytest.mark.parametrize("f", FRAMES.values(), ids=FRAMES)
def test_a_right_fit_is_verified_where_its_edges_should_be(f):
    # The check knows where each edge should lie, so each place first reads, in one sweep across its mark,
    # the mark's ink and paper and where halving to each edge would read on a right fit, and halves only
    # to place the edge between them: 7 readings a leg's place, 8 a square's (10 when it halved from the
    # square's ink to its paper), the square's four ink corners read once for its row and its column, and
    # past each leg's end the second place isn't read where the first has no line. It took 120.
    sheet = Laminate(f)
    failed, events, machine, result = checked(sheet, sheet.fit())
    assert failed == []
    assert all(abs(v) <= 0.05 for offs in result.offs.values() for v in offs), result.offs
    reads = collections.Counter(
        (fl["what"], fl["place"]) for e, fl in events if e == "check_read" and "shared" not in fl
    )
    shared = collections.Counter(
        (fl["what"], fl["place"]) for e, fl in events if e == "check_read" and "shared" in fl
    )
    for (what, place), n in reads.items():
        if place == "past its end":
            assert n == 3 * 2, (what, n)  # two legs of each name: the top-right L's and the bottom-left L's
        elif "square" in what:
            assert n == (8 if "across" in what else 6), (what, place, n)
        else:
            assert n == 7 * 2, (what, place, n)
    assert sum(shared.values()) == 4 and all("down" in what for what, _ in shared)
    assert len(machine.sensor.read) == 96
    # each place's first readings in one sweep across it, a leg's 0.625 mm apart: from the middle out they
    # stepped 1.25-2.5 mm from side to side (a step of 2 mm or more took half as long again in the logs)
    first: dict[tuple, list[float]] = {}
    for e, fl in events:
        if e == "check_read" and "shared" not in fl and fl["place"] != "past its end":
            along = fl["x"] if fl["what"] in ("the vertical leg", "the square across") else fl["y"]
            first.setdefault((fl["mark"], fl["what"], fl["place"]), []).append(along)
    for (_, what, _), at in first.items():
        sweep = at[:5] if "leg" in what else at[: 6 if "down" in what else 8]
        assert sweep == sorted(sweep), (what, at)
        if "leg" in what:
            assert all(abs(b - a - 0.625) < 0.002 for a, b in itertools.pairwise(sweep)), (what, at)


JOGS = {  # (what, place): (the stretch of the mark printed off, page mm from the top-left mark's corner)
    ("the vertical leg", "near its corner"): (1.0, 3.0),
    ("the vertical leg", "near its end"): (6.5, None),
    ("the square across", "above its middle"): (None, 2.5),
}


@pytest.mark.parametrize("d", [0.75, -0.75])
@pytest.mark.parametrize(("what", "place"), JOGS)
def test_a_mark_three_quarters_of_a_millimetre_off_at_one_place_is_refused(what, place, d):
    # The verify path reads a pair about each edge where the fit puts it. Where the mark lies 0.75 mm away
    # at one place and right at the other (a jog in the print), that place's pairs miss, it halves on and
    # measures the mark where it lies, and the fit is refused there and only there.
    f = BOX
    a, b = JOGS[(what, place)]
    if "square" in what:
        sheet = Laminate(f)
        (x0, y0, x1, y1), shade = sheet.boxes[0]  # the square, its top half printed off
        sheet.boxes[0:1] = [((x0 + d, y0, x1 + d, f.top + b), shade), ((x0, f.top + b, x1, y1), shade)]
    else:
        x, y = f.inset + f.width, f.top  # the top-right L's corner; its upright runs down from it
        half, end = f.thickness / 2 + a2_sheet.SPREAD, f.top + f.length + a2_sheet.SPREAD
        b = end - y if b is None else b
        pieces = [(y - half, y + a, 0.0), (y + a, y + b, d), (y + b, end, 0.0)]
        sheet = reprinted(
            f, "top-right", True, tuple((x - half + s, p, x + half + s, q) for p, q, s in pieces if q > p)
        )
    failed, _, _, _ = checked(sheet, sheet.fit())
    mark = "top-left" if "square" in what else "top-right"
    side = "right of" if d > 0 else "left of"  # both read across x
    assert len(failed) == 1 and re.fullmatch(
        rf"{mark}, {what}: measures 0\.7\d mm {side} where the fit puts it {place} \(0\.35 mm passes\)",
        failed[0],
    ), failed


# --- a wrong frame fails --------------------------------------------------------------------------

SHIFTS = [
    (0.75, 0),
    (-0.75, 0),
    (0, 0.75),
    (0, -0.75),
    (1, 0),
    (0, -1),
    (1.5, 0),
    (0, 1.5),
    (2, 0),
    (-2, 0),
    (1, 1),
]


@pytest.mark.parametrize("f", FRAMES.values(), ids=FRAMES)
@pytest.mark.parametrize("condition", conditions(BOX))
def test_a_frame_shifted_three_quarters_of_a_millimetre_or_more_fails(f, condition):
    sheet = sheet_for(f, condition)
    for shift in SHIFTS:
        failed, _, _, _ = checked(sheet, sheet.fit(shift))
        assert failed, (shift, failed)


MISFINDS = [0.75, -0.75, 1.0, -1.0, 1.5, -1.5, 2.0, -2.0]


@pytest.mark.parametrize("f", FRAMES.values(), ids=FRAMES)
@pytest.mark.parametrize("condition", conditions(BOX))
@pytest.mark.parametrize("which", MARKS)
def test_one_mark_misfound_three_quarters_of_a_millimetre_or_more_fails_and_is_named(f, condition, which):
    # One mark off moves the fit by 0.2-0.29° or 0.35-0.5 % a millimetre, within what a sheet does;
    # only measuring that mark again shows it, and only that mark fails.
    sheet = sheet_for(f, condition)
    for d in MISFINDS:
        failed, _, _, _ = checked(sheet, misfit(sheet, which, d))
        assert {line.split(",")[0] for line in failed} == {MARKS[which]}, (d, failed)


@pytest.mark.parametrize("f", FRAMES.values(), ids=FRAMES)
@pytest.mark.parametrize("which", MARKS)
def test_the_tolerance_passes_a_quarter_of_a_millimetre_and_refuses_half_a_millimetre(f, which):
    # sensing.A2_CHECK_TOL (0.35 mm) sits between the 0.15 mm a right fit's marks measure again within
    # and the 0.75 mm the reviews' misfinds started at
    sheet = sheet_for(f, "noise")
    for d in (0.25, -0.25):
        assert checked(sheet, misfit(sheet, which, d))[0] == [], d
    for d in (0.5, -0.5):
        assert checked(sheet, misfit(sheet, which, d))[0], d


def test_a_misfound_leg_says_how_far_off_it_measures_at_each_place():
    sheet = Laminate(SHEET_3X3)
    failed, _, _, _ = checked(sheet, misfit(sheet, "tr x", 1.0))
    assert failed == [
        "top-right, the vertical leg: measures 1.00 mm left of where the fit puts it near its corner "
        "(0.35 mm passes)",
        "top-right, the vertical leg: measures 1.00 mm left of where the fit puts it near its end "
        "(0.35 mm passes)",
    ]


SPECK = 0.8  # mm across


def speck(f: session.Frame, which: str, d: float, shade: float = 0.3) -> tuple:
    """A speck of print SPECK across ``d`` mm beside a leg, on the row (or column) the survey measures
    it on, halfway along it: art for ``Laminate``."""
    a, r = f.length / 2, SPECK / 2
    x, y = {
        "bl x": (f.inset + d, f.top + f.height - a),
        "bl y": (f.inset + a, f.top + f.height + d),
        "tr x": (f.inset + f.width + d, f.top + a),
        "tr y": (f.inset + f.width - a, f.top + d),
    }[which]
    return (((x - r, y - r, x + r, y + r), shade),)


@pytest.mark.parametrize("f", FRAMES.values(), ids=FRAMES)
@pytest.mark.parametrize("which", ["bl x", "bl y", "tr x", "tr y"])
@pytest.mark.parametrize("d", [2.2, -2.2, 1.5])
def test_a_fit_through_a_speck_beside_a_leg_is_refused(f, which, d):
    # A review's simulator (2026-12-14): the survey took a speck 0.8 mm across, 2.1-2.2 mm right of the
    # 3x3's bottom-left upright on its search row, for the leg, and the check, measuring it again there,
    # passed a fit whose corners cut 2.2 mm off. Measured at two other places along the leg, the speck
    # isn't there and the leg is: the fit is refused, naming that mark.
    sheet = Laminate(f, art=speck(f, which, d))
    fit = misfit(sheet, which, d)
    failed, _, _, _ = checked(sheet, fit)
    assert failed and {line.split(",")[0] for line in failed} == {MARKS[which]}, failed
    assert checked(sheet, sheet.fit())[0] == []


def reprinted(f: session.Frame, mark: str, upright: bool, boxes: tuple, **kw) -> Laminate:
    """A sheet whose ``mark`` L has its upright (or level) leg printed as ``boxes`` (x0, y0, x1, y1, page
    mm) in black ink instead."""
    sheet = Laminate(f, **kw)
    legs = [i for i, (name, _) in enumerate(a2_sheet.marks(f)) if name == mark]
    del sheet.boxes[legs[0] if upright else legs[1]]
    sheet.boxes += [(box, a2_sheet.INK / a2_sheet.PAPER) for box in boxes]
    return sheet


def test_a_leg_whose_two_places_disagree_is_refused():
    # Each place within the tolerance of the fit, but the two 0.5 mm apart: a jog in the print, or a
    # streak at one of them. The leg isn't one line, and no place on it is to be trusted.
    f = BOX
    x, y0 = f.inset + f.width, f.top
    half, jog = f.thickness / 2 + a2_sheet.SPREAD, 0.5
    sheet = reprinted(
        f,
        "top-right",
        True,
        (
            (x - half, y0 - half, x + half, y0 + 1.0),  # its corner where it was
            (x - half - jog / 2, y0 + 1.0, x + half - jog / 2, y0 + 4.7),  # then jogged left and right
            (x - half + jog / 2, y0 + 4.7, x + half + jog / 2, y0 + f.length + a2_sheet.SPREAD),
        ),
    )
    failed, _, _, _ = checked(sheet, sheet.fit())
    assert len(failed) == 1 and re.fullmatch(
        r"top-right, the vertical leg: measures 0\.4\d mm apart at two places along it \(0\.35 mm passes\)",
        failed[0],
    ), failed


def test_an_l_whose_legs_measure_unlike_is_refused():
    # Glare with a sharp edge along a faint leg leaves a sliver of it that measures as a line 0.5-0.8 mm
    # wide, its middle 0.3-0.55 mm off (a review's simulator): an L's two legs measure alike (the logged
    # loads' narrower leg at least 0.78 of its wider), a sliver doesn't. Here the level leg printed 0.5
    # mm wide, where it lies, seen through a spot as sharp as the logs' sharpest edges (0.18 mm).
    f = BOX
    x, y = f.inset + f.width, f.top
    sharp = {"blur": lambda x, y: 0.4}
    sheet = reprinted(
        f, "top-right", False, ((x - f.length - a2_sheet.SPREAD, y - 0.25, x, y + 0.25),), **sharp
    )
    failed, _, _, _ = checked(sheet, sheet.fit())
    assert len(failed) == 1 and failed[0].startswith("top-right, its legs: they measure"), failed
    assert checked(Laminate(f, **sharp), sheet.fit())[0] == []


# --- what isn't a mark ------------------------------------------------------------------------------

WRONG = {  # (fit kwargs, sheet kwargs, the mark that must fail; None: any)
    "top-right L on the paper's edge": ("edge across", {}, "top-right"),
    "top-right L past it, on the sealed border": ("past across", {"border": True}, "top-right"),
    "bottom-left L on the paper's edge": ("edge down", {}, "bottom-left"),
    "every mark above the paper, on the sealed border": ({"shift": (0, -11)}, {"border": True}, None),
    "the square on a card's print": ({"shift": (25.0, 25.0)}, {"cards": True}, "top-left"),
}


@pytest.mark.parametrize("f", FRAMES.values(), ids=FRAMES)
@pytest.mark.parametrize("condition", conditions(BOX))
@pytest.mark.parametrize("wrong", WRONG)
def test_a_frame_on_the_pouch_the_papers_edge_or_a_cards_print_fails(f, condition, wrong):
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
    failed, _, _, _ = checked(sheet, fit)
    assert failed and (mark is None or mark in {line.split(",")[0] for line in failed}), failed


@pytest.mark.parametrize("f", FRAMES.values(), ids=FRAMES)
@pytest.mark.parametrize("nearer", [0.0, 1.0])
@pytest.mark.parametrize("which", ["tr x", "tr y"])
def test_a_leg_taken_on_the_sealed_borders_line_fails_where_the_line_runs_on(f, nearer, which):
    # Kelsien 14:42 on 2026-12-14 took the paper's top edge for the top-right L's level leg. On a sealed
    # pouch the paper's edge is a dark line a millimetre wide between paper and the bright border: it
    # measures as a line, where a leg would. It doesn't end where a leg does. With the print a millimetre
    # nearer the edge than the layout says, as well.
    g = replace(f, page_w=f.page_w - nearer)
    sheet = Laminate(g, border=True)
    edge = g.page_w + 0.2 - (f.inset + f.width) if which == "tr x" else -0.2 - f.top  # the line's middle
    failed, _, _, _ = checked(sheet, misfit(sheet, which, edge))
    assert any("runs on 1.5 and 2.5 mm past its end" in line for line in failed), failed


def test_a_line_that_runs_on_past_a_legs_end_fails_on_a_right_fit():
    # the end alone: a dark line printed on from the top-right L's upright, where nothing else is wrong
    f = BOX
    x, y = f.inset + f.width, f.top + f.length
    sheet = Laminate(f, art=(((x - 0.575, y, x + 0.575, y + 12.0), 0.17),))
    failed, _, _, _ = checked(sheet, sheet.fit())
    assert len(failed) == 1 and failed[0].startswith("top-right, the vertical leg: a line runs on")
    assert checked(Laminate(f), Laminate(f).fit())[0] == []


@pytest.mark.parametrize("dip", [0.4, 0.5])
def test_a_dip_in_the_paper_at_one_place_past_a_faint_legs_end_is_no_line(dip):
    # A faint leg stands out little, so a dip in the paper of half its depth or so at one place past its
    # end refused a right fit (a review, 2026-12-14). A line runs on at both places, 1.5 and 2.5 mm on.
    f = BOX
    x, y = f.inset + f.width, f.top + f.length + sensing.LEG_END
    blot = (((x - 0.4, y - 0.4, x + 0.4, y + 0.4), 1 - dip),)
    sheet = Laminate(f, faint={"top-right": 0.62}, art=blot)
    failed, events, _, _ = checked(sheet, sheet.fit())
    assert failed == [], failed
    (tr,) = [
        fl
        for e, fl in events
        if e == "check_a2_mark" and fl["mark"] == "top-right" and "vertical" in fl["what"]
    ]
    assert tr["end_depths"][0] > sensing.END_DEPTH  # it would have refused on the one place


def test_no_reading_past_a_legs_end_refuses_the_fit_as_the_link():
    # A reading that gave no number means nothing: the end can't be judged, so the fit isn't passed.
    f = BOX
    end_y = f.top + f.length + sensing.LEG_END
    sheet = Laminate(f)
    blank = lambda x, y: abs(y - (sheet.at[1] + end_y)) < 0.01  # noqa: E731
    failed, _, _, result = checked(sheet, sheet.fit(), blank)
    assert failed == ["top-right, the vertical leg: a reading past its end gave no number"]
    assert {r.kind for r in result.refused} == {"no reading"}
    err = driver.refused(result.refused, "found")
    assert str(err).startswith("The Cameo's sensor gave no reading by the top-right corner")


def test_no_reading_at_the_second_place_past_a_line_is_said_as_the_link():
    # A line runs on 1.5 mm past the top-right upright's end and the reading 2.5 mm past it gave no number:
    # whether it runs on at both places is unknown, so the stop is the link's, not a line's.
    f = BOX
    x, y = f.inset + f.width, f.top + f.length
    sheet = Laminate(f, art=(((x - 0.575, y, x + 0.575, y + 12.0), 0.17),))
    again = sheet.at[1] + f.top + f.length + sensing.LEG_END_AGAIN
    failed, _, _, _ = checked(sheet, sheet.fit(), lambda x, y: abs(y - again) < 0.01)
    assert failed == ["top-right, the vertical leg: a reading past its end gave no number"]


def test_a_reading_with_no_number_is_read_again_by_the_next_place_not_shared():
    # The square's row above its middle and its column left of it meet at an ink corner, read once for
    # both (driver.SHARE). One that gave no number is read again: the column's own reading is unknown too,
    # and it says so, where a reading it never took would have left it to its other place.
    f = BOX
    sheet = Laminate(f)
    corner = (sheet.at[0] + f.inset + survey.PLATEAU, sheet.at[1] + f.top + survey.PLATEAU)
    failed, _, _, result = checked(sheet, sheet.fit(), lambda x, y: math.dist((x, y), corner) < 0.1)
    assert failed == [
        "top-left, the square across: a reading above its middle gave no number",
        "top-left, the square down: a reading left of its middle gave no number",
    ]
    assert {r.kind for r in result.refused} == {"no reading"}


def test_a_shifted_frame_is_refused_mark_by_mark_in_the_print_s_order():
    # The check visits the top-right L first, where the survey ends (driver.VISIT); its stop names the
    # marks as the print orders them, the square first.
    sheet = Laminate(BOX)
    _, _, _, result = checked(sheet, sheet.fit((1.0, 0.0)))
    assert list(dict.fromkeys(r.mark for r in result.refused)) == ["top-left", "top-right", "bottom-left"]
    assert str(driver.refused(result.refused, "found")).startswith(
        "The sensor found every mark, but a second look didn't find the top-left square and the top-right mark"
    )


def test_a_reading_with_no_number_on_a_mark_is_said_as_the_link():
    sheet = Laminate(BOX)
    sx = sheet.at[0] + BOX.inset + proof.SQUARE / 2
    blank = lambda x, y: abs(x - sx) < 1.5 and y < 30  # noqa: E731
    failed, _, _, result = checked(sheet, sheet.fit(), blank)
    assert failed and {r.kind for r in result.refused} == {"no reading"}
    assert str(driver.refused(result.refused, "found")).startswith(
        "The Cameo's sensor gave no reading by the top-left"
    )


def test_a_place_past_the_sensors_reach_is_unknown_not_a_stop():
    # A fit that puts the bottom-left upright 2 mm left of a sheet lying near the mat's left edge sends the
    # check's search past the head's reach: unknown, and the fit refused, where it stopped the run saying
    # the sheet lay too far left.
    f = SHEET_3X3
    sheet = Laminate(f, at=(-0.2, 8.0))
    failed, _, _, _ = checked(sheet, misfit(sheet, "bl x", -2.0))
    assert failed and {line.split(",")[0] for line in failed} == {"bottom-left"}, failed
