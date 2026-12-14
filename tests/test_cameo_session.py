"""Our driver's session against a scripted machine: registration retries, the guaranteed return to
the origin, preflight refusals, bounds and cut pacing."""

import json
import re
from dataclasses import replace

import pytest

from mtgproxy.cameo import driver, geometry, proof, protocol, sensing, session
from mtgproxy.cameo.transport import RecordingTransport

FRAME = session.Frame(page_w=297, page_h=210, inset=5, width=287, height=200)
FOUND, NOT_FOUND = b"    0\x03", b"    1\x03"


def heard(into: list[str]):
    """An echo for SessionLog that keeps what the operator is told, with its detail after " | "."""
    return lambda msg, warn=False, detail=None: into.append(msg if not detail else f"{msg} | {detail}")


def machine(overrides=None):
    answers = {
        b"\x1b\x05": b"0\x03",
        b"FG": driver.FIRMWARE,
        b"TB123": FOUND,
        b"TB122": FOUND,
        **(overrides or {}),
    }
    return RecordingTransport(lambda *a, **k: None, answers)


def job(lines=None, bias=(0.0, 1.0)):
    lines = lines or [geometry.Polyline(((20, 20), (60, 20), (60, 60), (20, 60), (20, 20)))]
    return session.Job(lines, FRAME, protocol.Blade(), bias)


def sent(t):
    return t.sent.decode("latin1")


def log():
    return session.SessionLog(None)


def test_a_good_job_scans_cuts_and_returns_to_the_origin_without_moving_it():
    t = machine()
    result = driver.cut(job(), t, log(), [driver.default_start(FRAME)])
    out = sent(t)
    ending = "TB0\x03L0\x03\\0,0\x03M0,0\x03TR0,0\x03J0\x03FN0\x03TB50,0\x03"
    # Studio's order: prepare, describe + scan, then the blade inside the frame, cut, go home.
    assert out.index("TR0,1") < out.index("TB123,4000,5740,170,20\x03TB99") < out.index("FX20,1")
    assert out.index("FX20,1") < out.index("D") < out.rindex(ending)
    assert "Z4140,5880\x03" in out  # the cutting area reaches the paper's far edges (+2 mm)
    assert "SO0" not in out
    assert result.start == (8.5, 1)  # 3.5 mm into the 5 mm deck box's square, 1 mm from the edge


def test_a_status_reply_during_the_scan_is_not_mistaken_for_its_result():
    t = machine({b"TB123": b"1\x03"})  # "moving" arrives first ...
    write = t.write

    def then_found(data):
        write(data)
        if b"TB123" in data:
            t.pending.append(FOUND)  # ... then the padded result

    t.write = then_found
    assert driver.cut(job(), t, log(), [(2.5, 6.5)]).start == (2.5, 6.5)


def test_a_missed_scan_is_retried_from_the_next_start():
    t = machine({b"TB123": [NOT_FOUND, FOUND]})
    result = driver.cut(job(), t, log(), [(2.5, 2.5), (0.0, 0.0)])
    out = sent(t)
    assert out.count("TB123,") == 2 and "TB123,4000,5740,0,0\x03" in out
    assert out.count("TB52,2\x03") == 2  # the mark description is re-sent before each scan
    assert result.start == (0.0, 0.0)


def test_when_no_start_finds_the_marks_nothing_is_cut_but_the_head_still_goes_home():
    t = machine({b"TB123": NOT_FOUND})
    with pytest.raises(session.CutError, match="couldn't find the marks"):
        driver.cut(job(), t, log(), [(2.5, 2.5), (0.0, 0.0)])
    out = sent(t)
    assert "D" not in out.split("TB123")[-1].split("L0")[0]  # no draw after the last scan
    assert out.endswith("TB0\x03L0\x03\\0,0\x03M0,0\x03TR0,0\x03J0\x03FN0\x03TB50,0\x03\x1b\x05")


def test_no_mat_means_nothing_is_sent_beyond_the_queries():
    t = machine({b"\x1b\x05": b"2\x03"})
    with pytest.raises(session.CutError, match="No mat loaded"):
        driver.cut(job(), t, log(), [(2.5, 2.5)])
    assert sent(t) == "\x1b\x04FG\x03\x1b\x05"


def test_bounds_hold_the_design_to_the_paper_and_measure_commands_from_the_top_left_mark():
    assert session.check_bounds(job()) == (15.0, 16.0, 55.0, 56.0)  # 1 mm y bias applied
    # Right at the paper's bottom edge is fine even though the bias pushes the command past it.
    edge = [geometry.Polyline(((10, 209.5), (20, 209.5)))]
    assert session.check_bounds(job(edge))[3] == pytest.approx(205.5)
    # Above/left of the top-left mark is fine as long as it stays on the paper.
    assert session.check_bounds(job([geometry.Polyline(((2, 1), (20, 1)))]))[:2] == (-3.0, -3.0)
    with pytest.raises(session.CutError, match="off the 297 x 210 mm page"):
        session.check_bounds(job([geometry.Polyline(((10, 20), (300, 20)))]))
    with pytest.raises(session.CutError, match="off the 297 x 210 mm page"):
        session.check_bounds(job([geometry.Polyline(((10, -0.5), (20, 3)))]))


