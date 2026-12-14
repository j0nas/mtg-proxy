"""The debug sensor's whole registration (``cut --register sensor``) on a simulated laminated sheet
(``a2_sheet``): the placement, the flatness readings, the survey, its fit and the check after it,
through ``driver.cut``. Whatever moves on the sheet (``a2_sheet.conditions``: patches from x0.4 to
x1.5, a slope across every mark, glare, a bump or a step in brightness beside a mark, a blurred spot,
noise, faint marks), a right frame fits within 0.1 mm of where the marks lie and passes the check, and
the job is cut; within 0.15 mm where the paper on one side of a mark reads past the ADC's top.

Until 2026-12-14 the survey and the flatness check judged each mark against the quiet point read
beside it before the survey, and fixed levels (A2_INK, A2_PAPER, A2_PAPER_MIN) measured on one sheet:
on these sheets the run stopped as a sheet lifting off the mat, gave up on a mark, or fitted the
square 0.2-0.6 mm off and passed it."""

import math
from dataclasses import replace

import pytest

import a2_sheet
from a2_sheet import (
    BOX,
    CLIPS,
    SHEET_3X3,
    WITHIN_015,
    Laminate,
    cards,
    conditions,
    corners,
    lifted,
    quiet_points,
    slope,
    spot,
)
from mtgproxy.cameo import driver, protocol, session
from test_cameo_survey import A2Mat, outline, record

LAID = (3.6, 0.0)  # where the sheet lies on the mat, about: the sensor can't reach left of 1.7 mm
FRAMES = {"deck box": BOX, "3x3": SHEET_3X3}


class LaminateMat(A2Mat):
    """``A2Mat`` reading a2 off a simulated laminated sheet, in page mm through the mat's own placing
    of the sheet (``at``, ``turn``)."""

    def __init__(self, sheet: Laminate, **kw):
        super().__init__(**kw)
        self.sheet = sheet

    def a2(self, mx: float, my: float) -> int:
        return self.sheet.page_level(*self.page(mx, my))


def register(f: session.Frame, at=LAID, turn: float = 0.0, **sheet_kw):
    """Cut an outline on ``f`` through the sensor's registration of a laminated sheet lying ``at``,
    turned ``turn`` degrees: the session's events, the mat, and how far the fit put each mark's
    corner (the square's, the top-right L's, the bottom-left L's) from where it lies, mm."""
    sheet = Laminate(f, art=cards(f), **sheet_kw)
    mat = LaminateMat(sheet, at=at, turn=turn)
    events, log = record()
    line = outline(f.inset + 20, f.top + 20)
    job = session.Job([line], replace(f, paper_at=LAID), protocol.Blade(), (0.0, 0.0), shapes=[line])
    driver.cut(job, mat, log, [driver.default_start(job.frame)], check=True, register="sensor")
    (s,) = [fields for e, fields in events if e == "surveyed"]
    fit = session.Fit((f.inset, f.top), tuple(s["origin"]), tuple(s["across"]), tuple(s["down"]))
    marks = [(f.inset, f.top), (f.inset + f.width, f.top), (f.inset, f.top + f.height)]
    return events, mat, [math.dist(fit.at(*p), mat.mat(*p)) for p in marks]


@pytest.mark.parametrize("f", FRAMES.values(), ids=FRAMES)
@pytest.mark.parametrize("condition", conditions(BOX))
def test_a_right_frame_fits_within_a_tenth_of_a_millimetre_and_passes_the_check(f, condition):
    events, mat, off = register(f, **conditions(f)[condition])
    assert max(off) <= (0.15 if condition in WITHIN_015 else 0.1), off
    (checked,) = [fields for e, fields in events if e == "sensor_check"]
    assert checked["failed"] == [] and mat.drawn


@pytest.mark.parametrize("f", FRAMES.values(), ids=FRAMES)
@pytest.mark.parametrize("condition", sorted(CLIPS))
def test_what_moves_a_fit_past_a_tenth_of_a_millimetre_is_the_adc_clipping_the_paper(
    f, condition, monkeypatch
):
    monkeypatch.setattr(a2_sheet, "CLIP", 10**6)
    _, _, off = register(f, **conditions(f)[condition])
    assert max(off) <= 0.06, off


