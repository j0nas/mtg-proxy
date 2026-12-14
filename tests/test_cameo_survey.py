"""The sensor's own registration (``survey``) and the scan's run-ups past the print, on a machine whose
3x3 sheet lies turned, stretched and off on the mat: TB63 reads the ink under a small spot, TB123
finds, misses or misreads the marks as told, and every cut is checked where it lands on the page."""

import json
import math
import re
from dataclasses import replace
from pathlib import Path

import pytest

from mtgproxy.cameo import driver, geometry, proof, protocol, reading, session, survey
from mtgproxy.cameo.transport import RecordingTransport

# a4-standard-3x3: portrait A4, the square 3.5 mm in and 9 mm down, 6 mm legs, nine cards.
FRAME = session.Frame(page_w=210, page_h=297, inset=3.5, width=203, height=279, length=6.0, inset_y=9.0)
CARDS = [(9.2287 + c * 64.262, 15.24 + r * 89.2387) for c in range(3) for r in range(3)]
BLEED = 0.7  # mm the engine prints each card past its outline
INK, PAPER = 255, 150
SPOT = 0.6  # mm: the side of the patch the sensor reads


def outline(x0: float, y0: float) -> geometry.Polyline:
    return geometry.Polyline(((x0, y0), (x0 + 63, y0), (x0 + 63, y0 + 88), (x0, y0 + 88), (x0, y0)))


SHAPES = [outline(x, y) for x, y in CARDS]


def ink_boxes(f: session.Frame) -> list[tuple[float, float, float, float]]:
    """Every printed rectangle, page mm: the square, each L's two legs, and the cards with their bleed."""
    x0, y0, t = f.inset, f.top, f.thickness / 2
    out = [(x0, y0, x0 + proof.SQUARE, y0 + proof.SQUARE)]
    for _, (i, j), (sx, sy) in proof.L_MARKS:
        cx, cy = x0 + i * f.width, y0 + j * f.height
        ex, ey = cx + sx * f.length, cy + sy * f.length
        out.append((min(cx - t, ex), cy - t, max(cx + t, ex), cy + t))
        out.append((cx - t, min(cy - t, ey), cx + t, max(cy + t, ey)))
    out += [(x - BLEED, y - BLEED, x + 63 + BLEED, y + 88 + BLEED) for x, y in CARDS]
    return out


class Mat(RecordingTransport):
    """A Cameo with a sheet whose paper corner lies ``at`` (x, y) mm on the mat, turned ``turn``
    degrees clockwise about it and printed ``stretch`` (x, y) times its size. Moves before a scan are
    in the mat's frame. TB12x answers ``scan``: "found" installs the frame the marks really make,
    "misread" the same with the bottom-left L ``misread`` (x, y) mm off, "missed" finds nothing and
    leaves the mat's frame. Every draw is kept as the page points the blade went down on."""

    def __init__(self, at=(1.0, -1.0), turn=0.0, stretch=(1.0, 1.0), scan="found", misread=(0.0, -5.6)):
        super().__init__(
            lambda *a, **k: None, {b"\x1b\x05": b"0\x03", b"FG": driver.FIRMWARE, b"TB60": b"    0\x03"}
        )
        self.at, self.turn, self.stretch, self.scan, self.misread = at, turn, stretch, scan, misread
        self.head = (0.0, 0.0)  # (y, x) as commanded
        self.frame_map = None  # commanded (x, y) → mat (x, y) after a scan that found the marks
        self.boxes = ink_boxes(FRAME)
        self.told: tuple[float, float] | None = None
        self.drawn: list[tuple[float, float]] = []  # page points, in order

    def mat(self, x: float, y: float) -> tuple[float, float]:
        a = math.radians(self.turn)
        u, v = x * self.stretch[0], y * self.stretch[1]
        return self.at[0] + u * math.cos(a) - v * math.sin(a), self.at[1] + u * math.sin(a) + v * math.cos(a)

    def page(self, mx: float, my: float) -> tuple[float, float]:
        a = math.radians(self.turn)
        dx, dy = mx - self.at[0], my - self.at[1]
        u, v = dx * math.cos(a) + dy * math.sin(a), -dx * math.sin(a) + dy * math.cos(a)
        return u / self.stretch[0], v / self.stretch[1]

    def on_mat(self, y: float, x: float) -> tuple[float, float]:
        if self.frame_map is None:
            return x, y
        return self.frame_map(x, y)

    def level(self, mx: float, my: float) -> int:
        n, hits = 5, 0
        for i in range(n):
            for j in range(n):
                px, py = self.page(mx + (i / (n - 1) - 0.5) * SPOT, my + (j / (n - 1) - 0.5) * SPOT)
                hits += any(x0 <= px <= x1 and y0 <= py <= y1 for x0, y0, x1, y1 in self.boxes)
        return round(PAPER + (INK - PAPER) * hits / n**2)

    def install(self, h: float, w: float) -> None:
        f = FRAME
        o = self.mat(f.inset, f.top)
        tr = self.mat(f.inset + f.width, f.top)
        bl = self.mat(f.inset, f.top + f.height)
        if self.scan == "misread":
            bl = (bl[0] + self.misread[0], bl[1] + self.misread[1])
        ax, ay = (tr[0] - o[0]) / w, (tr[1] - o[1]) / w
        dx, dy = (bl[0] - o[0]) / h, (bl[1] - o[1]) / h
        self.frame_map = lambda u, v: (o[0] + u * ax + v * dx, o[1] + u * ay + v * dy)

    def write(self, data: bytes) -> None:
        replies = []
        for cmd in data.split(b"\x03"):
            text = cmd.decode("latin1")
            if text.startswith("TB12"):
                h, w = (int(v) / 20 for v in text.split(",")[1:3])
                self.told = (h, w)
                self.frame_map = None
                if self.scan != "missed":
                    self.install(h, w)
                replies.append(b"    1\x03" if self.scan == "missed" else b"    0\x03")
            elif text.startswith("M") and "," in text:
                self.head = tuple(int(v) / 20 for v in text[1:].split(","))
            elif text[:1] == "D" and text[1:2] in "-0123456789" and "," in text:
                vals = [int(v) / 20 for v in text[1:].split(",")]
                for y, x in zip(vals[::2], vals[1::2], strict=True):
                    self.head = (y, x)
                    self.drawn.append(self.page(*self.on_mat(y, x)))
            elif text.startswith("TB63"):
                replies.append(f"{self.level(*self.on_mat(*self.head)):5d}\x03".encode())
        super().write(data)
        self.pending.extend(replies)