def test_the_cutting_area_widens_past_the_top_left_mark_only_when_a_cut_goes_there():
    assert session.low_corner((15.0, 16.0, 55.0, 56.0)) == (0.0, 0.0)  # Studio's \\0,0
    assert session.low_corner((-3.0, -2.0, 55.0, 56.0)) == (-2.5, -3.5)  # y, x: 0.5 mm past
    t = machine()
    driver.cut(job([geometry.Polyline(((10, 2.5), (40, 2.5)))]), t, log(), [driver.default_start(FRAME)])
    assert "\\-40,0\x03Z4140,5880\x03" in sent(t)  # page y 2.5 → -1.5 commanded (inset 5, +1 bias), 0.5 past
    t = machine()
    driver.cut(job(), t, log(), [driver.default_start(FRAME)])
    assert "\\0,0\x03Z4140,5880\x03" in sent(t)


def test_the_cut_goes_out_in_whole_commands_of_at_most_1_kb_with_a_status_check_between():
    many = [geometry.Polyline(((10 + i, 20), (10 + i, 30))) for i in range(200)]
    t = machine()
    s = session.Session(t, log())
    s.cut(job(many))
    chunks = [c for c in t.sent.split(b"\x1b\x05") if c]
    assert len(chunks) > 1
    assert all(len(c) <= session.CHUNK_BYTES and c.endswith(b"\x03") for c in chunks)


def test_the_probe_asks_every_query_before_and_after_the_scan_and_cuts_nothing():
    t = machine({b"FQ5": [b"    0\x03", b"  -64\x03"]})  # the first real probe's values
    report = driver.probe(FRAME, t, log(), [(2.5, 2.5)])
    assert set(report["replies"]) == set(driver.PROBE_QUERIES)
    assert report["replies"]["FQ5"] == ["    0", "  -64"]
    assert "D" not in sent(t).replace("FQ", "")  # no draw commands at all


def test_each_path_is_one_move_then_multi_point_draws_without_repeated_points():
    square = geometry.Polyline(((20, 20), (60, 20), (60, 20.01), (60, 60), (20, 60), (20, 20)))
    cmds = session.cut_commands(job([square]))
    # (60, 20.01) rounds onto (60, 20) at the machine's 0.05 mm step and is dropped.
    assert cmds == ["M320,300", "D320,1100,1120,1100,1120,300,320,300"]
    long = geometry.Polyline(tuple((10 + i * 0.5, 20) for i in range(100)))
    draws = session.cut_commands(job([long]))[1:]
    assert len(draws) == 4 and all(d.count(",") + 1 <= 2 * session.POINTS_PER_DRAW for d in draws)


def test_an_oversized_command_still_goes_out_whole():
    t = machine()
    s = session.Session(t, log())
    session.CHUNK_BYTES, old = 16, session.CHUNK_BYTES
    try:
        s.cut(job([geometry.Polyline(((20, 20), (60, 20), (60, 60)))]))
    finally:
        session.CHUNK_BYTES = old
    assert b"D320,1100,1120,1100\x03" in t.sent  # longer than a chunk, sent intact


# --- watching the mat between sheets ------------------------------------------------
def test_a_reload_is_the_mat_going_out_then_coming_back_ready():
    statuses = [b"0\x03", b"0\x03", b"2\x03", b"2\x03", b"0\x03"]  # in, out, back in
    t = machine({b"\x1b\x05": statuses})
    waits = []
    assert driver.wait_for_reload(t, log(), lambda s: waits.append(s) or False)
    assert len(waits) == 4 and sent(t) == "\x1b\x05" * 5  # only the status query, nothing moves


def test_a_mat_that_never_leaves_is_no_reload():
    t = machine()  # "ready" throughout: the sheet just cut is still in
    polls = iter([False, False, True])  # the operator gives up on the third wait
    assert not driver.wait_for_reload(t, log(), lambda s: next(polls))


def test_sensing_moves_through_the_registered_frame_and_reads_each_point_without_cutting():
    points = [
        sensing.Point("square", FRAME.inset + 2.5, FRAME.top + 2.5, 0.0),
        sensing.Point("paper", 1.0, 2.0, 0.0),
    ]
    t = machine({b"TB60": b"    0\x03", b"TB62": b"  120\x03", b"TB63": [b"  180\x03", b"   35\x03"]})
    report = driver.sense(FRAME, t, log(), [(7, 1)], points)
    out = sent(t)
    assert [level for _, level in report["readings"]] == [180, 35]
    readings = out.replace("\x1b\x05", "")  # without the status polls between a move and its reading
    assert readings.index("TB123") < readings.index("M50,50\x03TB63,4\x03")
    assert readings.index("M50,50\x03TB63,4\x03") < readings.index("M-60,-80\x03TB63,4\x03")
    assert "\\-70,-90\x03" in out  # the area reaches the paper point left of and above the square
    assert "D" not in out.replace("TB", "")  # no draw commands at all
    assert readings.endswith("TB0\x03L0\x03\\0,0\x03M0,0\x03TR0,0\x03J0\x03FN0\x03TB50,0\x03")


def test_sensing_refuses_when_the_scan_restores_its_light_from_the_slot_it_would_overwrite():
    t = machine({b"TB60": b"    4\x03", b"TB62": b"  120\x03"})
    with pytest.raises(session.CutError, match="scan light is set up wrong") as e:
        driver.sense(FRAME, t, log(), [(7, 1)], sensing.profiles(FRAME))
    assert "light slot reads 4" in e.value.detail
    assert "TB63" not in sent(t) and "TB123" not in sent(t)


