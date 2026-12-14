"""The debug sensor's whole registration (``cut --register sensor``) on a simulated laminated sheet
(``a2_sheet``): the placement, the survey, its fit and the check after it,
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
from mtgproxy.cameo import driver, protocol, reading, session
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
    fit = cut_fit(f, events)
    marks = [(f.inset, f.top), (f.inset + f.width, f.top), (f.inset, f.top + f.height)]
    return events, mat, [math.dist(fit.at(*p), mat.mat(*p)) for p in marks]


def cut_fit(f: session.Frame, events) -> session.Fit:
    """The fit the job was cut through: the survey's, refitted through each mark's middle measure."""
    (s,) = [fields for e, fields in events if e == "sensor_refit"]
    return session.Fit((f.inset, f.top), tuple(s["origin"]), tuple(s["across"]), tuple(s["down"]))


@pytest.mark.parametrize("f", FRAMES.values(), ids=FRAMES)
@pytest.mark.parametrize("condition", conditions(BOX))
def test_a_right_frame_fits_within_a_tenth_of_a_millimetre_and_passes_the_check(f, condition):
    events, mat, off = register(f, **conditions(f)[condition])
    assert max(off) <= (0.15 if condition in WITHIN_015 else 0.1), off
    (checked,) = [fields for e, fields in events if e == "sensor_check"]
    assert checked["failed"] == [] and mat.drawn


def test_the_sensors_own_registration_skips_the_flatness_pass():
    # The quiet points along the top (driver.check_flat) feed nothing on this path: the later TB63
    # checks ignore a2 levels. Skipping them saves the head's 4 s trip along the top of every sheet.
    events, mat, off = register(BOX)
    assert not [e for e, _ in events if e == "quiet"]
    assert max(off) <= 0.1 and mat.drawn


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
    fit = cut_fit(g, events)
    off = math.dist(fit.at(g.inset + g.width, g.top), mat.mat(g.inset + g.width, g.top))
    assert off <= 0.06 if nearer < 2 else 0.2 <= off <= 0.5


# --- what two reviews found on 2026-12-14, through the whole registration ---------------------------


def lay(f: session.Frame, sheet: Laminate, at=LAID, turn: float = 0.0, stretch=(1.0, 1.0)):
    """Cut an outline on ``f`` through the sensor's registration of ``sheet`` lying ``at``, turned
    ``turn`` degrees and printed ``stretch`` times its size: the events, the mat, and how far the fit
    that cut put each mark's corner from where it lies (mm); raises the run's stop."""
    mat = LaminateMat(sheet, at=at, turn=turn, stretch=stretch)
    events, log = record()
    line = outline(f.inset + 20, f.top + 20)
    job = session.Job([line], replace(f, paper_at=LAID), protocol.Blade(), (0.0, 0.0), shapes=[line])
    try:
        driver.cut(job, mat, log, [driver.default_start(job.frame)], check=True, register="sensor")
    except session.CutError:
        assert not mat.drawn
        raise
    fit = cut_fit(f, events)
    marks = [(f.inset, f.top), (f.inset + f.width, f.top), (f.inset, f.top + f.height)]
    return events, mat, [math.dist(fit.at(*p), mat.mat(*p)) for p in marks]


def speck(f: session.Frame, d: float, shade: float) -> tuple:
    """A speck of print 0.8 mm across, ``d`` mm right of the bottom-left L's upright, on the row the survey
    looks for it on."""
    x, y = f.inset + d, f.top + f.height - f.length / 2
    return (((x - 0.4, y - 0.4, x + 0.4, y + 0.4), shade),)


@pytest.mark.parametrize("d", [2.1, 2.2])
def test_a_pale_speck_beside_the_bottom_left_upright_is_passed_over(d):
    # A review's simulator (2026-12-14): on a 3x3 turned 0.3°, the survey took a speck 0.8 mm across at
    # 0.6 of the paper, 2.1-2.2 mm right of the bottom-left upright on its search row, for the leg, and
    # the fit cut 2.2 mm off. It stands out under half as far as the L's level leg: the next line, the
    # leg, is taken. Seen through a spot as sharp as the reviewer's (0.27 mm), where the speck stands out.
    f = SHEET_3X3
    sharp = {"blur": lambda x, y: 0.6}
    _, mat, off = lay(f, Laminate(f, art=cards(f) + speck(f, d, 0.6), **sharp), turn=0.3)
    assert max(off) <= 0.1 and mat.drawn


@pytest.mark.parametrize("d", [1.6, 2.2])
def test_a_dark_speck_beside_the_bottom_left_upright_is_never_cut_through(d):
    # As dark as the leg, the speck stands out as far: if the survey takes it, the check measures the leg
    # near its corner and its end, where the speck isn't, and refuses the fit; it never cuts through it.
    f = SHEET_3X3
    try:
        _, mat, off = lay(f, Laminate(f, art=cards(f) + speck(f, d, 0.17)), turn=0.3)
    except session.CutError as e:
        assert "a second look didn't find the bottom-left mark" in str(e)
    else:
        assert max(off) <= 0.1 and mat.drawn


def test_a_refused_second_look_stops_the_cut():
    # a dark line printed on past the top-right upright's end, where nothing else is wrong: the check
    # refuses the fit, and nothing is cut
    f = BOX
    x, y = f.inset + f.width, f.top + f.length
    sheet = Laminate(f, art=(((x - 0.575, y, x + 0.575, y + 12.0), 0.17),))
    with pytest.raises(session.CutError, match=r"a line runs on past the end of the top-right mark"):
        lay(f, sheet)


@pytest.mark.parametrize(("f", "turn"), [(SHEET_3X3, -0.5), (SHEET_3X3, -0.9), (BOX, -0.9)])
def test_a_sheet_turned_anticlockwise_on_a_sealed_pouch_fits(f, turn):
    # A review's simulator: on a sealed pouch the dark line at the paper's left edge, about 1 mm wide,
    # lay within the bottom-left upright's search when the sheet was turned 0.4° or more anticlockwise
    # (0.8° on the deck box), was taken for the leg, and with no level leg beside it the search stopped.
    # 14 of 168 logged 3x3 loads were turned 0.36° or more that way. The next line is tried.
    _, mat, off = lay(f, Laminate(f, art=cards(f), border=True), turn=turn)
    assert max(off) <= 0.1 and mat.drawn


def disc(f: session.Frame, past: float, level: float):
    """Glare ``level`` over the square, ending ``past`` mm past its edges (a soft 0.3 mm edge)."""
    cx, cy = f.inset + 2.5, f.top + 2.5

    def offset(x: float, y: float) -> float:
        return level * a2_sheet._phi((2.575 + past - math.dist((x, y), (cx, cy))) / 0.3)

    return offset


@pytest.mark.parametrize(
    ("f", "past"), [(BOX, 1.5), (BOX, 2.5), (SHEET_3X3, 1.1), (SHEET_3X3, 1.5), (SHEET_3X3, 2.5)]
)
def test_glare_over_the_square_that_ends_short_of_its_far_paper_fits(f, past):
    # A review's simulator: glare over the square that ends 1-3.5 mm past it leaves the paper 6 mm on,
    # which the placement and the survey judged the square against, dimmer than the square's lifted ink
    # (Kelsien's square 335 beside paper clipped at 616), and the sheet stopped "Couldn't find". The paper
    # just past the square's edge, on the glare, stands for it, 0.75 mm past where 1.25 isn't on the glare.
    # Glare ending a millimetre or less past the square is a limit: the check, measuring 1.25 mm off its
    # middle, finds it ending nearer still, and refuses the fit.
    _, mat, off = lay(f, Laminate(f, art=cards(f), gain=lambda x, y: 0.45, offset=disc(f, past, 300)))
    assert max(off) <= 0.1 and mat.drawn


@pytest.mark.parametrize("f", FRAMES.values(), ids=FRAMES)
def test_a_square_under_glare_lying_off_where_expected_is_hunted_and_fits(f):
    # The hunt judges each reading against the paper 5.9 mm right of it, past any square holding it; with
    # glare over the square that ends 2 mm past it, the paper just past its right edge stands for it.
    sheet = Laminate(f, art=cards(f), gain=lambda x, y: 0.45, offset=disc(f, 2.0, 300))
    events, mat, off = lay(f, sheet, at=(LAID[0] + 3.5, LAID[1]))
    assert any(e == "hunt" for e, _ in events) and max(off) <= 0.1 and mat.drawn


@pytest.mark.parametrize("f", FRAMES.values(), ids=FRAMES)
def test_a_square_that_doesnt_measure_on_its_row_is_measured_above_and_below_it(f):
    # glare 2 mm across on its right edge, on the row the placement put its middle on, lifts that edge's
    # ink past halfway: the square measures there as too narrow
    cx, cy = f.inset + 5.0, f.top + 2.5

    def offset(x: float, y: float) -> float:
        return 300 * a2_sheet._phi((1.0 - math.dist((x, y), (cx, cy))) / 0.15)

    _, mat, off = lay(f, Laminate(f, art=cards(f), gain=lambda x, y: 0.6, offset=offset))
    assert max(off) <= 0.1 and mat.drawn


@pytest.mark.parametrize("f", FRAMES.values(), ids=FRAMES)
@pytest.mark.parametrize("degrees", [0, 90, 180])
@pytest.mark.parametrize("level", [300, 350])
def test_a_sharp_glare_edge_across_the_squares_middle_fits(f, degrees, level):
    # The glare clips the paper on its side of the square and lifts the ink there: that side's depth came
    # out under half the other's (350), or over half and a line between the two sides' ink readings put
    # the far edge millimetres out (300). Each edge goes on its own side's ink and paper.
    ux, uy = math.cos(math.radians(degrees)), math.sin(math.radians(degrees))
    cx, cy = f.inset + 2.5, f.top + 2.5

    def offset(x: float, y: float) -> float:
        return level * a2_sheet._phi(((x - cx) * ux + (y - cy) * uy) / 0.05)

    # the clipped side's halfway lies too near the ink (a2_sheet.CLIPS): up to 0.18 mm here
    _, mat, off = lay(f, Laminate(f, art=cards(f), gain=lambda x, y: 0.8, offset=offset))
    assert max(off) <= 0.2 and mat.drawn


@pytest.mark.parametrize(("amp", "at"), [(100, 4.7), (150, 5.0), (200, 5.3)])
def test_a_glare_spot_on_the_squares_edge_where_the_survey_measured_it_moves_the_cut_none(amp, at):
    # A review's simulator: a glare spot 1.6-2.4 mm across on the square's right edge at its middle row,
    # where the survey measures it, put the fit 0.2-0.34 mm off, and the check, measuring off that row,
    # passed it. The cut goes through the middle of each mark's three measures, two of them clear of it.
    f = BOX
    cx, cy = f.inset + at, f.top + 2.5

    def offset(x: float, y: float) -> float:
        return amp * a2_sheet._phi((0.8 - math.dist((x, y), (cx, cy))) / 0.15)

    events, mat, off = lay(f, Laminate(f, gain=lambda x, y: 0.6, offset=offset))
    (s,) = [fields for e, fields in events if e == "surveyed"]
    first = session.Fit((f.inset, f.top), tuple(s["origin"]), tuple(s["across"]), tuple(s["down"]))
    surveyed = math.dist(first.at(f.inset, f.top), mat.mat(f.inset, f.top))
    assert max(off) <= 0.05 and surveyed >= 0.2 and mat.drawn, (off, surveyed)


def test_a_turned_sheets_check_reads_each_place_once_where_the_halving_would():
    # driver.SHARE: the check reads the square across through a row and down through a column that meet
    # at each of its ink corners, 0.01-0.03 mm apart through a fit turned up to 1°; each is read once.
    f = SHEET_3X3
    events, _, off = lay(f, Laminate(f, art=cards(f)), turn=0.8)
    shared = [fl for e, fl in events if e == "check_read" and "shared" in fl]
    assert len(shared) == 4 and {fl["what"] for fl in shared} == {"the square down"}, shared
    assert max(off) <= 0.1
    # and every other reading the check takes where the halving would (survey.verify_*): 96 in all
    assert [fl["checked"] for e, fl in events if e == "sensor_check"] == [96]


def test_a_sheet_laid_past_the_sensors_reach_says_so():
    # A review: a 3x3 laid 0.55 mm or more left of the mat's zero puts the paper left of its square past
    # the head's reach; the survey read nothing there and said it couldn't find the square.
    f = SHEET_3X3
    with pytest.raises(
        session.CutError, match=r"The sheet lies too far left for the sensor to reach its left marks"
    ):
        lay(f, Laminate(f, art=cards(f)), at=(-0.7, 0.0))


def test_marks_printed_a_little_further_apart_than_the_print_says_are_refused_as_the_print():
    # survey.A2_LIMITS: 0.5 % on the debug sensor (TB63_LIMITS take 1.5 %). A sheet printed 0.6 % larger
    # isn't the print, and the stop says to check it printed at 100 %, where it blamed a misread.
    f = BOX
    with pytest.raises(session.CutError, match=r"Check the sheet was printed at 100 %") as e:
        lay(f, Laminate(f, art=cards(f)), stretch=(1.006, 1.0))
    assert "0.60 % further apart across than printed" in e.value.detail


class BlankMat(LaminateMat):
    """``LaminateMat`` whose a2 gives no number where ``blank(page x, page y)``."""

    def __init__(self, sheet: Laminate, blank, **kw):
        super().__init__(sheet, **kw)
        self.blank = blank

    def write(self, data: bytes) -> None:
        n = len(self.pending)
        super().write(data)
        if len(self.pending) > n and self.light and self.unlocked:
            y, x = self.g9
            if self.blank(*self.page(x + reading.SENSOR_RIGHT, y)):
                self.pending[-1] = b"  ERR\x03"


def test_a_reading_with_no_number_at_a_mark_stops_as_the_link_not_as_a_mark_not_found():
    # A review: a reading that gave no number left whatever needed it unknown, and the stop said it
    # couldn't find the mark. It says what happened.
    f = BOX
    x, y = f.inset, f.top + f.height - f.length / 2  # the bottom-left upright, where the survey reads it
    mat = BlankMat(Laminate(f), lambda px, py: abs(py - y) < 0.05 and abs(px - x) < 2.0, at=LAID)
    _, log = record()
    line = outline(f.inset + 20, f.top + 20)
    job = session.Job([line], replace(f, paper_at=LAID), protocol.Blade(), (0.0, 0.0), shapes=[line])
    with pytest.raises(
        session.CutError, match=r"The Cameo's sensor gave no reading by the bottom-left corner"
    ) as e:
        driver.cut(job, mat, log, [driver.default_start(job.frame)], check=True, register="sensor")
    assert "came back as no number" in e.value.detail and not mat.drawn