def record():
    out = []

    class Log(session.SessionLog):
        def __call__(self, event, **fields):
            out.append((event, fields))

        def say(self, message, detail=None, warn=False):
            out.append(("say", {"message": message if not detail else f"{message} | {detail}"}))

    return out, Log(None)


def card_job(at=(1.0, -1.0)) -> session.Job:
    """The bottom-left card's outline: the cut nearest the marks the scan misses on a turned sheet."""
    return session.Job(
        [outline(*CARDS[2])], replace(FRAME, paper_at=at), protocol.Blade(), (0.0, 0.0), shapes=SHAPES
    )


def cut(mat: Mat, at=(1.0, -1.0)):
    events, log = record()
    j = card_job(at)
    driver.cut(j, mat, log, [driver.default_start(j.frame)], check=True)
    return events


def landed(mat: Mat, tol: float) -> None:
    """Every point the blade went down on lies on the card's outline, within ``tol`` mm."""
    x0, y0 = CARDS[2]
    assert mat.drawn
    for px, py in mat.drawn:
        off = min(abs(px - x0), abs(px - x0 - 63), abs(py - y0), abs(py - y0 - 88))
        assert off <= tol, (px, py)


def said(events):
    return [f["message"] for e, f in events if e == "say"]


def test_the_scan_is_told_a_frame_whose_run_ups_start_past_the_cards_print():
    assert driver.run_ups(FRAME, SHAPES) == (5.5, 6.05)  # 283.5 mm down, 202.55 across: past 281.7 and 200.8
    assert driver.run_ups(FRAME, []) == (0.0, 0.0)
    f = replace(FRAME, run_up=(5.5, 6.0))
    assert f.scan_size == (284.5, 209.0)
    y, x = f.machine(FRAME.inset + 100, FRAME.top + 200)
    assert (y, x) == pytest.approx((200 * 284.5 / 279, 100 * 209 / 203))  # undone by the scan's own scaling


def test_a_straight_sheet_registers_by_the_scan_and_cuts_on_the_line():
    mat = Mat()
    events = cut(mat)
    assert mat.told == (284.5, 209.05)  # TB123,5690,4181
    assert not any(e == "survey" for e, _ in events)
    landed(mat, 0.05)


@pytest.mark.parametrize("turn", [0.6, -0.9, 1.1])
def test_a_turned_sheet_the_scan_misses_is_found_by_the_sensor_and_cut_on_the_line(turn):
    mat = Mat(turn=turn, scan="missed", stretch=(1.002, 0.998))
    events = cut(mat)
    (fit,) = [f for e, f in events if e == "surveyed"]
    assert fit["turn"] == pytest.approx(turn, abs=0.03)
    assert any(
        m.startswith("Marks found with the sensor;") and "the sensor found every mark" in m
        for m in said(events)
    )
    landed(mat, 0.15)


def test_a_frame_the_check_disagrees_with_is_surveyed_through_and_cut_on_the_line():
    # The scan takes the bottom-left card's corner for the bottom-left L, 5.6 mm above it.
    mat = Mat(turn=0.4, scan="misread")
    events = cut(mat)
    assert any(
        m.startswith("The marks don't read where the Cameo's scan put them")
        and "bottom-left" in m.partition(" | ")[2]
        for m in said(events)
    )
    assert any(e == "surveyed" for e, _ in events)
    landed(mat, 0.15)