INK, PAPER = b"  255\x03", b"  180\x03"
SQUARE_OK = [INK, PAPER, PAPER, PAPER, PAPER]  # its middle, then left, right, above, below it
LEG_PAPER = [PAPER] * 8  # then blank paper either side of each L's two legs, 2.0 mm out
MARKS_OK = (
    SQUARE_OK + [INK] * 4 + LEG_PAPER
)  # then the top-right L's two legs' centre lines, then the bottom-left's
# Before the scan: the square's middle, blank paper 6 mm right of it, then its right edge halved three
# times and its bottom edge four down to where the frame puts them (driver.locate: 3 mm out paper,
# 1.5 ink, 2.25 ink, then 2.625 paper).
ACROSS, DOWN = [PAPER, INK, INK], [PAPER, INK, INK, PAPER]
LOCATED = [*ACROSS, *DOWN]
PLACED = [INK, PAPER, *LOCATED]
FLAT = [PAPER] * 4  # then blank paper above the square, mid-top and inside each L, where the square lies
# After a scan that found nothing: the square's middle and the paper right of it, then its right and
# bottom edges halved five times down to where the frame puts them.
REMEASURED_AS_FRAMED = [INK, PAPER, *([PAPER, INK, INK, PAPER, INK] * 2)]


def checked(readings):
    return machine({b"TB60": b"    0\x03", b"TB63": readings})


def test_a_frame_the_print_agrees_with_is_cut_after_nine_readings_and_nothing_is_read_once_it_is_cut():
    t = checked([*PLACED, *FLAT, *MARKS_OK])  # the placement first, then the blank paper
    driver.cut(job(), t, log(), [driver.default_start(FRAME)], check=True)
    out = sent(t)
    assert out.count("TB63,4") == len(PLACED) + 4 + 17 and out.count("TB123") == 1
    assert out.index("TB60") < out.index("TB63,4") < out.index("TB123")  # slot, placement, scan
    assert "\\-60,-60\x03" in out  # the area reaches the paper points 2.5 mm left of and above the legs
    first_cut = out.index("D")
    assert out[:first_cut].count("TB63,4") == len(PLACED) + 4 + 17  # every reading before the first cut
    assert "TB63,4" not in out[first_cut:]  # the cut done, nothing is left to guard


def test_a_misread_the_sensor_cant_find_the_marks_for_either_stops_before_anything_is_cut():
    t = checked([INK, PAPER])  # every reading after the placement is paper
    with pytest.raises(session.CutError, match="Couldn't find the top-left square") as e:
        driver.cut(job(), t, log(), [driver.default_start(FRAME)], check=True)
    assert "the sensor found no square within" in e.value.detail
    out = sent(t)
    assert out.count("TB123") == 1 and "TB122" not in out  # one scan, then the sensor
    assert "D" not in out.replace("TB", "")
    assert out.endswith("TB0\x03L0\x03\\0,0\x03M0,0\x03TR0,0\x03J0\x03FN0\x03TB50,0\x03\x1b\x05")


def test_a_sheet_without_ink_under_the_square_is_never_scanned():
    t = checked([PAPER])
    with pytest.raises(session.CutError, match="Couldn't find the sheet's top-left square") as e:
        driver.cut(job(), t, log(), [driver.default_start(FRAME)], check=True)
    assert "no square at " in e.value.detail
    assert "TB123" not in sent(t)


def test_a_leg_centre_that_misses_by_a_hair_is_read_a_quarter_mm_either_side():
    nudged = [b"  240\x03", INK]  # the centre in between, the first nudge on ink
    t = checked([*PLACED, *FLAT, *SQUARE_OK, *nudged, INK, INK, INK, *LEG_PAPER])
    driver.cut(job(), t, log(), [driver.default_start(FRAME)], check=True)
    out = sent(t).replace("\x1b\x05", "")
    assert "M94,5735\x03TB63,4" in out  # the top-right vertical leg, 0.25 mm left of its centre line
    assert "D" in out.replace("TB", "")


def test_the_light_slot_the_scan_uses_is_never_overwritten():
    t = machine({b"TB60": b"    4\x03"})
    with pytest.raises(session.CutError, match="scan light is set up wrong") as e:
        driver.cut(job(), t, log(), [driver.default_start(FRAME)], check=True)
    assert "light slot reads 4" in e.value.detail
    assert "TB63" not in sent(t) and "TB123" not in sent(t)


def test_the_scan_and_the_next_sheet_get_the_scans_own_light_back_after_every_reading():
    t = checked([*PLACED, *FLAT, *MARKS_OK])
    driver.cut(job(), t, log(), [driver.default_start(FRAME)], check=True)
    out = sent(t).replace("\x1b\x05", "")
    before = out.rindex("TB63,4", 0, out.index("TB123"))  # the last reading before the scan
    assert before < out.index("TB61,0", before) < out.index("TB123")  # TB63 leaves its light on
    last = out.rindex("TB63,4", 0, out.index("D"))  # the check's last reading
    assert last < out.index("TB61,0", last) < out.index("D")
    assert out.rindex("TB63,4") < out.rindex("TB61,0")  # and for the next sheet's scan


def test_without_the_check_a_missed_scan_never_falls_back_to_two_marks():
    t = machine({b"TB123": NOT_FOUND, b"TB122": FOUND})
    with pytest.raises(session.CutError, match="couldn't find the marks"):
        driver.cut(job(), t, log(), [driver.default_start(FRAME)])
    assert "TB122" not in sent(t)


FAINT = [b"  189\x03", b"  177\x03", b"  168\x03", b"  130\x03", b"  125\x03"]  # centre, nudges, sides


