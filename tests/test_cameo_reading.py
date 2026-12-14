"""The debug sensor (a2) before the scan, and the rule that keeps the debug set safe: nothing else
this driver sends may hold a lowercase letter (protocol.UNLOCK opens a set where `q` and `m` never
return)."""

from dataclasses import replace

import pytest

from mtgproxy.cameo import driver, proof, protocol, reading, sensing, session
from test_cameo_placement import FRAME, Sheet, inked, job, said

PAPER, INK = 580, 100  # a2 on laminated glossy paper: 545-615, and 65-160 on the square and legs


class A2Sheet(Sheet):
    """``Sheet`` whose pre-scan readings are a2: the head's position (``g9``, short by the firmware's
    calibration) plus the sensor's 19.2 mm. TB63 after the scan is Sheet's own. ``dark`` page points
    read like ink on blank paper: a sheet lifting there."""

    def __init__(self, *a, dark=lambda x, y: False, **kw):
        super().__init__(*a, **kw)
        self.dark, self.light, self.unlocked = dark, False, False
        self.g9 = (0.0, 0.0)

    def write(self, data: bytes) -> None:
        super().write(data)
        for cmd in data.split(b"\x03"):
            text = cmd.decode("latin1")
            if text == protocol.UNLOCK:
                self.unlocked = True
            elif text == "a0":
                self.light = True
            elif text == "a4":
                self.light = False
            elif text.startswith("g9,"):
                y, x = (int(v) / 20 for v in text[3:].split(","))
                self.g9 = (y / reading.G9_ALONG, x / reading.G9_ACROSS)
            elif text == "a2" and self.unlocked:
                y, x = self.g9
                px, py = x + reading.SENSOR_RIGHT - self.at[0], y - self.at[1]
                self.pending.append(f"{self.a2_level(px, py) if self.light else 2:5d}\x03".encode())

    def a2_level(self, px: float, py: float) -> int:
        """What a2 reads at page (px, py)."""
        return INK if inked(px, py) else self.ink_level(px, py)

    def ink_level(self, px, py) -> int:
        return 140 if self.dark(px, py) else PAPER


def run(sheet, at=(3.0, 3.0), firmware=None):
    record = []

    class Log(session.SessionLog):
        def __call__(self, event, **fields):
            record.append((event, fields))

        def say(self, message, detail=None, warn=False):
            record.append(("say", {"message": message if not detail else f"{message} | {detail}"}))

    j = job(at)
    driver.cut(j, sheet, Log(None), [driver.default_start(j.frame)], check=True)
    return record


def cut_once(sheet):
    return sheet.sent.count(b"TB123") == 1 and b"D" in sheet.sent.replace(b"TB", b"")


# --- the invariant ---------------------------------------------------------------------------


def test_the_driver_sends_no_lowercase_but_debug_commands():
    for bad in ("a2", "q", "m0,0", "TB63,4x"):
        with pytest.raises(ValueError, match="lowercase"):
            protocol.cmd("M0,0", bad)
    for bad in ("q", "m1,1", "a3", "M0,0", "a1,1000", "f1", "t3,0", "FG"):
        with pytest.raises(ValueError, match="debug commands"):
            protocol.debug(bad)
    assert protocol.debug("a0", protocol.sensor_level(120), "a2", "a4", protocol.head_to(-5.25, 3)) == (
        b"a0\x03a1,120\x03a2\x03a4\x03g9,-105,60\x03"
    )
    with pytest.raises(ValueError):
        protocol.sensor_level(256)