def test_a_mark_the_sensor_cant_find_stops_before_anything_is_cut():
    mat = Mat(scan="missed")
    mat.boxes = [b for b in mat.boxes if not (b[0] < 10 and b[1] > 270)]  # no bottom-left L at all
    with pytest.raises(session.CutError, match="Couldn't find the bottom-left mark") as e:
        cut(mat)
    assert "found no bottom-left L within 7 mm" in e.value.detail
    assert not mat.drawn


def test_a_fit_whose_edges_arent_square_is_refused():
    fit = session.Fit((3.5, 9.0), (0.0, 0.0), (1.0, 0.0), (math.sin(math.radians(1)), 1.0))
    assert "off square" in survey.judge(fit)
    assert survey.judge(session.Fit((3.5, 9.0), (0.0, 0.0), (1.0, 0.0), (0.0, 1.0))) is None
    assert "further apart down" in survey.judge(session.Fit((3.5, 9.0), (0.0, 0.0), (1.0, 0.0), (0.0, 1.03)))


def test_every_logged_a2_fit_passes_the_debug_sensors_limits():
    # survey.A2_LIMITS: the 182 fits of output/cut (2026-11-11 to 12-14), 134 of which cut, came out
    # 0.02° to 0.36° off square and -0.22 % to +0.29 % as far apart as printed
    fits = json.loads((Path(__file__).parent / "fixtures" / "a2_fits.json").read_text())
    assert len(fits) == 182 and sum(r["cut"] for r in fits) == 134
    for r in fits:
        fit = session.Fit((0.0, 0.0), (0.0, 0.0), tuple(r["across"]), tuple(r["down"]))
        assert survey.judge(fit, limits=survey.A2_LIMITS) is None, r["run"]


def sheared(across: float = 1.0, down: float = 1.0, degrees: float = 0.21) -> session.Fit:
    """A fit ``degrees`` off square (the machine's own shear, 0.21° on the logged fits), its marks
    ``across`` and ``down`` times as far apart as printed."""
    a = math.radians(degrees)
    return session.Fit((0.0, 0.0), (0.0, 0.0), (across, 0.0), (math.sin(a) * down, math.cos(a) * down))


@pytest.mark.parametrize(
    ("what", "fit"),
    [
        # the paper's right edge taken for the top-right L's upright: 3.5 mm out on the 3x3 and 5 on the
        # deck box, 2.5 and 4 with the print a millimetre nearer the edge
        ("3x3, upright on the edge", sheared(across=(203 + 3.5) / 203)),
        ("3x3, the print 1 mm nearer", sheared(across=(203 + 2.5) / 203)),
        ("deck box, the print 1 mm nearer", sheared(across=(287 + 4.0) / 287)),
        # the bottom edge for the bottom-left L's level leg: 9 mm on the 3x3, 4 on the deck box 1 mm nearer
        ("3x3, level leg on the bottom edge", sheared(down=(279 + 9) / 279)),
        ("deck box, level leg on the bottom edge", sheared(down=(200 + 4.0) / 200)),
        # the top edge for the top-right L's level leg (Kelsien 14:42: 0.80°), and the left edge for the
        # bottom-left L's upright, 2.5 mm out on the 3x3 with the print 1 mm nearer: 0.51°
        ("deck box, level leg on the top edge", sheared(degrees=0.21 + math.degrees(4.0 / 287))),
        ("3x3, upright on the left edge", sheared(degrees=0.21 - math.degrees(2.5 / 279))),
        ("3x3, upright on the left edge, the other way", sheared(degrees=0.21 + math.degrees(2.5 / 279))),
    ],
)
def test_the_debug_sensors_limits_refuse_a_leg_on_the_papers_edge(what, fit):
    # survey.TB63_LIMITS (0.4° either way, 1.5 %), which a2 used until 2026-12-14, passed three of these
    assert survey.judge(fit, limits=survey.A2_LIMITS) is not None, what


def test_an_edge_is_pinned_between_two_readings_by_their_levels():
    ramp = lambda t: round(PAPER + (INK - PAPER) * min(1, max(0, (t - 1.7) / 0.6)))  # noqa: E731
    got = survey.edge(ramp, 3.0, INK, 1.25, PAPER, (INK + PAPER) / 2, 2)  # a leg's reach, 1.75 mm
    assert got == pytest.approx(2.0, abs=0.08)


def profile(ink_spans, blur=0.3):
    """Levels along one axis: ink over ``ink_spans`` (from, to) mm, ramping over ``blur`` either side."""

    def cover(t):
        return max(
            min(1.0, max(0.0, (min(b, t + blur) - max(a, t - blur)) / (2 * blur))) for a, b in ink_spans
        )

    return lambda t: round(PAPER + (INK - PAPER) * cover(t))


def test_the_squares_middle_comes_from_both_edges_where_the_paper_beside_it_reads_clean():
    # the first 3x3 layout: the paper's edge 3.5 mm left of the square, a pouch's band past it
    read = profile([(-20, 0.0), (3.5, 8.5)])
    assert survey.square_side(read, 6.0, INK, PAPER) == pytest.approx(6.0, abs=0.1)