def test_a_faint_leg_passes_when_it_is_darker_than_the_paper_on_both_sides():
    t = checked(
        [*PLACED, *FLAT, *SQUARE_OK, INK, INK, *FAINT, INK, *LEG_PAPER]
    )  # the bottom-left vertical leg on 2026-10-26
    driver.cut(job(), t, log(), [driver.default_start(FRAME)], check=True)
    assert "D" in sent(t).replace("TB", "")


def test_a_shadow_edge_dark_on_one_side_only_is_no_leg():
    said = []
    edge = [b"  215\x03", b"  220\x03", b"  205\x03", b"  230\x03", b"  180\x03"]
    t = checked([*PLACED, *FLAT, *SQUARE_OK, *edge, INK, INK, INK, PAPER])  # then paper everywhere
    with pytest.raises(session.CutError, match="Couldn't find the top-left square") as e:
        driver.cut(
            job(), t, session.SessionLog(None, echo=heard(said)), [driver.default_start(FRAME)], check=True
        )
    assert "the sensor found no square" in e.value.detail
    assert any("top-right, the vertical leg: read 215 (paper) where ink should be" in m for m in said)
    assert "D" not in sent(t).replace("TB", "")


def one_mm_right():
    """What a sheet lying 1 mm right of where its marks should be reads across each diagnose row:
    sharp ink on paper at 170, then the blank paper (170 too, the last reading repeating)."""
    sq = sensing.square_rows(FRAME)

    def mark(row, shift, width):
        return [
            b"  255\x03" if abs(p.offset - row.middle - shift) <= width else b"  170\x03" for p in row.points
        ]

    legs = sensing.leg_rows(FRAME, dx=1.0, dy=0.0)
    return (
        mark(sq[0], 1.0, 2.75)
        + mark(sq[1], 0.0, 2.75)
        + [r for row in legs for r in mark(row, 1.0 if row.axis == "x" else 0.0, 0.3)]
    )


def test_diagnose_reads_the_square_then_legs_where_the_square_says_and_never_scans():
    t = machine({b"TB60": b"    0\x03", b"TB63": one_mm_right()})
    seen, flat = driver.diagnose(FRAME, t, log())
    out = sent(t).replace("\x1b\x05", "")
    assert [s.shift for s in seen] == [1.0, 0.0, 1.0, 0.0, 1.0, 0.0]
    legs = sensing.leg_rows(FRAME, dx=1.0, dy=0.0)
    first = legs[0].points[0]  # the top-right vertical leg's row starts 2 mm left of where the square says
    assert (
        f"M{protocol.su(first.y)},{protocol.su(first.x)}\x03TB63,4" in out
        and first.x == FRAME.inset + FRAME.width - 1.0
    )
    assert out.count("TB63,4") == 2 * 21 + 4 * 9 + 4 and "TB123" not in out and "TB122" not in out
    assert flat.stop() is None and flat.reference == 170  # the blank paper a cut reads, last
    assert out.rindex("TB63,4") < out.rindex("TB61,0")  # the scan's own light back for whatever comes next


def test_a_sheet_that_doesnt_lie_flat_by_a_mark_is_never_scanned():
    # 2026-10-26: blank paper inside the top-right L read 255, like ink; mid-top read 171.
    t = checked([*PLACED, PAPER, b"  171\x03", INK, PAPER])  # the placement, above, mid-top, the L's
    with pytest.raises(session.CutError) as e:
        driver.cut(job(), t, log(), [driver.default_start(FRAME)], check=True)
    assert str(e.value) == (
        "The sheet lifts off the mat at its top-right corner. Nothing was cut.\n"
        "Press it down onto the mat, with the mat on a table; if it won't stay down, re-tack the mat or "
        "use its other side. Reload and try again."
    )
    assert e.value.detail == "blank paper inside the top-right L reads 255, like ink; mid-top: 171"
    out = sent(t).replace("\x1b\x05", "")
    assert "TB123" not in out and "TB122" not in out and out.count("TB63,4") == len(PLACED) + 4
    assert out.rindex("TB63,4") < out.rindex("TB61,0")  # the light back for the next job, checked or not
    assert out.endswith("TB0\x03L0\x03\\0,0\x03M0,0\x03TR0,0\x03J0\x03FN0\x03TB50,0\x03")


def test_blank_paper_where_the_scan_moves_matches_the_page():
    t = checked([*PLACED, *FLAT, *MARKS_OK])
    driver.cut(job(), t, log(), [driver.default_start(FRAME)], check=True)
    out = sent(t).replace("\x1b\x05", "")
    pre = out[: out.index("TB123")]  # before the scan the head moves in page mm (inset 5, top 5)
    for c in [*sensing.quiet(FRAME), sensing.reference(FRAME)]:
        assert f"M{protocol.su(c.y)},{protocol.su(c.x)}\x03TB63,4" in pre


def test_paper_that_barely_stands_out_warns_and_still_cuts():
    said = []
    t = checked([*PLACED, PAPER, PAPER, PAPER, b"  232\x03", *MARKS_OK])  # the bottom-left L's paper at 232
    driver.cut(
        job(), t, session.SessionLog(None, echo=heard(said)), [driver.default_start(FRAME)], check=True
    )
    assert any(
        line.startswith("The paper by the bottom-left mark reads dark")
        and "low contrast inside the bottom-left L (blank paper: 232" in line
        for line in said
    )
    assert "D" in sent(t).replace("TB", "")


def test_ink_on_a_mark_whose_paper_read_like_ink_proves_nothing():
    flat = sensing.Flatness(tuple(zip(sensing.quiet(FRAME), (180, 255, 180), strict=True)), 171)
    t = checked(MARKS_OK)
    failed = driver.check_marks(session.Session(t, log()), FRAME, log(), flat)
    assert failed == [
        "top-right, the vertical leg: reads ink, but the paper beside it didn't read as paper",
        "top-right, the horizontal leg: reads ink, but the paper beside it didn't read as paper",
    ]


