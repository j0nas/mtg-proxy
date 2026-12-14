"""The debug sensor's whole registration (``cut --register sensor``) on a simulated laminated sheet
(``a2_sheet``): the placement, the flatness readings, the survey, its fit and the check after it,
through ``driver.cut``. Whatever moves on the sheet (``a2_sheet.conditions``: patches from x0.4 to
x1.5, a slope across every mark, a blurred spot, the quiet point on another patch than its mark), a
right frame fits within 0.1 mm of where the marks lie and passes the check, and the job is cut.

Until 2026-12-14 the survey and the flatness check judged each mark against the quiet point read
beside it before the survey, and fixed levels (A2_INK, A2_PAPER, A2_PAPER_MIN) measured on one sheet:
on these sheets the run stopped as a sheet lifting off the mat, gave up on a mark, or fitted the
square 0.2-0.6 mm off and passed it."""

import math
from dataclasses import replace

import pytest

from a2_sheet import BOX, SHEET_3X3, Laminate, cards, conditions, corners, lifted, quiet_points, slope, spot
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
    assert max(off) <= 0.1, off
    (checked,) = [fields for e, fields in events if e == "sensor_check"]
    assert checked["failed"] == [] and mat.drawn


@pytest.mark.parametrize("turn", [0.6, -0.9])
def test_a_turned_sheet_on_a_patchy_lifted_film_fits_as_well(turn):
    gain = slope(BOX, 0.04, 30, corners(0.5, 1.3, 0.8))
    _, mat, off = register(BOX, turn=turn, gain=gain, blur=lifted(BOX, 1.5))
    assert max(off) <= 0.1, off
    assert mat.drawn


# --- the limits ------------------------------------------------------------------------------------


def test_a_faint_leg_seen_through_a_blurred_spot_is_refused_not_misfitted():
    # A leg printed faint (0.62 of the light, the faintest of 2026-12-13 and 12-14: 0.7 of its paper
    # at its darkest) seen through a spot a quarter wider reads 0.75-0.77 of its paper at its darkest:
    # it no longer stands out (A2_FAINT), and the survey says it can't find the mark. With the spot as
    # on a flat sheet it is found and cut (test_cameo_check_a2, test_cameo_survey).
    with pytest.raises(session.CutError, match=r"Couldn't find the top-right mark"):
        register(BOX, faint={"top-right": 0.62}, blur=lambda x, y: 1.25)
    _, mat, off = register(BOX, faint={"top-right": 0.62})
    assert max(off) <= 0.1 and mat.drawn


def test_a_faint_leg_on_a_patch_past_the_adcs_top_is_refused():
    # On a patch reading x1.5 the paper clips at 616 and the faint leg's darkest reading (0.7 of 870)
    # with it: nothing can tell them apart.
    with pytest.raises(session.CutError, match=r"Couldn't find the top-right mark"):
        register(BOX, faint={"top-right": 0.62}, gain=corners(1.0, 1.5, 1.0))


def test_a_dim_patch_on_the_3x3s_quiet_point_is_refused_by_the_check_not_misfitted():
    # On the 3x3 the check's paper point inside each L lies 0.5 mm from the quiet point. A patch there
    # reading under A2_CHECK_PAPER (0.55) of the paper outside the L fails the check, though the survey
    # fits the sheet right: nothing is cut.
    f = SHEET_3X3
    with pytest.raises(session.CutError, match=r"a second look didn't confirm the top-right mark") as e:
        register(f, gain=spot(quiet_points(f), 0.4, 1.5))
    assert "below the horizontal leg: read" in e.value.detail
    assert "203.0" in e.value.detail.split(" mm apart")[0]


def test_a_patch_two_and_a_half_times_as_bright_is_refused_not_misfitted():
    # x2.5: paper clips at 616 and a black leg's darkest reading (0.34 of 1450) at 0.8 of it no longer
    # stands out. Up to x2 with a slope of 30 % over 10 mm the sheet still fits within 0.1 mm.
    with pytest.raises(session.CutError, match=r"Couldn't find the (bottom-left|top-right) mark"):
        register(BOX, gain=slope(BOX, 0.03, 60, lambda x, y: 2.5))
    _, mat, off = register(BOX, gain=slope(BOX, 0.03, 60, lambda x, y: 2.0))
    assert max(off) <= 0.1 and mat.drawn