def test_a_band_against_the_square_leaves_its_near_edge_to_its_size():
    read = profile([(-20, 3.0), (3.5, 8.5)])  # the band reaches to half a mm from the square
    assert survey.square_side(read, 6.0, INK, PAPER) == pytest.approx(6.0, abs=0.15)


def test_ink_that_runs_on_past_the_far_edge_is_no_square():
    read = profile([(-20, 20)])  # a pouch's band, or a card
    assert survey.square_side(read, 6.0, INK, PAPER) is None


def test_a_search_with_no_paper_round_it_gives_up_after_a_few_readings():
    # 2026-11-01: a corner that didn't lie flat read 221-255 all round its L for 4.5 minutes.
    reads = []

    def read(t):
        reads.append(t)
        return 240

    assert survey.search(read, 0.0, survey.LOST_REACH, 150, survey.LEG_WIDTH, survey.LEG_EDGE, 2) is None
    assert len(reads) <= survey.BLIND + 2 * survey.LEG_HALVINGS


def test_a_square_whose_paper_no_longer_reads_as_paper_stops_in_a_few_readings():
    # 2026-11-01, Gisa in a 125 µm pouch: paper beside the square read 135-141 before the scan and
    # 197-224 after it, the sheet lifted; the survey spent 90 s on the square before giving up.
    n = []

    def read(y, x):
        n.append((y, x))
        return 255 if abs(x - 6) < 2.5 and abs(y - 11.5) < 2.5 else 210

    with pytest.raises(session.CutError, match=r"lifts off the mat at its top-left corner") as e:
        survey.survey(FRAME, read, lambda x, y: (y, x), session.SessionLog(None), lambda mark: 135)
    assert "where it read 135" in e.value.detail
    assert len(n) <= survey.BLIND + 2 * survey.SQUARE_HALVINGS + 2


# --- registering with the debug sensor (a2) instead of the scan: ``cut --register sensor`` ----------


class A2Mat(Mat):
    """``Mat`` whose pre-scan readings are a2 (paper 580, ink 100, from ``level``'s 150-255): the head's
    place (``g9``, short by the firmware's calibration) plus the sensor's 19.2 mm. Moves, draws and the
    TB63 after a scan are Mat's. Nothing here installs a frame: a cut in sensor mode is in the mat's own."""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.g9 = (0.0, 0.0)
        self.unlocked = self.light = False

    def write(self, data: bytes) -> None:
        super().write(data)
        for cmd in data.split(b"\x03"):
            text = cmd.decode("latin1")
            if text == protocol.UNLOCK:
                self.unlocked = True
            elif text in ("a0", "a4"):
                self.light = text == "a0"
            elif text.startswith("g9,"):
                y, x = (int(v) / 20 for v in text[3:].split(","))
                self.g9 = (y / reading.G9_ALONG, x / reading.G9_ACROSS)
            elif text == "a2" and self.unlocked:
                y, x = self.g9
                a2 = self.a2(x + reading.SENSOR_RIGHT, y)
                self.pending.append(f"{a2 if self.light else 2:5d}\x03".encode())

    def a2(self, mx: float, my: float) -> int:
        """What a2 reads at mat (x, y): paper 580, full ink 100."""
        return round(580 - (self.level(mx, my) - PAPER) / (INK - PAPER) * 480)


class FaintA2Mat(A2Mat):
    """The top-right corner of 2026-12-13's laminated sheets: paper there read 316-450 and the L's legs
    193-316 at their darkest (0.55-0.7 of the paper), the rest of the sheet as usual. Here: paper 430,
    each leg 280 at its middle."""

    def a2(self, mx: float, my: float) -> int:
        px, py = self.page(mx, my)
        if px > 180 and py < 40:
            return round(430 - (self.level(mx, my) - PAPER) / (INK - PAPER) * 150)
        return super().a2(mx, my)


LAID = (3.6, 0.0)  # where the test sheet lies on the mat, about: the sensor can't reach left of 1.7 mm


def cut_by_sensor(mat: A2Mat, at=LAID):
    events, log = record()
    j = card_job(at)
    driver.cut(j, mat, log, [driver.default_start(j.frame)], check=True, register="sensor")
    return events


def test_the_sensor_registers_a_straight_sheet_without_a_scan_and_cuts_on_the_line():
    mat = A2Mat(at=LAID)
    events = cut_by_sensor(mat)
    assert b"TB123" not in mat.sent and b"TB122" not in mat.sent
    (fit,) = [f for e, f in events if e == "sensor_fit"]
    assert (fit["width"], fit["height"]) == (pytest.approx(203, abs=0.1), pytest.approx(279, abs=0.1))
    assert fit["turn"] == pytest.approx(0.0, abs=0.03) and fit["readings"] < 100
    (checked,) = [f for e, f in events if e == "sensor_check"]
    # each mark at two places along it, away from the survey's, and past each leg's end at two
    assert checked["failed"] == [] and 100 <= checked["checked"] <= 150
    assert any(
        m.startswith("Marks found and checked; the sheet lies square")
        and f"every mark measures again where the fit puts it, at two more places along it ({checked['checked']} "
        "readings), and the fit goes through the middle of each mark's three measures"
        in m
        for m in said(events)
    )
    landed(mat, 0.15)
    out = bytes(mat.sent)
    assert out.rindex(b"a4") < out.index(b"D")  # the light off and the scan's level back before the cut