# --- the paper laid off the grid's corner (--paper-at) -------------------------------------------
# The paper deck box lays its whole pouch on the tack, the pouch's corner on the grid's, so the paper
# sits about 3 mm right and 3 mm down: unmoved, the placement reading landed at page (4.5, 4.5), 0.5 mm
# outside its square, and every box stopped. 3 mm right and 2 mm down here, so a swap shows.
SHIFTED = replace(FRAME, paper_at=(3.0, 2.0))


def moves(out):
    """Each reading's move, (y, x) SU, in order."""
    return [(int(y), int(x)) for y, x in re.findall(r"M(-?\d+),(-?\d+)\x03TB63,4", out)]


def test_a_page_point_moves_onto_the_mat_by_where_the_paper_lies():
    assert FRAME.on_mat(7.5, 7.5) == (7.5, 7.5) and FRAME.placed() == "on the mat grid's"
    assert SHIFTED.on_mat(7.5, 7.5) == (9.5, 10.5)  # (y, x): 2 mm down, 3 mm right
    assert SHIFTED.placed() == "3 mm right and 2 mm down of the mat grid's"


def test_the_default_start_moves_with_the_paper():
    assert driver.default_start(FRAME) == (8.5, 1)
    assert driver.default_start(SHIFTED) == (10.5, 4)
    assert driver.default_start(replace(FRAME, paper_at=(3.0, 3.0))) == (11.5, 4)  # the deck box on the tack


def test_every_reading_before_the_scan_moves_with_the_paper_and_none_after_it():
    def run(frame):
        t = checked([*PLACED, *FLAT, *MARKS_OK])
        driver.cut(replace(job(), frame=frame), t, log(), [driver.default_start(frame)], check=True)
        out = sent(t).replace("\x1b\x05", "")
        scanned = out.index("TB99", out.index("TB123"))  # past the scan command, which holds the start
        return out[:scanned], out[scanned:]

    before, after = run(FRAME)
    moved_before, moved_after = run(SHIFTED)
    assert len(moves(before)) == len(PLACED) + 4  # the square, its edges, then the blank paper
    assert moves(moved_before) == [(y + 40, x + 60) for y, x in moves(before)]  # 2 mm down, 3 mm right
    assert moves(moved_before)[0] == (190, 210)  # the square's middle, page (7.5, 7.5)
    assert "TB123,4000,5740,210,80\x03" in moved_before  # from (10.5, 4)
    assert moved_after == after  # the check after the scan, the cutting area and the cut: from the mark


def test_diagnose_reads_every_row_where_the_paper_lies():
    def run(frame):
        t = machine({b"TB60": b"    0\x03", b"TB63": one_mm_right()})
        seen, flat = driver.diagnose(frame, t, log())
        return seen, flat, moves(sent(t).replace("\x1b\x05", ""))

    seen, flat, at = run(FRAME)
    moved_seen, moved_flat, moved_at = run(SHIFTED)
    assert len(at) == 2 * 21 + 4 * 9 + 4
    assert moved_at == [(y + 40, x + 60) for y, x in at]  # the square's rows, the legs', the blank paper
    assert (moved_seen, moved_flat) == (seen, flat)  # 1 mm right of where its marks should be, either way


@pytest.mark.parametrize(
    "frame, corner",
    [(FRAME, "on the mat grid's"), (SHIFTED, "3 mm right and 2 mm down of the mat grid's")],
)
def test_a_sheet_without_ink_under_the_square_is_told_where_its_corner_goes(frame, corner):
    t = checked([PAPER])  # the square and, on this landscape sheet, where it lies on a portrait one
    with pytest.raises(session.CutError) as e:
        driver.cut(replace(job(), frame=frame), t, log(), [driver.default_start(frame)], check=True)
    my, mx = frame.on_mat(7.5, 7.5)
    assert str(e.value) == (
        "Couldn't find the sheet's top-left square on the mat. Nothing was cut.\n"
        f"Put the paper's top-left corner {corner} corner, reload and try again."
    )
    assert e.value.detail == (
        f"no square at {my:g} mm down, {mx:g} mm in on the mat, where it should be, nor within 4.5 mm of it "
        "any way"
    )


def test_the_stops_after_a_scan_say_where_the_papers_corner_goes():
    corner = "corner lies 3 mm right and 2 mm down of the mat grid's corner"
    with pytest.raises(session.CutError, match=f"its top-left {corner}, and nothing is printed"):
        driver.cut(replace(job(), frame=SHIFTED), machine({b"TB123": NOT_FOUND}), log(), [(9, 4)])


# --- a landscape sheet loaded as it leaves the printer ---------------------------------------------
# print-sheet turns a landscape page a quarter clockwise for the PC's driver, so the sheet comes out
# portrait with its square top-right. On 2026-10-26 a laminated deck box went on the mat that way and
# the placement reading read 246 at page (7.5, 7.5), mat (10.5, 10.5).
DECK_BOX = replace(FRAME, paper_at=(3.0, 3.0))  # A4 landscape, marks 5 mm in, the pouch on the tack
TURNED = (
    "The sheet lies portrait, as it comes out of the printer. Nothing was cut.\n"
    "Turn it a quarter turn anticlockwise so the square is top-left, reload and try again."
)