def test_every_command_the_protocol_builds_is_uppercase():
    frame = FRAME
    built: list[str] = [
        protocol.VERSION,
        protocol.UNLOCK,
        protocol.LIGHT_SLOT,
        *protocol.PREPARE,
        *protocol.RETURN_TO_ORIGIN,
        *protocol.mark_setup(frame.length, frame.thickness),
        *protocol.scan(*frame.scan_size, 8.5, 1.0),
        *protocol.scan(*frame.scan_size, 8.5, 1.0, marks=2),
        *protocol.blade_setup(protocol.Blade(), 200.0, 290.0, -1.0, -2.0),
        *protocol.cutting_area(200.0, 290.0, -1.0, -2.0),
        protocol.move(10, 20),
        protocol.draw(10, 20),
        protocol.draw_path([(1, 2), (3, 4)]),
        protocol.select_light(0),
        protocol.light_level(1),
        protocol.sense(4),
    ]
    for c in built:
        assert not protocol.LOWERCASE.search(c), c
    for c in (protocol.INIT, protocol.STATUS):  # bare escape pairs
        assert not protocol.LOWERCASE.search(c)
    assert protocol.cmd(*built)  # and cmd takes them all


def lower(sent: bytes) -> list[str]:
    text = sent.decode("latin1").replace(protocol.STATUS, "")  # the bare status query has no ETX
    return [c for c in text.split("\x03") if protocol.LOWERCASE.search(c)]


def test_a_whole_a2_cut_sends_only_debug_commands_in_lowercase():
    sheet = A2Sheet()
    run(sheet)
    assert sheet.unlocked and cut_once(sheet)
    sent = lower(bytes(sheet.sent))
    assert sent and all(protocol.DEBUG_COMMAND.match(c) for c in sent)
    assert not [c for c in sent if c.startswith(("q", "m"))]
    after = bytes(sheet.sent)[bytes(sheet.sent).index(b"FPGRFCC1") :]
    assert protocol.UNLOCK.encode() not in after[1:]  # opened once for the connection


# --- the readings ----------------------------------------------------------------------------


def test_the_placement_reads_a2_with_the_light_on_and_never_asks_tb63_before_the_scan():
    sheet = A2Sheet()
    record = run(sheet)
    assert cut_once(sheet)
    out = bytes(sheet.sent)
    before = out[: out.index(b"TB123")]
    assert b"TB63" not in before and b"FPGRFCC1" in before and b"a1,120" in before
    assert (
        out.index(b"a0") < out.index(b"a2") < out.rindex(b"a4") < out.index(b"TB61,0\x03", out.rindex(b"a4"))
    )
    assert out.rindex(b"a4") < out.index(b"TB123")  # the light off and the scan's level back before the scan
    levels = [f["level"] for e, f in record if e in ("placement", "placement paper", "quiet")]
    assert levels and set(levels) <= {PAPER, INK}
    assert next(f for e, f in record if e == "prescan")["sensor"] is True


def test_a_reading_sends_the_head_left_of_the_point_by_the_sensors_offset_and_g9s_shortfall():
    sheet = A2Sheet()
    s = session.Session(sheet, session.SessionLog(None))
    sensor = reading.DebugSensor(s)
    sensor.sense(10.0, 8.0)
    y, x = 10.0 * reading.G9_ALONG, (8.0 - reading.SENSOR_RIGHT) * reading.G9_ACROSS
    assert bytes(sheet.sent).startswith(f"g9,{protocol.su(y)},{protocol.su(x)}\x03".encode())
    with pytest.raises(session.CutError, match=r"too far left for the sensor") as e:
        sensor.sense(10.0, 1.0)  # the head would go 18.2 mm left of the mat's zero
    assert "past the 17.5 mm it may" in e.value.detail


@pytest.mark.parametrize("off", [(0.0, 0.0), (2.0, 1.5), (-1.5, 0.0), (0.5, -2.0)])
def test_a_sheet_near_where_it_should_be_is_read_where_it_lies_without_a_search(off):
    at = (3.0 + off[0], 3.0 + off[1])
    sheet = A2Sheet(at=at)
    record = run(sheet)
    (located,) = [f for e, f in record if e == "located"]
    assert located["paper_at"] == pytest.approx(at, abs=0.45)
    assert not any(e == "hunt" for e, _ in record)
    assert all(f["level"] == PAPER for e, f in record if e == "quiet") and cut_once(sheet)