@pytest.mark.parametrize("kw", [{"turn": 0.5}, {"turn": -0.5, "stretch": (1.002, 0.998)}, {"at": (6.6, 3.0)}])
def test_the_sensor_registers_a_sheet_turned_or_lying_off_and_cuts_on_the_line(kw):
    mat = A2Mat(**{"at": LAID, **kw})
    events = cut_by_sensor(mat)  # told the paper is at LAID, as every cut is
    (fit,) = [f for e, f in events if e == "sensor_fit"]
    assert fit["turn"] == pytest.approx(kw.get("turn", 0.0), abs=0.05)
    assert b"TB123" not in mat.sent
    landed(mat, 0.15)


def test_a_leg_read_off_where_the_others_put_it_is_refused_with_nothing_cut():
    mat = A2Mat(at=LAID)
    # the bottom-left L's two legs printed 2.2 mm left of the square's column: the fit comes out 0.45°
    # off square, which the scan's frame would have taken as it came
    mat.boxes = [
        (x0 - 2.2, y0, x1 - 2.2, y1) if (x0 < 10 and y0 > 270) else (x0, y0, x1, y1)
        for x0, y0, x1, y1 in mat.boxes
    ]
    with pytest.raises(
        session.CutError, match=r"(?s)don't line up, so it misread one\. Nothing was cut"
    ) as e:
        cut_by_sensor(mat)
    assert re.search(r"don't fit together: its left edge comes out .*° off square", e.value.detail)
    assert not mat.drawn and mat.light is False


def test_a_sheet_with_a_leg_missing_stops_in_plain_words():
    mat = A2Mat()
    mat.boxes = [
        b for b in mat.boxes if not (b[0] > 200 and b[1] < 20 and b[3] - b[1] > 3)
    ]  # top-right upright leg
    with pytest.raises(session.CutError, match=r"Couldn't find the top-right mark") as e:
        cut_by_sensor(mat)
    # the level leg found, and no upright leg beside it; nor, looked for first, an upright leg anywhere
    assert "with no upright leg within 2 mm of where it puts one" in e.value.detail
    assert "the sensor found no level leg within 2.5 mm of" in e.value.detail
    assert not mat.drawn


def test_a_faint_top_right_l_is_found_checked_and_cut_on_the_line():
    mat = FaintA2Mat(at=LAID)
    events = cut_by_sensor(mat)
    (fit,) = [f for e, f in events if e == "sensor_fit"]
    assert (fit["width"], fit["height"]) == (pytest.approx(203, abs=0.1), pytest.approx(279, abs=0.1))
    landed(mat, 0.15)


# --- the debug sensor's measures, one row at a time ------------------------------------------------


def row(marks, paper, slope=0.0, band=None, sigma=0.45, ink=0.17, glare=0.0, reach=None):
    """a2 readings along a row through ``marks`` ((from, to) mm, printed 0.075 mm wider each side) seen
    through a Gaussian spot: ``paper`` at 0 rising ``slope`` (a share) per mm, ink ``ink`` of it, the
    pouch's band (0.24 of it) from ``band`` mm leftwards, ``glare`` added to ink and paper alike (a
    number, or a function of the place), clipped at the ADC's top (616); no reading left of ``reach``."""

    def phi(v):
        return 0.5 * (1 + math.erf(v / math.sqrt(2)))

    def read(t: float) -> int | None:
        if reach is not None and t < reach:
            return None
        light = 1 - (1 - ink) * sum(
            phi((b + 0.075 - t) / sigma) - phi((a - 0.075 - t) / sigma) for a, b in marks
        )
        if band is not None:
            light -= 0.76 * phi((band - t) / sigma)
        add = glare(t) if callable(glare) else glare
        return min(616, round(paper * (1 + slope * t) * light + add))

    return read


def test_a_faint_line_is_measured_from_its_own_darkest_reading():
    # a 1 mm leg reading 280 at its middle beside paper at 430: never halfway to full ink (265)
    def read(t):
        cover = max(0.0, min(1.0, (0.8 - abs(t)) / 0.6))
        return round(430 - cover * 150)

    got = survey.own_line(read, 0.1)
    assert got is not None and got.centre == pytest.approx(0.0, abs=0.02)
    assert survey.LEG_WIDTH[0] <= got.width <= survey.LEG_WIDTH[1]


def leg(paper: int, darkest: int):
    """Readings across a 1 mm leg (centre 0) through a spot like a2's: ``darkest`` within 0.1 mm of
    its centre line, halfway to ``paper`` 0.55 mm off it (1.1 mm wide at half level), ``paper`` from
    1 mm out."""

    def read(t: float) -> int:
        return round(darkest + (paper - darkest) * max(0.0, min(1.0, (abs(t) - 0.1) / 0.9)))

    return read