def placement_readings(frame, readings, tmp_path):
    """Cut with the check on a sheet whose readings before the scan are ``readings``: the error, the
    readings' moves (y, x SU) and the logged placement events."""
    path = tmp_path / "session.jsonl"
    t, s_log = checked(readings), session.SessionLog(path)
    with pytest.raises(session.CutError) as e:
        driver.cut(replace(job(), frame=frame), t, s_log, [driver.default_start(frame)], check=True)
    s_log.close()
    events = [json.loads(line) for line in path.read_text().splitlines()]
    placed = [(r["event"], r["x"], r["y"], r["level"]) for r in events if r["event"].startswith("placement")]
    assert "TB123" not in sent(t) and "TB122" not in sent(t)  # nothing scanned, nothing cut
    return e.value, moves(sent(t).replace("\x1b\x05", "")), placed


def test_a_landscape_sheet_loaded_as_printed_is_told_to_turn_a_quarter(tmp_path):
    # The square's middle read 246; then ink everywhere: no paper to judge it by, no square anywhere.
    error, at, placed = placement_readings(DECK_BOX, [b"  246\x03", INK], tmp_path)
    assert str(error) == TURNED
    assert at[0] == (210, 210) and at[-1] == (210, 4110)  # mat (10.5, 205.5): page (202.5, 7.5) + 3 mm
    assert placed[0] == ("placement", 7.5, 7.5, 246) and placed[-1] == ("placement_turned", 202.5, 7.5, 255)


def test_a_landscape_sheet_with_paper_where_a_turned_square_lies_gets_the_placement_stop(tmp_path):
    error, at, placed = placement_readings(DECK_BOX, [PAPER], tmp_path)
    assert str(error) == (
        "Couldn't find the sheet's top-left square on the mat. Nothing was cut.\n"
        "Put the paper's top-left corner 3 mm right and 3 mm down of the mat grid's corner, reload and try again."
    )
    assert error.detail == (
        "no square at 10.5 mm down, 10.5 mm in on the mat, where it should be, nor within 4.5 mm of it any way"
    )
    assert at[-1] == (210, 4110) and placed[-1][0] == "placement_turned"


def test_a_portrait_sheet_without_ink_under_the_square_is_never_read_turned(tmp_path):
    portrait = session.Frame(page_w=210, page_h=297, inset=3.5, width=203, height=279, length=6, inset_y=9)
    error, at, placed = placement_readings(portrait, [PAPER], tmp_path)
    assert str(error).startswith("Couldn't find the sheet's top-left square on the mat")
    assert error.detail.startswith(
        "no square at 11.5 mm down, 6 mm in on the mat, where it should be, nor within 4.5 mm"
    )
    assert at[0] == (230, 120) and "placement_turned" not in [p[0] for p in placed]


def test_a_square_that_reads_ink_is_never_read_turned():
    t = checked([*PLACED, *FLAT, *MARKS_OK])
    driver.cut(replace(job(), frame=DECK_BOX), t, log(), [driver.default_start(DECK_BOX)], check=True)
    out = sent(t).replace("\x1b\x05", "")
    before = out[: out.index("TB123")]
    assert moves(before)[0] == (210, 210) and (210, 4110) not in moves(before)


def test_once_the_job_is_cut_nothing_more_is_read():
    # Until 2026-10-28 the marks' ink was read again after the cut (about 27 s): it never failed in
    # output/cut, and with the cut done it guarded nothing. A paper reading there no longer matters.
    t = checked([*PLACED, *FLAT, *MARKS_OK, PAPER])
    driver.cut(job(), t, log(), [driver.default_start(FRAME)], check=True)
    out = sent(t)
    assert "D" in out.replace("TB", "") and "TB63,4" not in out[out.rindex("D") :]


def test_a_machine_that_loses_its_place_on_the_proof_cut_never_cuts_the_job():
    t = checked([*PLACED, *FLAT, *MARKS_OK, PAPER])  # after the proof cut a leg reads paper
    asked = []
    targeted = replace(job(), frame=replace(FRAME, targets=proof.targets([(100, 80), (120, 80)])))
    with pytest.raises(session.CutError, match="lost its place cutting the proof square") as e:
        driver.cut(
            targeted,
            t,
            log(),
            [driver.default_start(FRAME)],
            lambda *a: asked.append(a[:2]) or "y",
            check=True,
        )
    assert "after the proof cut the marks no longer read" in e.value.detail
    assert not asked  # stopped before anyone was asked
    assert sent(t).replace("TB", "").count("D") == 3  # the target's outline and X, nothing more


def test_a_pause_on_the_machine_waits_for_the_operator_and_the_cut_carries_on():
    said = []
    s_log = session.SessionLog(None, echo=heard(said))
    t = machine({b"\x1b\x05": [b"1\x03", b"3\x03", b"3\x03", b"3\x03", b"1\x03", b"0\x03"]})
    s = session.Session(t, s_log)
    assert s.wait_ready(5, poll=0) == "ready"  # moving, paused three polls, moving, then done
    assert said.count("Paused on the Cameo: press its pause button again to carry on") == 1
    assert protocol.status_of(b"3\x03") == "paused"


# --- scored folds and pass by pass ----------------------------------------------------
def page(tmp_path, body):
    f = tmp_path / "job.svg"
    f.write_text(
        f'<svg xmlns="http://www.w3.org/2000/svg" width="297mm" height="210mm" viewBox="0 0 297 210">{body}</svg>'
    )
    return f