@pytest.mark.parametrize("off", [(3.0, 3.0), (-2.0, 4.0), (4.0, -1.0), (6.0, 2.0), (2.0, 5.0)])
def test_a_sheet_lying_further_off_is_hunted_and_measured(off):
    at = (3.0 + off[0], 3.0 + off[1])
    sheet = A2Sheet(at=at)
    record = run(sheet, at=(3.0, 3.0))
    (located,) = [f for e, f in record if e == "located"]
    assert any(e == "hunt" for e, _ in record)
    assert located["paper_at"] == pytest.approx(at, abs=0.2)
    assert all(f["level"] == PAPER for e, f in record if e == "quiet") and cut_once(sheet)


def test_no_square_anywhere_near_stops_before_the_scan():
    sheet = A2Sheet(at=(15.0, 15.0))
    with pytest.raises(session.CutError, match=r"Couldn't find the sheet's top-left square") as e:
        run(sheet)
    assert "no square at 10.5 mm down" in e.value.detail
    assert b"TB123" not in sheet.sent and sheet.light is False


def test_blank_paper_that_reads_dark_beside_a_mark_doesnt_stop_the_run():
    # One a2 reading beside a mark can't tell a sheet lifting off the mat from a dim patch of film:
    # until 2026-12-14 a quiet point under half the top margin's paper stopped the run, and it stopped
    # sheets that cut on the next load. The marks themselves are judged after it, against paper read
    # round each on the same load.
    f = FRAME
    sheet = A2Sheet(dark=lambda x, y: abs(x - (f.inset + f.width - 3)) < 1.5 and abs(y - (f.top + 3)) < 1.5)
    record = run(sheet)
    assert [f["level"] for e, f in record if e == "quiet" and f["mark"] == "top-right"] == [140]
    assert cut_once(sheet)


@pytest.mark.parametrize(
    ("quiet", "top"),
    [
        ((482, 428, 426), 279),  # laminate-3x3 21:30 on 2026-12-13: "too dark to tell from ink"
        ((537, 416, 358), 287),  # 21:31, the same sheet; it cut on the next load, the top margin at 337
        ((563, 258, 559), 540),  # raggadragga-mana-hog-side 14:51: "lifts off the mat at its top-right"
    ],
)
def test_the_flatness_readings_that_stopped_fine_sheets_dont_stop_a2(quiet, top):
    from mtgproxy.cameo import sensing

    marks = sensing.quiet(FRAME)
    flat = sensing.Flatness(tuple(zip(marks, quiet, strict=True)), top, sensing.A2_SCALE)
    assert flat.stop() is None and flat.warnings() == []


def test_an_a2_reading_that_gives_no_number_stops_as_the_link_not_as_a_lifting_sheet():
    # On a2 a quiet point with no reading is a reply that wasn't a number: until 2026-12-14 the run
    # stopped saying the sheet lifted off the mat and to press it down
    from mtgproxy.cameo import sensing

    marks = sensing.quiet(FRAME)
    flat = sensing.Flatness(((marks[0], 500), (marks[1], None), (marks[2], 480)), 520, sensing.A2_SCALE)
    stop = flat.stop()
    assert stop is not None and "lifts" not in str(stop) and "Press" not in str(stop)
    assert str(stop) == (
        "The Cameo's sensor gave no reading by the top-right corner. Nothing was cut.\n"
        "Switch the Cameo off and on, reload the mat and try again."
    )
    assert (
        stop.detail
        == "the debug sensor's reading (a2) of blank paper inside the top-right L came back as no number"
    )


class GlareA2Sheet(A2Sheet):
    """``A2Sheet`` read through glare: every a2 level times ``gain`` plus ``offset``, clipped at 616."""

    def __init__(self, *a, gain=1.0, offset=0.0, **kw):
        super().__init__(*a, **kw)
        self.gain, self.offset = gain, offset

    def a2_level(self, px: float, py: float) -> int:
        return min(616, round(super().a2_level(px, py) * self.gain + self.offset))