def own_search(read, guess: float, reach: float = 5.2):
    return survey.own_search(read, guess, reach, survey.LEG_WIDTH, survey.LEG_EDGE, survey.A2_MODE)


@pytest.mark.parametrize(("paper", "darkest"), [(560, 307), (567, 318), (590, 346), (240, 40), (232, 162)])
def test_a_leg_is_found_against_the_paper_beside_it_however_bright_the_sheet_reads(paper, darkest):
    # Kelsien's faint top-right legs on 2026-12-14 (darkest 307-346 beside paper at 530-616), its
    # bottom-left at 14:10 (paper 217-259, legs 28-52), and a faint leg on a patch at x0.4 (0.7 of 232)
    got = own_search(leg(paper, darkest), 0.47)
    assert got is not None and got.centre == pytest.approx(0.0, abs=0.05)
    assert 1.0 <= got.width <= 1.6


def test_a_dark_band_wider_than_a_leg_is_still_passed_over():
    # the pouch's band past the paper's edge: dark from 0 on, paper before it
    def read(t: float) -> int:
        return 140 if t >= 0 else 580 if t < -1.0 else round(580 - (t + 1.0) * 440)

    assert own_search(read, 0.3) is None


def test_a_search_that_starts_on_a_legs_flank_measures_it_from_its_darkest():
    # kotis-rest 10:54 on 2026-11-15, replayed: the search's first reading to stand out lay 0.75 mm
    # from the leg's centre, its paper either side read 1.25 mm out landed on the leg itself, and the
    # leg measured infinitely wide and was passed over. It is measured from the darkest reading round it.
    got = own_search(row([(6.0, 7.1)], 580), 4.807)
    assert got is not None and got.centre == pytest.approx(6.55, abs=0.03)


def test_a_leg_on_a_dim_patch_is_found():
    # Until 2026-12-14 the search gave up after eight readings with none above halfway from 100 to the
    # quiet point (358 for a quiet point at 616): blank paper at 232 beside a leg on a patch at x0.4 read
    # like ink there, and the leg was given up on.
    got = own_search(row([(1.4, 2.4)], 232), 0.0)
    assert got is not None and got.centre == pytest.approx(1.9, abs=0.03)


@pytest.mark.parametrize("glare", [0, 200, 275])
def test_glare_added_to_ink_and_paper_moves_neither_a_leg_nor_the_square(glare):
    # Kelsien 14:27: paper clipped at 614-616, the square at 335. A rule that took ink as a share of its
    # paper (under half of it) read that square as paper; halfway between the two read on the same load
    # is where its edges lie, whatever is added to both.
    line = survey.own_line(row([(0.0, 1.0)], 350, glare=glare), 0.2)
    assert line is not None and line.centre == pytest.approx(0.5, abs=0.02)
    square = row([(0.0, 5.0)], 350, glare=glare)
    assert survey.own_square_side(square, 2.3, square(2.3)) == pytest.approx(2.5, abs=0.02)


@pytest.mark.parametrize("rise", [40, 60])
def test_glare_rising_across_a_leg_hardly_moves_it(rise):
    # each edge halfway between the leg's middle and the paper on its own side: glare rising 60 levels a
    # millimetre moves a leg 0.007 mm, where one paper line from side to side moved it 0.08 mm
    got = survey.own_line(row([(0.0, 1.0)], 400, glare=lambda t: rise * t), 0.5)
    assert got is not None and got.centre == pytest.approx(0.5, abs=0.015)


@pytest.mark.parametrize(("depth", "found"), [(45, True), (35, False)])
def test_a_line_stands_out_by_a2_contrast_levels_however_bright_the_paper(depth, found):
    # sensing.A2_CONTRAST (40): a line whose darkest reading stands that far under the paper beside it is
    # measured, on any paper level, and nothing shallower: the noise of one reading is a few levels
    for paper in (240, 600):

        def read(t: float, paper=paper) -> int:
            return round(paper - depth * max(0.0, min(1.0, (0.7 - abs(t)) / 0.5)))

        got = survey.own_line(read, 0.0)
        assert (got is not None) is found, paper
        if found:
            assert got.centre == pytest.approx(0.0, abs=0.02)