OUTLINE = '<path d="M20,20 L120,20 L120,120 L20,120 Z" fill="none" stroke="#ff0000"/>'
DASH = '<path d="M60,40 L60,42" fill="none" stroke="#0000ff"/>'
FOLDS = (
    '<path d="M70,22 L70,118" fill="none" stroke="#00ff00"/>'
    '<path d="M22,70 L118,70" fill="none" stroke="#00ff00"/>'
)
BOX, SCORE = protocol.Blade(33, 4, 6), protocol.Blade(15, 4, 3)


def test_scores_go_first_in_one_light_pass_then_the_cut_with_its_own_blade(tmp_path):
    job = driver.plan(page(tmp_path, OUTLINE + FOLDS), FRAME, BOX, 3, (0.0, 0.0), SCORE)
    assert (len(job.scores), len(job.lines), job.score_blade) == (2, 1, SCORE)
    t, said = machine(), []
    driver.cut(job, t, session.SessionLog(None, echo=heard(said)), [driver.default_start(FRAME)])
    out = sent(t)
    # The scan, the box's blade, then the score blade, both folds once, the box's blade again and the
    # outline (registered from the top-left mark at 5, 5 mm: the fold at x 70 starts at y 17, x 65).
    scan, box = out.index("TB123,"), out.index("TF6,1")
    score = out.index("TF3,1")
    again = out.index("TF6,1", score)
    assert (
        scan < box < score < out.index("M340,1300") < out.index("M1300,340") < again < out.index("M300,300")
    )
    assert out.count("M340,1300") == out.count("M1300,340") == out.count("M300,300") == 1
    assert out.count("FX15,1") == 2 and out.count("\\0,0\x03Z4140,5880\x03") == 3  # one area throughout
    assert "Scored 2 fold line(s) | force 15, speed 4, depth 3" in said


def test_an_svg_without_scores_cuts_exactly_as_before(tmp_path):
    f = page(tmp_path, OUTLINE + DASH)
    job = driver.plan(f, FRAME, BOX, 3, (0.0, 1.0), SCORE)
    ordered = geometry.order(geometry.load_svg(f), start=(FRAME.inset, FRAME.top))
    before = session.Job(geometry.passes(ordered, 3), FRAME, BOX, (0.0, 1.0), shapes=ordered)
    assert job == before
    t, t0 = machine(), machine()
    driver.cut(job, t, log(), [driver.default_start(FRAME)])
    driver.cut(before, t0, log(), [driver.default_start(FRAME)])
    assert t.sent == t0.sent and sent(t).count("TF6,1") == 1


def test_a_score_blade_as_heavy_as_the_cut_is_refused_and_none_leaves_the_scores_out(tmp_path):
    f = page(tmp_path, OUTLINE + FOLDS)
    paper = protocol.Blade(10, 5, 1)  # the paper preset: one pass at force 15 would cut the folds through
    with pytest.raises(
        session.CutError, match=r"score blade \(force 15, depth 3\) is no lighter than the cut's"
    ):
        driver.plan(f, FRAME, paper, 1, (0.0, 0.0), protocol.Blade(15, 5, 3))
    assert driver.plan(f, FRAME, paper, 1, (0.0, 0.0), protocol.Blade(5, 5, 1)).scores  # lighter in force
    job = driver.plan(f, FRAME, BOX, 1, (0.0, 0.0), None)  # --no-scores: one more pass on a scored sheet
    assert (job.scores, job.score_blade, len(job.lines)) == ([], None, 1)
    t = machine()
    driver.cut(job, t, log(), [driver.default_start(FRAME)])
    assert "M340,1300" not in sent(t) and sent(t).count("TF6,1") == 1


def test_pass_by_pass_cuts_every_path_once_then_again_saying_when_each_pass_is_done(tmp_path):
    f = page(tmp_path, OUTLINE + DASH)
    job = driver.plan(f, FRAME, BOX, 3, (0.0, 0.0), SCORE, pass_by_pass=True)
    ordered = geometry.order(geometry.load_svg(f), start=(FRAME.inset, FRAME.top))
    assert job.lines == geometry.passes(ordered, 1) and job.repeat == 3
    t, said = machine(), []
    driver.cut(job, t, session.SessionLog(None, echo=heard(said)), [driver.default_start(FRAME)])
    out = sent(t)
    dash, outline = "M700,1100", "M300,300"  # inside the outline, so cut first in every pass
    assert out.count(dash) == out.count(outline) == 3
    assert out.index(dash) < out.index(outline) < out.index(dash, out.index(outline))
    assert [m for m in said if m.startswith("Cutting")] == [
        "Cutting, pass 1 of 3",
        "Cutting, pass 2 of 3",
        "Cutting, pass 3 of 3",
    ]
    # Each lap of the outline is its own move: one lap and the overcut a pass, not three in a row.
    draws = [c for c in out.split("\x03") if c.startswith("D")]
    assert len(draws) == 6
    # By default the laps stay in a row, and nothing says "pass".
    t, said = machine(), []
    driver.cut(
        driver.plan(f, FRAME, BOX, 3, (0.0, 0.0), SCORE),
        t,
        session.SessionLog(None, echo=heard(said)),
        [driver.default_start(FRAME)],
    )
    assert sent(t).count(outline) == 1 and not any("pass" in m for m in said)


def test_scores_and_cuts_both_stay_on_the_paper(tmp_path):
    off = '<path d="M290,20 L300,20" fill="none" stroke="#00ff00"/>'
    with pytest.raises(session.CutError, match="off the 297 x 210 mm page"):
        driver.plan(page(tmp_path, OUTLINE + off), FRAME, BOX, 3, (0.0, 0.0), SCORE)


