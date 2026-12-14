"""The check after the sensor's fit, on the debug sensor (a2): every mark measured again where the fit
puts it, with the survey's own method, and the fit refused where a mark measures more than
``sensing.A2_CHECK_TOL`` from it, or a leg runs on past its end (``driver.check_a2``).

Three marks give the fit six numbers and it has six, so it passes through whatever the survey measured:
a mark misfound by a millimetre shows only as 0.35-0.5 % of stretch or 0.2-0.29° of shear. So the check
is tested on single marks misfound, each mark on each axis, not only on whole frames shifted, under every
condition the simulator has (``a2_sheet.conditions``: patches, slopes, glare, bumps, steps, a blurred
spot, noise, faint marks). Until 2026-12-14 the check judged brightness at fixed points: it passed a
frame 1-1.25 mm off on a patchy sheet, and every single mark misfound by a millimetre."""

from dataclasses import replace

import pytest

from a2_sheet import BOX, SHEET_3X3, WITHIN_015, Laminate, cards, conditions
from mtgproxy.cameo import driver, proof, sensing, session, survey
from test_cameo_survey import record

FRAMES = {"deck box": BOX, "3x3": SHEET_3X3}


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


def checked(sheet: Laminate, fit: session.Fit, checks=None) -> tuple[list[str], list, Machine]:
    """What the check refuses through ``fit``, its log, and the machine it read."""
    events, log = record()
    machine = Machine(sheet)
    failed = driver.check_a2(machine, replace(sheet.f, fit=fit), log, checks)
    return failed, events, machine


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
    failed, events, _ = checked(sheet, sheet.fit())
    assert failed == []
    measures = [fields for e, fields in events if e == "check"]
    assert len(measures) == 6  # the square across and down, and four legs
    # each mark measures again within 0.1 mm of where it lies (a2_sheet.WITHIN_015: 0.15)
    most = 0.15 if condition in WITHIN_015 else 0.1
    assert all(abs(m["measured"] - m["fitted"]) <= most for m in measures), measures


def test_the_check_takes_the_head_past_each_mark_once_and_reads_about_sixty_times():
    sheet = Laminate()
    _, events, machine = checked(sheet, sheet.fit())
    order = [(fields["mark"], fields["what"]) for e, fields in events if e == "check"]
    assert order == [
        ("top-left", "the square across"),
        ("top-left", "the square down"),
        ("top-right", "the vertical leg"),
        ("top-right", "the horizontal leg"),
        ("bottom-left", "the vertical leg"),
        ("bottom-left", "the horizontal leg"),
    ]
    tl = [x < 148 and y < 105 for x, y in machine.sensor.read]  # the head leaves the top-left once
    assert tl == sorted(tl, reverse=True)
    assert 50 <= len(machine.sensor.read) <= 70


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
        failed, _, _ = checked(sheet, sheet.fit(shift))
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
        failed, _, _ = checked(sheet, misfit(sheet, which, d))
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


def test_a_misfound_leg_says_how_far_off_it_measures():
    sheet = Laminate(SHEET_3X3)
    failed, _, _ = checked(sheet, misfit(sheet, "tr x", 1.0))
    assert failed == [
        "top-right, the vertical leg: measures 1.00 mm left of where the fit puts it (0.35 mm passes)"
    ]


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
    failed, _, _ = checked(sheet, fit)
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
    failed, _, _ = checked(sheet, misfit(sheet, which, edge))
    assert any("runs on 1.5 mm past its end" in line for line in failed), failed


def test_a_line_that_runs_on_past_a_legs_end_fails_on_a_right_fit():
    # the end alone: a dark line printed on from the top-right L's upright, where nothing else is wrong
    f = BOX
    x, y = f.inset + f.width, f.top + f.length
    sheet = Laminate(f, art=(((x - 0.575, y, x + 0.575, y + 12.0), 0.17),))
    failed, _, _ = checked(sheet, sheet.fit())
    assert len(failed) == 1 and failed[0].startswith("top-right, the vertical leg: a line runs on")
    assert checked(Laminate(f), Laminate(f).fit())[0] == []


# --- some marks only ---------------------------------------------------------------------------


def test_given_only_one_ls_legs_it_measures_those():
    # driver.held passes sensing.legs(frame): until 2026-12-14 a2's check needed each mark's paper
    # points among its checks and refused a right frame given only the legs
    sheet = Laminate(SHEET_3X3)
    legs = sensing.legs(SHEET_3X3)
    failed, events, _ = checked(sheet, sheet.fit(), legs)
    assert failed == []
    assert [(fields["mark"], fields["what"]) for e, fields in events if e == "check"] == [
        ("top-right", "the vertical leg"),
        ("top-right", "the horizontal leg"),
    ]
    assert checked(sheet, misfit(sheet, "tr y", 1.0), legs)[0]