def test_a_line_whose_paper_rises_across_it_by_its_depth_is_not_measured():
    # survey.BALANCE: a faint leg (0.7 of its paper at its darkest, 144 levels deep) under glare rising
    # 250 levels across it within two millimetres stands twice as deep on one side as on the other, and
    # isn't measured. Glare rising 30 levels there moves it 0.04 mm, and 75 levels 0.13 mm: a limit.
    def ramp(rise: float, at: float = 0.3):
        return lambda t: rise * 0.5 * (1 + math.erf((t - at) / 0.5))

    assert survey.own_line(row([(0.0, 1.0)], 400, ink=0.55, glare=ramp(250)), 0.5) is None
    got = survey.own_line(row([(0.0, 1.0)], 400, ink=0.55, glare=ramp(30)), 0.5)
    assert got is not None and got.centre == pytest.approx(0.5, abs=0.08)
    # A leg at 0.4 of its paper under glare rising 350 levels across its middle stands 2.3 times as deep
    # on the bright side: measured, it would come out 0.32 mm off. BALANCE alone refuses it.
    assert survey.own_line(row([(0.0, 1.0)], 400, ink=0.4, glare=ramp(350, 0.6)), 0.5) is None


def test_a_square_with_the_pouchs_band_past_one_edge_isnt_measured_from_that_side():
    # The band half a millimetre from the square stands only a little over its ink: that side's paper
    # is no paper, and the square isn't measured from it (it put the square 0.24 mm off)
    read = row([(0.0, 5.0)], 560, band=-0.6)
    assert survey.own_square(read, 2.5) is None
    assert survey.own_square(row([(0.0, 5.0)], 560, band=-2.0), 2.5) == pytest.approx(2.5, abs=0.02)


def test_a_leg_measured_from_a_reading_off_its_middle_is_measured_again_about_its_middle():
    # survey.RECENTRE: the paper read 1.25 mm either side of a reading 0.25 mm off the leg's middle lies
    # in its blur on one side (0.045 mm off, measured once); measured again about the middle that
    # gives, the leg comes out where it is
    for start in (0.25, 0.75):
        got = survey.own_line(row([(0.0, 1.0)], 580, sigma=0.6), start)
        assert got is not None and got.centre == pytest.approx(0.5, abs=0.012)


def test_a_place_that_gave_no_reading_on_the_way_to_an_edge_leaves_it_unknown():
    r = survey.Row(lambda t: None if t == -0.3 else (100 if t > 0 else 500))
    r(-0.3)  # read before, by a search, and gave nothing
    assert survey.crossing(r, 0.5, -0.75, lambda _u: 300, survey.GAP) is None


def test_a_first_look_on_blank_paper_gives_up_after_four_readings():
    # the paper 6 mm on stands under A2_CONTRAST over the first look (a few levels, a slope of the film),
    # and so does the paper 1.25 and 0.75 mm past the far edge of a square whose middle it would be
    n = []
    read = row([], 560, slope=0.002)
    assert survey.own_square_side(lambda t: n.append(t) or read(t), 0.0, read(0.0)) is None
    assert n == [6.0, 3.75, 3.25]


@pytest.mark.parametrize("start", [0.5, 4.5])
def test_the_square_measured_two_millimetres_off_its_middle_moves_to_it_from_its_one_edge(start):
    # Two millimetres off, one side's two readings both lie on the square, and that side has no edge:
    # the middle moves to where the other side's edge and the square's size put it, and the square is
    # measured again there
    read = row([(0.0, 5.0)], 560, sigma=0.6)
    assert survey.own_square(read, start) == pytest.approx(2.5, abs=0.02)


def test_an_edge_at_zero_is_an_edge():
    # until 2026-12-14 a crossing at 0.0 mm counted as none (``crossing(...) or e_lo``)
    r = survey.Row(lambda t: {0.25: 100, 0.0: 300, -0.25: 500}[t])
    assert survey.crossing(r, 0.25, -0.25, lambda _u: 300, survey.GAP) == 0.0


@pytest.mark.parametrize(("paper", "slope"), [(410, 0.0), (232, 0.0), (870, 0.0), (420, 0.05), (420, -0.05)])
def test_the_square_is_measured_against_the_paper_round_it(paper, slope):
    # bun-ball 13:23 on 2026-11-29: paper round the square 404-433, the quiet point above it 578.
    # Halfway from 100 to that point (339) lay at 0.8 of the square's own contrast: the far edge went
    # 0.4 mm out, no reading past the near edge came out paper, and the size placed it, 0.4 mm off.
    read = row([(0.0, 5.0)], paper, slope)
    assert survey.own_square_side(read, 2.3, read(2.3)) == pytest.approx(2.5, abs=0.03)


@pytest.mark.parametrize("start", [3.0, 3.1, 3.2, 3.25, -0.6, 4.4])
@pytest.mark.parametrize("sigma", [0.45, 0.56, 0.68])
def test_a_first_look_in_the_squares_blur_still_finds_its_middle(start, sigma):
    # Reviewer A's wrong cut on 2026-12-14: the first reading 0.45-0.75 mm past the square's right edge,
    # in its blur, the paper rising 40 % over 10 mm that way and the spot up to x1.5: the first edge
    # came out 1-2 mm out, the paper read past the other edge lay on the square, and the size placed that
    # edge: the fit 0.95 mm off, passed. Measured again about each middle it gives, it is where it is.
    read = row([(0.0, 5.0)], 406, 0.04, sigma=sigma)
    assert survey.own_square_side(read, start, read(start)) == pytest.approx(2.5, abs=0.06)