def scored_job():
    fold = geometry.Polyline(((20, 80), (60, 80)))
    return replace(job(), scores=[fold], score_blade=protocol.Blade(15, 25, 3))


def test_a_scored_job_reads_the_marks_after_the_blade_change_before_it_cuts():
    t = checked([*PLACED, *FLAT, *MARKS_OK, INK])  # every reading after the check reads ink
    said = []
    driver.cut(
        scored_job(), t, session.SessionLog(None, echo=heard(said)), [driver.default_start(FRAME)], check=True
    )
    out = sent(t)
    fold, square = (
        session.cut_commands(replace(scored_job(), lines=ls))[0] for ls in (scored_job().scores, job().lines)
    )
    scores_at, outline_at = out.index(fold), out.index(square)  # the fold's first move, then the square's
    between = out[scores_at:outline_at]
    assert between.count("TB63,4") == 2 and "TF5,1" in between  # the cut blade back, then one L's legs
    assert (
        "Marks still in place after the scoring | the marks still read where the registration put them"
        in said
    )


def test_a_machine_that_loses_its_place_changing_blades_never_cuts_the_outline():
    t = checked([*PLACED, *FLAT, *MARKS_OK, PAPER])  # after the scores a leg reads paper
    with pytest.raises(session.CutError, match="lost its place changing from the scoring blade") as e:
        driver.cut(scored_job(), t, log(), [driver.default_start(FRAME)], check=True)
    assert "after the scores the marks no longer read" in e.value.detail
    out = sent(t)
    fold, square = (
        session.cut_commands(replace(scored_job(), lines=ls))[0] for ls in (scored_job().scores, job().lines)
    )
    assert fold in out and square not in out[out.index(fold) :]  # scored, not cut


def steps(out: str, marks: dict[str, str]) -> list[str]:
    """What a transcript does, step by step: each blade setup by its depth, each first move in
    ``marks`` by its name, a run of mark readings as how many there were (status polls left out)."""
    named: list[str] = []
    for c in out.replace("\x1b\x05", "").split("\x03"):
        if c.startswith("TB123,"):
            step = "scan"
        elif c.startswith("TF") and c.endswith(",1"):
            step = f"blade at depth {c[2:-2]}"
        elif c == "TB63,4":
            n = int(named.pop().split()[0]) if named and named[-1].endswith(" readings") else 0
            step = f"{n + 1} readings"
        else:
            step = marks.get(c)
        if step:
            named.append(step)
    return named


def test_a_proofed_scored_job_proves_then_scores_then_cuts_reading_the_marks_after_each():
    targeted = replace(scored_job(), frame=replace(FRAME, targets=proof.targets([(100, 80), (120, 80)])))
    t, asked = checked([*PLACED, *FLAT, *MARKS_OK, INK]), []
    driver.cut(
        targeted, t, log(), [driver.default_start(FRAME)], lambda *a: asked.append(a[:2]) or "y", check=True
    )
    first = {
        session.cut_commands(replace(targeted, lines=ls))[0]: name
        for name, ls in (
            ("proof cut", list(targeted.frame.targets[0].cuts())),
            ("scores", targeted.scores),
            ("cuts", targeted.lines),
        )
    }
    assert asked == [(0, True)]
    assert steps(sent(t), {**first, protocol.move(0, FRAME.width / 2): "park"}) == [
        f"{len(PLACED) + 4} readings",  # the square's placement and blank paper beside the marks
        "scan",
        "blade at depth 5",
        "17 readings",  # the check: every mark where the scan put it
        "blade at depth 2",  # proof.BLADE
        "proof cut",
        "blade at depth 5",  # the job's own blade again
        "2 readings",  # held: the legs of the L nearest the proof cut
        "park",  # then the operator is asked
        "blade at depth 3",  # the score blade
        "scores",
        "blade at depth 5",
        "2 readings",  # kept_place: the legs of the L nearest where the scores ended
        "cuts",
    ]


def test_going_home_on_a_paused_machine_gives_up_instead_of_waiting_for_ever(monkeypatch):
    # 2026-11-01: a cut interrupted while the Cameo was paused waited in its return for ever.
    t = machine({b"\x1b\x05": b"3\x03"})  # paused
    said = []
    clock = iter(range(0, 10_000, 30))
    monkeypatch.setattr(session.time, "monotonic", lambda: next(clock))
    monkeypatch.setattr(session.time, "sleep", lambda s: None)
    s = session.Session(t, session.SessionLog(None, echo=heard(said)))
    s.touched = True
    driver.wrap_up(s, t, session.SessionLog(None, echo=heard(said)))
    assert any("switch it off and on" in m for m in said)


def test_bluetooth_switched_off_says_so_in_plain_words(monkeypatch):
    """2026-11-15: with the Mac's Bluetooth off, a cut ended in a bleak traceback."""
    import bleak
    from bleak.exc import BleakBluetoothNotAvailableError, BleakBluetoothNotAvailableReason

    from mtgproxy.cameo.transport import BleTransport, TransportError

    async def off(*a, **k):
        raise BleakBluetoothNotAvailableError(
            "Bluetooth device is turned off", BleakBluetoothNotAvailableReason.POWERED_OFF
        )

    monkeypatch.setattr(bleak.BleakScanner, "find_device_by_filter", off)
    with pytest.raises(TransportError, match=r"(?s)Bluetooth is unavailable.*blueutil -p 1.*--usb"):
        BleTransport.connect("CAMEO 5 ALPHA", lambda *a, **k: None, timeout=1)