@pytest.mark.parametrize("turn", [0.6, -0.9])
def test_a_turned_sheet_on_a_patchy_lifted_film_fits_as_well(turn):
    gain = slope(BOX, 0.04, 30, corners(0.5, 1.3, 0.8))
    _, mat, off = register(BOX, turn=turn, gain=gain, blur=lifted(BOX, 1.5))
    assert max(off) <= 0.1, off
    assert mat.drawn


# --- the limits ------------------------------------------------------------------------------------


def test_a_leg_too_faint_to_stand_out_is_refused_not_misfitted():
    # A leg printed at 0.8 of the light (0.86 of its paper at its darkest, fainter than any the logs
    # read) through a spot half as wide again is found and fits; one at 0.95 stands under A2_CONTRAST
    # over its paper and the survey says it can't find the mark.
    _, mat, off = register(BOX, faint={"top-right": 0.8}, blur=lambda x, y: 1.5)
    assert max(off) <= 0.1 and mat.drawn
    with pytest.raises(session.CutError, match=r"Couldn't find the top-right mark"):
        register(BOX, faint={"top-right": 0.95})


def test_a_faint_leg_on_a_patch_past_the_adcs_top_is_refused():
    # On a patch reading x1.5 the paper clips at 616 and the faint leg's darkest reading (0.7 of 870)
    # with it: nothing can tell them apart.
    with pytest.raises(session.CutError, match=r"Couldn't find the top-right mark"):
        register(BOX, faint={"top-right": 0.62}, gain=corners(1.0, 1.5, 1.0))


def test_a_dim_patch_on_the_3x3s_quiet_point_no_longer_matters():
    # On the 3x3 the earlier check's paper point inside each L lay 0.5 mm from the quiet point, and a
    # patch there under 0.55 of the paper outside the L refused a right fit. Nothing is judged there now.
    f = SHEET_3X3
    _, mat, off = register(f, gain=spot(quiet_points(f), 0.4, 1.5))
    assert max(off) <= 0.1 and mat.drawn


def test_a_patch_two_and_a_half_times_as_bright_is_refused_not_misfitted():
    # x2.5: paper clips at 616 and a black mark's darkest readings (0.34 of 1450 on a leg) no longer
    # stand out. Up to x2 with a slope of 30 % over 10 mm the sheet still fits within 0.1 mm.
    with pytest.raises(
        session.CutError, match=r"Couldn't find the (top-left square|bottom-left mark|top-right mark)"
    ):
        register(BOX, gain=slope(BOX, 0.03, 60, lambda x, y: 2.5))
    _, mat, off = register(BOX, gain=slope(BOX, 0.03, 60, lambda x, y: 2.0))
    assert max(off) <= 0.1 and mat.drawn


@pytest.mark.parametrize("nearer", [1.0, 1.5, 2.5])
def test_an_l_within_a_millimetre_of_a_sealed_pouchs_edge_is_a_limit(nearer):
    # The 3x3's top-right L lies 3.5 mm from the paper's right edge. Printed up to 1.5 mm nearer it, the
    # sheet fits where its marks lie. Printed 2.5 mm nearer, on a pouch sealed past the paper, the L's
    # upright leg lies a millimetre from the dark line at the paper's edge, the two measure as one
    # line, and the fit comes out 0.3-0.4 mm wide of the L, the check measuring the same: a limit.
    f = replace(SHEET_3X3, page_w=SHEET_3X3.page_w - nearer)
    sheet = Laminate(f, art=cards(SHEET_3X3), border=True)
    mat = LaminateMat(sheet, at=LAID)
    events, log = record()
    g = SHEET_3X3
    line = outline(g.inset + 20, g.top + 20)
    job = session.Job([line], replace(g, paper_at=LAID), protocol.Blade(), (0.0, 0.0), shapes=[line])
    driver.cut(job, mat, log, [driver.default_start(job.frame)], check=True, register="sensor")
    (s,) = [fields for e, fields in events if e == "surveyed"]
    fit = session.Fit((g.inset, g.top), tuple(s["origin"]), tuple(s["across"]), tuple(s["down"]))
    off = math.dist(fit.at(g.inset + g.width, g.top), mat.mat(g.inset + g.width, g.top))
    assert off <= 0.06 if nearer < 2 else 0.2 <= off <= 0.5