@pytest.mark.parametrize(
    ("gain", "offset"),
    [
        (0.6, 275),  # Kelsien 14:27 on 2026-12-14: the square 335, its paper clipped at 616
        (0.485, 241),  # laminate-3x3 21:12 on 2026-12-13: the square's middle 284-302, its paper 523
        (0.4, 360),  # glare stronger still: the square at 400 beside paper at 592, past halfway from 100
    ],
)
def test_a_square_under_glare_is_found_where_it_lies(gain, offset):
    # Until 2026-12-14 the square's middle was ink under half the paper beside it: these two read 0.54
    # and 0.55 of it, and the run hunted, or stopped "Couldn't find the sheet's top-left square".
    sheet = GlareA2Sheet(gain=gain, offset=offset)
    record = run(sheet)
    (located,) = [f for e, f in record if e == "located"]
    assert located["paper_at"] == pytest.approx((3.0, 3.0), abs=0.45)
    assert not any(e == "hunt" for e, _ in record) and cut_once(sheet)


def test_a_square_under_glare_lying_off_is_hunted_against_the_paper_past_each_reading():
    # Where the square should be, and 6 mm right of it, lie on a dim strip of film (232); the square,
    # 6 mm lower, on a glare patch (335, its paper 616). Each reading of the hunt is judged against
    # paper read past it on the same patch, not against the paper read where the square should be.
    class Patchy(GlareA2Sheet):
        def a2_level(self, px: float, py: float) -> int:
            if py < 3.0:  # page mm: the strip above the square
                return round(A2Sheet.a2_level(self, px, py) * 0.4)
            return super().a2_level(px, py)

    sheet = Patchy(at=(3.0, 9.0), gain=0.6, offset=275)
    record = run(sheet)
    # the middle, the paper 6 mm right of it, and (that standing no higher) the paper just past the edge
    # of a square whose middle it would be (sensing.BESIDE_NEAR)
    assert [f["level"] for e, f in record if e in ("placement", "placement paper")] == [232, 232, 232]
    (located,) = [f for e, f in record if e == "located"]
    assert any(e == "hunt" for e, _ in record)
    assert located["paper_at"] == pytest.approx((3.0, 9.0), abs=0.2) and cut_once(sheet)


class PortraitA2Sheet(A2Sheet):
    """A landscape sheet on the mat as it leaves the printer, portrait, its square top-right where
    ``sensing.turned`` puts it, reading ``square`` on a patch reading ``near``; ``paper`` elsewhere."""

    def __init__(self, *a, square=300, near=616, paper=232, **kw):
        super().__init__(*a, **kw)
        self.square, self.near, self.paper_ = square, near, paper

    def a2_level(self, px: float, py: float) -> int:
        tx, ty = FRAME.page_h - 7.5, 7.5  # the square's middle, as loaded
        if abs(px - tx) <= 2.5 and abs(py - ty) <= 2.5:
            return self.square
        return self.near if abs(px - tx) <= 8 and abs(py - ty) <= 8 else self.paper_


def test_a_portrait_sheet_on_a_patchy_film_is_told_to_turn_a_quarter():
    # The square read where a portrait sheet has it is judged against paper read beside it there. Until
    # 2026-12-14 it was judged against the paler of the two readings by the missing square, on another
    # patch: the square at 300 under glare beside paper at 616, the paper there at 232, was no ink, and
    # the stop said it couldn't find the square instead.
    sheet = PortraitA2Sheet()
    with pytest.raises(session.CutError, match=r"The sheet lies portrait, as it comes out of the printer"):
        run(sheet)
    assert b"TB123" not in sheet.sent


def test_the_scan_path_judges_its_tb63_ink_by_the_tb63_paper_round_each_mark():
    # With the debug sensor open on --register scan, the readings before the scan are a2 and say nothing
    # on TB63's scale: an ink reading at a mark counts only where that mark's own paper points read as
    # paper on TB63 after the scan. Until 2026-12-14 any a2 reply before the scan counted.
    class Sheet247(A2Sheet):
        def write(self, data: bytes) -> None:
            n = len(self.pending)
            super().write(data)
            if self.scanned and b"TB63" in data:
                y, x = self.head
                px, py = x + FRAME.inset, y + FRAME.top
                tr = abs(px - (FRAME.inset + FRAME.width)) < 12 and abs(py - FRAME.top) < 12
                if tr and not inked(px, py):
                    self.pending[n:] = [b"  247\x03"]

    sheet = Sheet247(ink=255, paper=130)
    record = []

    class Log(session.SessionLog):
        def __call__(self, event, **fields):
            record.append((event, fields))

    j = job((3.0, 3.0))
    with pytest.raises(session.CutError):
        driver.cut(j, sheet, Log(None), [driver.default_start(j.frame)], check=True)
    checks = [f for e, f in record if e == "check" and f["mark"] == "top-right"]
    assert checks and all(f["unproven"] for f in checks if f["ink"])