def test_a_band_against_the_squares_near_edge_is_no_square():
    # The pouch's band half a millimetre from the square: no paper past that edge to measure it by, and
    # the square isn't placed from its size, which put a fit 0.95 mm off. Every sheet now has 3.5 mm or
    # more of paper beside its square.
    read = row([(0.0, 5.0)], 560, band=-0.6)
    assert survey.own_square_side(read, 2.5, read(2.5)) is None


@pytest.mark.parametrize(
    "marks", [[(-20.0, 20.0)], [(0.0, 4.0)], [(0.0, 6.0)]], ids=["runs on", "4 mm", "6 mm"]
)
def test_ink_that_isnt_the_squares_width_is_no_square(marks):
    # a pouch's band or a card runs on; survey.SQUARE_WIDTH: 4.4-5.9 mm at halfway, 5.15 printed
    read = row(marks, 560)
    assert survey.own_square_side(read, 1.5, read(1.5)) is None


def test_the_square_is_found_from_a_first_look_off_it_and_measured_through_its_middle_row():
    # The placement puts the survey's first look; three millimetres off, it lands on paper, and the
    # survey looks round it (survey.SQUARE_HUNT). A look on the square's top or bottom edge row measures
    # its width where it reads paler, so the width is measured again through the middle row it finds.
    from a2_sheet import BOX, Laminate

    sheet = Laminate(BOX)
    ax, ay = sheet.at
    for off in ((3.1, 0.0), (0.0, 3.2), (-2.9, 1.5), (0.0, 2.2)):
        events, log = record()

        def where(px: float, py: float, off=off) -> tuple[float, float]:
            return py + ay + off[1], px + ax + off[0]

        fit = survey.survey(BOX, lambda y, x: sheet.level(x, y), where, log, mode=survey.A2_MODE)
        assert math.dist(fit.at(BOX.inset, BOX.top), (BOX.inset + ax, BOX.top + ay)) < 0.05, off
        rows = {f["y"] for e, f in events if e == "survey" and f["what"] == "the square across"}
        assert any(abs(y - (BOX.top + 2.5 + ay)) <= survey.SQUARE_ROW for y in rows), off
        if off == (0.0, 2.2):  # a first look 2.2 mm down measures the width again through the middle
            assert len({round(y, 1) for y in rows}) >= 2


def test_a_missing_l_stops_in_a_few_seconds_naming_it():
    # Until 2026-12-14 a missing L cost about 100 readings (19 s) on a2: its other leg was looked for 7
    # mm either side, which reached the paper's edge. Now 2 mm, where the stretch the fit takes allows.
    # The bottom-left's upright is looked for 6 mm either side, which on a sealed pouch reaches the dark
    # line at the paper's edge: it is tried as the leg, and its level leg looked for, about 18 readings.
    from a2_sheet import BOX, SHEET_3X3, Laminate

    for f in (BOX, SHEET_3X3):
        for gone, most in (("top-right", 25), ("bottom-left", 60)):
            sheet = Laminate(f, faint={gone: 1.0}, border=True)
            ax, ay = sheet.at
            events, log = record()
            with pytest.raises(session.CutError, match=f"Couldn't find the {gone} mark"):
                survey.survey(
                    f,
                    sheet.at_mat(),
                    lambda px, py, a=(ax, ay): (py + a[1], px + a[0]),
                    log,
                    mode=survey.A2_MODE,
                )
            assert sum(e == "survey" and fl["mark"] == gone for e, fl in events) <= most


def test_a_mark_that_takes_more_than_its_budget_stops_naming_it(monkeypatch):
    from a2_sheet import BOX, Laminate

    monkeypatch.setitem(survey.A2_BUDGET, "bottom-left", 12)
    sheet = Laminate(BOX)
    ax, ay = sheet.at
    _, log = record()
    with pytest.raises(session.CutError, match="Couldn't find the bottom-left mark") as e:
        survey.survey(
            BOX, lambda y, x: sheet.level(x, y), lambda px, py: (py + ay, px + ax), log, mode=survey.A2_MODE
        )
    assert "read 12 times near" in e.value.detail and "budget" in e.value.detail


def test_the_debug_sensors_survey_takes_no_paper_read_before_it():
    with pytest.raises(ValueError, match="no paper"):
        survey.survey(
            FRAME,
            lambda y, x: 500,
            lambda x, y: (y, x),
            session.SessionLog(None),
            lambda m: 500,
            mode=survey.A2_MODE,
        )


def test_the_sensor_mode_without_the_debug_sensor_says_so_before_reading_anything():
    mat = Mat()  # answers no a2
    _, log = record()
    j = card_job()
    with pytest.raises(
        session.CutError, match=r"fast sensor reading isn't available, and finding the marks with the sensor"
    ) as e:
        driver.cut(j, mat, log, [driver.default_start(j.frame)], check=True, register="sensor")
    assert b"TB63" not in mat.sent and not mat.drawn
    assert e.value.sensor_missing and "The Cameo's own scan can find them instead" in str(e.value)