def test_a_dim_square_is_ink_against_the_paper_beside_it_and_the_checks_after_the_scan_still_pass():
    sheet = A2Sheet(ink=238)  # TB63's dim ink (deck box): the scan's checks take the paper they read first
    record = run(sheet)
    checks = [f for e, f in record if e == "check"]
    assert checks and all(f["ok"] for f in checks) and cut_once(sheet)


# --- the guard -------------------------------------------------------------------------------


def test_another_firmware_keeps_tb63_and_says_so_without_opening_the_debug_set():
    sheet = Sheet()
    sheet.answers[b"FG"] = [b"CAMEO 5 ALPHA V1.05    \x03"]
    record = run(sheet)
    assert b"FPGRFCC1" not in sheet.sent and b"a2" not in sheet.sent and cut_once(sheet)
    assert any(
        m.startswith(
            "The Cameo's fast sensor reading isn't available: the marks are checked with the slow one"
        )
        and "the fast reading is only verified on firmware V1.04" in m
        for m in said(record)
    )
    assert not lower(bytes(sheet.sent))


def test_no_number_from_a2_keeps_tb63_and_says_so():
    sheet = Sheet()  # answers the unlock and a2 with nothing
    record = run(sheet)
    out = bytes(sheet.sent)
    assert b"FPGRFCC1" in out and b"TB63" in out[: out.index(b"TB123")] and cut_once(sheet)
    assert any("didn't answer with a number" in m for m in said(record))
    assert out.index(b"a4") < out.index(b"TB63")  # the light off again, and the readings go on in TB63
    assert next(f for e, f in record if e == "prescan")["sensor"] is False


def test_the_dry_run_answers_a2():
    from mtgproxy.cameo.transport import RecordingTransport

    t = RecordingTransport(lambda *a, **k: None, driver.DRY_ANSWERS)
    s = session.Session(t, session.SessionLog(None))
    assert reading.DebugSensor.open(s, "CAMEO 5 ALPHA V1.04") is not None


def test_the_legs_read_after_a_cut_on_the_scan_path_need_no_paper_point():
    # driver.held reads only the legs' ink after a proof cut (a cut groove beside a mark reads dark):
    # with the debug sensor open on --register scan, nothing on TB63's scale says the paper beside them
    # is paper, and the check before the cut already read it
    from mtgproxy.cameo import sensing

    class Tb63:
        def sense(self, y: float, x: float, slot: int) -> tuple[int, str]:
            level = 255 if inked(x + FRAME.inset, y + FRAME.top) else 130
            return level, f"{level:5d}"

    flat = sensing.Flatness((), None, sensing.A2_SCALE)
    legs = sensing.legs(FRAME)
    assert driver.check_marks(Tb63(), FRAME, session.SessionLog(None), flat, checks=legs) == []


def test_a_reading_with_no_number_on_the_squares_edge_is_unknown_not_paper():
    # The placement pins the square's right edge by halving from its middle; a reading there that came
    # back as no number counted as paper until 2026-12-14, and the square was placed 2-3 mm off. It is
    # unknown now: the head looks round the square instead, and finds it where it lies.
    class Gap(A2Sheet):
        def write(self, data: bytes) -> None:
            n = len(self.pending)
            super().write(data)
            if len(self.pending) > n and self.light and self.unlocked:
                y, x = self.g9
                px, py = x + reading.SENSOR_RIGHT - self.at[0], y - self.at[1]
                if abs(px - 10.5) < 0.1 and abs(py - 7.5) < 0.1:  # page mm: 3 mm right of the middle
                    self.pending[-1] = b"  ERR\x03"

    sheet = Gap()
    record = run(sheet)
    (located,) = [f for e, f in record if e == "located"]
    assert any(e == "hunt" for e, _ in record)
    assert located["paper_at"] == pytest.approx((3.0, 3.0), abs=0.2) and cut_once(sheet)


def test_a_reading_with_no_number_on_the_way_to_the_squares_top_or_left_edge_is_unknown():
    # ``measure`` halves its way from a hunt's hit to the square's top and left edges: a reading there that
    # gave no number is no edge, where counted as paper it put the edge there
    class Gap(A2Sheet):
        def write(self, data: bytes) -> None:
            n = len(self.pending)
            super().write(data)
            if len(self.pending) > n and self.light and self.unlocked:
                y, x = self.g9
                px, py = x + reading.SENSOR_RIGHT - self.at[0], y - self.at[1]
                if abs(px - (7.5 - proof.SQUARE / 2)) < 0.1 and abs(py - 7.5) < 0.1:  # its first halving
                    self.pending[-1] = b"  ERR\x03"

    sheet = Gap()
    sheet.light = sheet.unlocked = True
    s = session.Session(sheet, session.SessionLog(None))
    s.sensor = reading.DebugSensor(s)
    assert driver.measure(s, replace(FRAME, paper_at=(3.0, 3.0)), session.SessionLog(None), PAPER) is None


def test_ink_before_the_survey_stands_a2_contrast_levels_under_the_paper_beside_it():
    # sensing.A2_CONTRAST (40): repeat readings of one point differ by 2-7 levels, the faintest logged
    # mark stood 74 under its paper. Nothing shallower is ink, on any paper level.
    for paper in (232, 580, 616):
        assert sensing.A2_SCALE.reads(paper - 40, paper) is True
        assert sensing.A2_SCALE.reads(paper - 39, paper) is False
    assert sensing.A2_SCALE.reads(None, 580) is None and sensing.A2_SCALE.reads(300, None) is None


class BandAboveA2Sheet(A2Sheet):
    """A landscape sheet loaded portrait whose square, as loaded, lies 7.5 mm below the paper's top edge
    with the pouch's dark band (120) from 3 mm above it: the paper beside it is the paper below it."""

    def a2_level(self, px: float, py: float) -> int:
        tx, ty = FRAME.page_h - 7.5, 7.5
        if abs(px - tx) <= 2.5 and abs(py - ty) <= 2.5:
            return INK
        return 120 if py < ty - 3.0 else PAPER


def test_the_portrait_square_is_judged_against_the_paper_below_it_as_loaded():
    # sensing.turned_beside: BESIDE right of the square on the page, which lies BESIDE below it as the
    # sheet is loaded. Above it lies the paper's edge, which no square stands out against.
    sheet = BandAboveA2Sheet()
    with pytest.raises(session.CutError, match=r"The sheet lies portrait"):
        run(sheet)
    t = sensing.turned(FRAME)
    beside = sensing.turned_beside(t)
    assert (beside.x, beside.y) == (t.x, t.y + sensing.BESIDE)


def test_diagnose_reads_the_marks_with_a2_where_the_cut_does():
    # Until 2026-12-14 diagnose read TB63 only and judged by TB63's levels, while every cut registered on
    # a2 and its stops sent operators to it. It reads a2 where the Cameo has it, as the cut does.
    sheet = A2Sheet()
    seen, flat = driver.diagnose(replace(FRAME, paper_at=(3.0, 3.0)), sheet, session.SessionLog(None))
    assert sheet.unlocked and b"TB63" not in bytes(sheet.sent)
    assert all(s.scale is sensing.A2_SCALE for s in seen) and flat.scale is sensing.A2_SCALE
    sx, sy = (s.shift for s in seen[:2])
    assert sx == pytest.approx(0.0, abs=0.5) and sy == pytest.approx(0.0, abs=0.5)
    assert seen[0].peak == INK and seen[0].paper == PAPER
