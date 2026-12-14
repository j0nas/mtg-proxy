"""cut-proxies' options: the mark frame, the stored offset, the blade presets, and the menu."""

import datetime
import json
import re
from dataclasses import replace
from pathlib import Path

import pytest
from typer.testing import CliRunner

from conftest import needs_engine
from mtgproxy import cli, cutmenu, cutting, layout, tell


def geometry():
    from mtgproxy import layout

    return layout.Geometry(8, 297.0, 210.0, 10.0, 277.0, 190.0, (0, 0, 1, 1))


def test_with_inset_moves_the_marks_and_keeps_the_page():
    moved = cutting.with_inset(geometry(), 5)
    assert (moved.reg_inset_mm, moved.reg_x_mm, moved.reg_y_mm) == (5, 287.0, 200.0)
    assert (moved.page_w_mm, moved.page_h_mm) == (297.0, 210.0)


def test_read_cut_offset(tmp_path):
    assert cutting.read_cut_offset(tmp_path / "missing.json") == (0.0, 0.0)
    p = tmp_path / "o.json"
    p.write_text(json.dumps({"y_mm": 0.5}))
    assert cutting.read_cut_offset(p) == (0.0, 0.5)
    p.write_text("garbage")
    assert cutting.read_cut_offset(p) == (0.0, 0.0)


def test_the_stored_offset_is_the_calibrated_one():
    assert cutting.read_cut_offset() == (0.0, 0.5)


def frame(inset=10.0):
    from mtgproxy.cameo import session

    return session.Frame(page_w=297, page_h=210, inset=inset, width=297 - 2 * inset, height=210 - 2 * inset)


def test_the_scan_starts_once_2_mm_into_the_square(tmp_path):
    """TB123's area search finds the square from one start: nothing is remembered between sheets."""
    o = cutting.CutOptions(out_dir=tmp_path)
    assert cutting.scan_starts(o, frame()) == ([(12, 4)], "2 mm into the square")
    assert cutting.scan_starts(o, frame(inset=5)) == ([(8.5, 1)], "3.5 mm into the square")


def test_given_starts_are_tried_as_given(tmp_path):
    o = cutting.CutOptions(out_dir=tmp_path, scan_starts=[(6.0, 17.0), (8.0, 17.0)])
    assert cutting.scan_starts(o, frame()) == ([(6.0, 17.0), (8.0, 17.0)], "--scan-start")


def test_the_default_start_follows_the_paper_and_a_given_one_stays_as_given(tmp_path):
    laid = replace(frame(inset=5), paper_at=(3.0, 3.0))  # the paper deck box, its pouch on the tack
    o = cutting.CutOptions(out_dir=tmp_path)
    assert cutting.scan_starts(o, laid) == ([(11.5, 4)], "3.5 mm into the square")
    o = cutting.CutOptions(out_dir=tmp_path, scan_starts=[(5.5, 14.5)])
    assert cutting.scan_starts(o, laid) == ([(5.5, 14.5)], "--scan-start")


def test_the_diagnose_report_says_where_the_paper_lies_when_its_off_the_grids_corner():
    head = "Before any scan, in the loaded mat's frame (page mm"
    tb63 = ", read with TB63, the slow reading (ink reads high): this Cameo's fast reading (a2) didn't open:"
    assert cutting.diagnose_report([], frame()).splitlines()[0] == head + ")" + tb63
    laid = replace(frame(), paper_at=(3.0, 2.0))
    assert cutting.diagnose_report([], laid).splitlines()[0] == (
        head + ", the paper's corner 3 mm right and 2 mm down of the mat grid's)" + tb63
    )


def test_the_diagnose_report_says_which_reading_it_read_with_and_draws_the_ink():
    # Until 2026-12-14 diagnose read TB63 only and judged by TB63's levels, while every cut registered on
    # the fast reading (a2), which reads ink low
    from mtgproxy.cameo import sensing

    row = sensing.square_rows(frame())[0]
    levels = [580] * 5 + [100] * 11 + [580] * (len(row.points) - 16)
    seen = sensing.see(row, levels, sensing.A2_SCALE)
    assert seen.peak == 100 and seen.paper == 580 and seen.shift is not None
    report = cutting.diagnose_report([seen], frame()).splitlines()
    assert "read with the sensor's fast reading (a2: ink reads low, paper high)" in report[0]
    bars = [line for line in report if line.startswith("  ") and " mm " in line]
    ink = [len(line) - len(line.rstrip("#")) for line in bars]
    assert ink[5] == 34 and ink[0] == 2  # ink at 100 the long bar, paper at 580 the short one


def cut_options(monkeypatch, *args: str) -> cutting.CutOptions:
    seen: list[cutting.CutOptions] = []
    monkeypatch.setattr(cutting, "run_cut", lambda o: seen.append(o) or 0)
    result = CliRunner().invoke(cli.app, ["cut", *args])
    assert result.exit_code == 0, result.output
    return seen[0]


def test_laminate_is_the_default_preset(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)  # no run.json here
    o = cut_options(monkeypatch)
    assert (o.force, o.speed, o.depth, o.passes) == (20, 25, 5, 3)
    assert (o.reg_length, o.reg_thickness) == (None, 1.0)  # legs: the 3x3's, 6


def test_the_paper_preset_and_explicit_flags_override_it(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    o = cut_options(monkeypatch, "--preset", "paper")
    assert (o.force, o.speed, o.depth, o.passes) == (10, 5, 1, 1)
    o = cut_options(monkeypatch, "--preset", "paper", "--passes", "2")
    assert (o.force, o.speed, o.depth, o.passes) == (10, 5, 1, 2)


def test_a_foil_run_kiss_cuts_with_the_foil_preset_and_proofs_at_that_same_blade(monkeypatch, tmp_path):
    write_run(tmp_path, "foily", paper="holo")
    monkeypatch.chdir(tmp_path)
    o = cut_options(monkeypatch, "--proof")
    assert (o.force, o.speed, o.depth, o.passes) == (7, 13, 2, 1)
    assert o.proof_blade == (7, 13, 2)  # the proof is the test of the kiss cut's depth
    assert o.paper_at == cutting.PAPER_AT["foil"] == (2.5, 0.0)  # clear of the sensor's reach on the left
    o = cut_options(monkeypatch, "--proof", "--depth", "3")
    assert (o.depth, o.proof_blade) == (3, (7, 13, 3))
    o = cut_options(monkeypatch, "--proof", "--proof-blade", "10,5,1")
    assert o.proof_blade == (10, 5, 1)
    o = cut_options(monkeypatch, "--proof", "--preset", "laminate")  # a given preset wins
    assert (o.force, o.passes, o.proof_blade, o.paper_at) == (20, 3, None, cutting.PAPER_AT["laminate"])


def test_a_foil_proof_traces_the_square_alone_so_it_peels_off_whole(monkeypatch, tmp_path):
    from mtgproxy.cameo import proof

    write_run(tmp_path, "foily", paper="holo")
    monkeypatch.chdir(tmp_path)
    assert not cut_options(monkeypatch, "--proof").proof_cross
    assert cut_options(monkeypatch, "--proof", "--proof-cross").proof_cross
    assert cut_options(monkeypatch, "--proof", "--preset", "laminate").proof_cross
    square = proof.Target(120, 11.75, cross=False)
    assert square.cuts() == (square.outline(),)
    assert len(proof.Target(120, 11.75).cuts()) == 3


def test_a_glossy_run_and_one_from_before_runs_recorded_paper_cut_as_laminate(monkeypatch, tmp_path):
    for paper in ("glossy", None):
        write_run(tmp_path, "deck", paper=paper)
        monkeypatch.chdir(tmp_path)
        o = cut_options(monkeypatch)
        assert (o.force, o.speed, o.depth, o.passes, o.proof_blade) == (20, 25, 5, 3, None)


def test_paper_at_is_right_then_down_or_one_number_for_both(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    assert cut_options(monkeypatch, "--paper-at", "3,2").paper_at == (3.0, 2.0)
    assert cut_options(monkeypatch, "--paper-at", "3").paper_at == (3.0, 3.0)
    assert cut_options(monkeypatch, "--paper-at", "2.5, 0").paper_at == (2.5, 0.0)
    assert cut_options(monkeypatch, "--paper-at", "5,-1.75").paper_at == (5.0, -1.75)  # above the grid's


def test_a_laminated_sheet_is_expected_where_the_cut_logs_found_them_and_plain_paper_on_the_grid(
    monkeypatch, tmp_path
):
    # The six proxy sheets of 2026-10-28, where the placement found each (paper corner, mm from the
    # grid's): with the frame expecting them at (0, 0) every one was hunted for, 50-160 s each.
    found = [(5.61, -0.86), (4.17, -3.39), (6.08, -2.45), (4.17, -0.7), (4.8, -1.17), (5.27, -1.02)]
    right, down = cutting.PAPER_AT["laminate"]
    assert (right, down) == (5.0, -1.75)
    assert all(abs(x - right) <= 1.5 and abs(y - down) <= 1.7 for x, y in found)  # its middle reads ink
    monkeypatch.chdir(tmp_path)
    assert cut_options(monkeypatch).paper_at == cutting.PAPER_AT["laminate"]
    assert cut_options(monkeypatch, "--preset", "paper").paper_at == (0.0, 0.0)
    assert cut_options(monkeypatch, "--preset", "paper", "--paper-at", "3").paper_at == (3.0, 3.0)


@pytest.mark.parametrize("value", ["3,2,1", "3,", "", "x", "3,y", "-21", "3,25", "nan", "inf,3"])
def test_paper_at_refuses_anything_but_one_or_two_lengths_within_reach(monkeypatch, tmp_path, value):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cutting, "run_cut", lambda o: pytest.fail(f"cut with --paper-at {value!r}"))
    result = CliRunner().invoke(cli.app, ["cut", f"--paper-at={value}"])
    want = f"--paper-at wants RIGHT,DOWN in mm, each within 20 of 0 (one number for both), got {value!r}"
    assert result.exit_code == 1 and want in result.output


def test_scored_lines_get_their_own_light_blade_unless_told_otherwise(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    o = cut_options(monkeypatch)
    assert (o.scores, o.score_force, o.score_speed, o.score_depth, o.pass_by_pass) == (
        True,
        15,
        None,
        3,
        False,
    )
    o = cut_options(monkeypatch, "--score-force", "12", "--score-speed", "6", "--score-depth", "2")
    assert (o.score_force, o.score_speed, o.score_depth) == (12, 6, 2)
    o = cut_options(monkeypatch, "--no-scores", "--pass-by-pass", "--passes", "2")
    assert (o.scores, o.pass_by_pass, o.passes) == (False, True, 2)


def test_an_svg_sheet_reaches_the_cut_as_a_path(monkeypatch, tmp_path):
    """2026-11-11: the wizard's cut handed cut_flow Click's raw str for --svg, and every --svg cut
    stopped at `'str' object has no attribute 'is_file'`."""
    monkeypatch.chdir(tmp_path)
    svg = tmp_path / "deck-window.svg"
    o = cut_options(monkeypatch, "--svg", str(svg), "--reg-inset", "5", "--preset", "paper")
    assert isinstance(o.svg, Path) and o.svg == svg


def test_an_unknown_preset_is_refused(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    result = CliRunner().invoke(cli.app, ["cut", "--preset", "cardstock"])
    assert result.exit_code == 1 and "--preset must be one of laminate, paper" in result.output


# --- proof targets ------------------------------------------------------------------
def test_the_proof_flags_name_the_targets_where_to_start_and_the_blade(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    o = cut_options(
        monkeypatch,
        *("--proof", "--proof-target", "281.5,179.5", "--proof-target", "288.5, 179.5"),
        *("--proof-target-size", "3", "--proof-from", "1", "--proof-blade", "8,4,1"),
    )
    assert o.proof_targets == [(281.5, 179.5), (288.5, 179.5)] and o.proof_target_size == 3
    assert (o.proof_from, o.proof_blade) == (1, (8, 4, 1))
    o = cut_options(monkeypatch, "--proof")
    assert (o.proof_targets, o.proof_target_size, o.proof_from, o.proof_blade) == (None, None, 0, None)


@pytest.mark.parametrize(
    ("flag", "value", "want"),
    [
        ("--proof-target", "3", "--proof-target wants X,Y in mm"),
        ("--proof-target", "0,5", "--proof-target wants X,Y in mm"),
        ("--proof-target", "5,x", "--proof-target wants X,Y in mm"),
        ("--proof-blade", "10,5", "--proof-blade wants FORCE,SPEED,DEPTH"),
        ("--proof-blade", "50,5,2", "--proof-blade wants FORCE,SPEED,DEPTH"),
    ],
)
def test_proof_flags_that_cant_be_cut_are_refused(monkeypatch, tmp_path, flag, value, want):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cutting, "run_cut", lambda o: pytest.fail(f"cut with {flag} {value!r}"))
    result = CliRunner().invoke(cli.app, ["cut", "--proof", f"{flag}={value}"])
    assert result.exit_code == 1 and want in result.output


@needs_engine
def test_a_proxy_sheets_targets_are_its_layouts_and_an_svg_sheet_has_only_its_flags():
    g = layout.build_cut_svg(None)
    sheet = cutting.sheet_targets(cutting.CutOptions(proof=True), g)
    assert [(t.x, t.y, t.size, t.number) for t in sheet] == [
        (120, 11.75, 3, 1),
        (142, 11.75, 3, 2),
        (164, 11.75, 3, 3),
        (186, 11.75, 3, 4),
    ]
    assert [t.number for t in cutting.sheet_targets(cutting.CutOptions(proof=True, proof_from=3), g)] == [4]
    box = cutting.CutOptions(svg=Path("box.svg"), proof=True)
    assert cutting.sheet_targets(box, g) == ()  # the engine didn't print it: its layout's aren't there
    assert "box.svg has no proof targets: give each one" in cutting.no_targets(box, g)
    flagged = replace(
        box, proof_targets=[(281.5, 179.5), (288.5, 179.5)], proof_target_size=3.5, proof_from=1
    )
    assert [(t.x, t.y, t.size, t.number) for t in cutting.sheet_targets(flagged, g)] == [
        (288.5, 179.5, 3.5, 2)
    ]
    used = cutting.no_targets(replace(flagged, proof_from=2), g)
    assert "all 2 proof targets on this sheet are cut already (--proof-from 2)" in used


@needs_engine
def test_a_stop_at_the_proof_cut_says_how_far_the_targets_are_cut_and_a_retry_takes_the_next(
    monkeypatch, tmp_path
):
    monkeypatch.setattr(cutting, "dry_confirm", lambda round_, rescan, tick=None: "q")
    o = cutting.CutOptions(proof=True, dry_run=True, out_dir=tmp_path)
    with pytest.raises(
        cutting.CutError,
        match="proof target 1 on this sheet is cut, so a rerun on it by hand takes --proof-from 1",
    ):
        cutting.run_cut(o)
    assert o.proof_from == 1
    monkeypatch.setattr(cutting, "dry_confirm", lambda round_, rescan, tick=None: "y")
    assert cutting.run_cut(o) == 0 and o.proof_from == 2  # the retry traced target 2
    transcript = (tmp_path / "laminate-3x3.cmds").read_text("latin1")
    assert "FX10,1\x03TJ0\x03!5,1" in transcript  # with proof.BLADE


@needs_engine
def test_proof_with_every_target_cut_already_stops_before_connecting(monkeypatch, tmp_path):
    o = cutting.CutOptions(proof=True, dry_run=True, out_dir=tmp_path, proof_from=4)
    monkeypatch.setattr(cutting, "frame_of", lambda *a, **k: pytest.fail("planned a cut"))
    with pytest.raises(cutting.CutError, match="all 4 proof targets on this sheet are cut already"):
        cutting.run_cut(o)


def test_a_sheet_printed_before_proof_targets_is_refused_for_proof(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    write_run(tmp_path, "olddeck", proof_targets=False)
    monkeypatch.setattr(cutting, "run_cut", lambda o: pytest.fail("cut with --proof"))
    result = CliRunner().invoke(cli.app, ["cut", "--proof"])
    assert (
        result.exit_code == 1
        and "olddeck was printed before its sheets carried proof targets" in result.output
    )
    o = cut_options(monkeypatch, "--dry-run")  # without --proof it cuts
    assert (o.run, o.proof) == ("olddeck", False)


def test_a_retry_on_the_same_sheet_takes_the_next_target_and_the_next_sheet_its_first(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    menu(monkeypatch, "retry", "next-proof", "done")
    seen: list[int] = []

    def run_cut(o):
        seen.append(o.proof_from)
        o.proof_from += 1  # each run traces one target
        if len(seen) == 1:
            raise cutting.CutError("stopped at the proof cut: nothing else was cut")
        return 0

    monkeypatch.setattr(cutting, "run_cut", run_cut)
    result = CliRunner().invoke(cli.app, ["cut", "--proof", "--proof-from", "1"])
    assert result.exit_code == 0, result.output
    assert seen == [1, 2, 0]


# --- the menu a bare cut-proxies shows at a terminal ---------------------------
def write_run(where, name, registration="3", proof_targets=True, paper=None):
    from mtgproxy.sidecar import RunInfo

    where.mkdir(parents=True, exist_ok=True)
    info = RunInfo(
        name,
        cards=9,
        generated="2026-10-01",
        registration=registration,
        proof_targets=proof_targets,
        paper=paper,
    )
    return info.write(where)


def test_a_run_is_cut_with_the_3x3_marks(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    write_run(tmp_path, "test-sheet")
    o = cut_options(monkeypatch, "--dry-run")
    assert (o.run, o.paper, o.svg, o.reg_length, o.reg_inset) == ("test-sheet", "laminate", None, None, None)


def test_a_4_mark_run_is_refused(monkeypatch, tmp_path):
    """A sheet printed before 3-mark only: its marks have no square for TB123 to find."""
    monkeypatch.chdir(tmp_path)
    write_run(tmp_path, "old", registration="4")
    monkeypatch.setattr(cutting, "run_cut", lambda o: pytest.fail("a 4-mark sheet was cut"))
    result = CliRunner().invoke(cli.app, ["cut", "--dry-run"])
    assert result.exit_code == 1
    assert "old was printed with 4-mark registration" in result.output
    assert "4-mark sheets are no longer supported: rebuild and reprint" in result.output
    result = CliRunner().invoke(cli.app, ["cut", "-r", "3", "--dry-run"])
    assert result.exit_code == 2 and "No such option" in result.output  # no -r: every sheet is 3-mark


def test_a_plain_sheet_is_a_3x3_and_takes_no_layout_paper_or_card(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)  # no run.json
    o = cut_options(monkeypatch, "--dry-run")
    assert (o.run, o.paper, o.svg, o.reg_inset) == (None, "laminate", None, None)
    for flag in (["--layout", "3x3"], ["-p", "a4"], ["-c", "standard"]):
        result = CliRunner().invoke(cli.app, ["cut", *flag, "--dry-run"])
        assert result.exit_code == 2 and "No such option" in result.output


def test_the_menu_names_a_run(tmp_path):
    from mtgproxy import cutmenu

    assert cutmenu.describe(write_run(tmp_path, "t")) == "t: 9 cards"


@needs_engine
def test_a_3x3_dry_run_scans_its_own_frame(tmp_path, capsys, monkeypatch):
    """The whole job against the stand-in: the frame, leg length and SVG are the 3x3 layout's."""
    monkeypatch.setattr(tell, "verbose", True)
    o = cutting.CutOptions(dry_run=True, out_dir=tmp_path)
    assert cutting.run_cut(o) == 0
    out = capsys.readouterr().out
    assert "Dry run of a laminated 3x3: 9 cards, laminate blade, 3 passes\n" in out
    assert "      9 cards (3x3)\n" in out
    assert (
        "3-mark registration (marks inset 3.5 mm, 9 mm top and bottom, 203 x 279 mm apart, 6 x 1 mm)\n" in out
    )
    assert "scan starts at (11, 1) mm, 2 mm into the square" in out
    sent = (tmp_path / "laminate-3x3.cmds").read_bytes().decode().split("\x03")
    # Legs 6 mm (TB51 in 1/20 mm), then TB123 with the frame's height and width and the start.
    assert "TB51,120" in sent and "TB123,5580,4060,220,20" in sent
    assert (tmp_path / "laminate-3x3.svg").read_text().count("<path ") == 9
    assert not (tmp_path / "scan-start.json").exists()


@needs_engine
def test_a_dry_run_moves_the_scan_start_with_the_paper_and_never_says_where_the_paper_lies(
    tmp_path, capsys, monkeypatch
):
    monkeypatch.setattr(tell, "verbose", True)
    """The deck box's sheet: landscape A4 from the SVG's own size, its 9.4 mm marks 5 mm in."""
    svg = tmp_path / "box.svg"
    svg.write_text(BOX_SVG)
    o = cutting.CutOptions(svg=svg, reg_inset=5, dry_run=True, out_dir=tmp_path, paper_at=(3.0, 3.0))
    assert cutting.run_cut(o) == 0
    out = capsys.readouterr().out
    assert (
        "scan starts at (11.5, 4) mm, 3.5 mm into the square" in out and "paper's top-left corner" not in out
    )
    sent = (tmp_path / "box.cmds").read_bytes().decode().split("\x03")
    assert "TB51,188" in sent and "TB123,4000,5740,230,80" in sent
    assert cutting.run_cut(replace(o, paper_at=(0.0, 0.0))) == 0
    out = capsys.readouterr().out
    assert "scan starts at (8.5, 1) mm" in out and "paper's top-left corner" not in out


def menu(monkeypatch, *answers):
    """Answer the menu's questions in order; returns what it asked as (message, titles)."""
    from mtgproxy import cutmenu

    asked, script = [], iter(answers)

    class Question:
        def unsafe_ask(self):
            return next(script)

    def select(message, choices):
        asked.append((message, [c.title for c in choices]))
        return Question()

    monkeypatch.setattr(cli, "_at_terminal", lambda: True)
    monkeypatch.setattr(cutmenu.questionary, "select", select)
    monkeypatch.setattr(cutting, "wait_for_next_sheet", lambda o, interrupted, **kw: False)  # Enter: menu
    return asked


def test_enter_cuts_a_laminated_3x3_over_bluetooth_and_reads_no_run_json(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    write_run(tmp_path, "mydeck")  # a deck folder: the cut no longer depends on its run
    asked = menu(monkeypatch, "laminate", "done")
    o = cut_options(monkeypatch)
    assert asked[0] == (
        "Cut:",
        [
            "Cut a laminated 3x3 · Bluetooth",
            "Cut a foil 3x3 · Bluetooth",
            "Options: slots, proof, dry run…",
            "Blade settings: more force for a dull blade",
            "Quit",
        ],
    )
    assert (o.paper, o.run, o.connection, o.paper_at) == (
        "laminate",
        None,
        "ble",
        cutting.PAPER_AT["laminate"],
    )
    assert (o.force, o.passes, o.dry_run, o.proof, o.probe) == (20, 3, False, False, False)


def test_the_foil_line_cuts_with_the_foil_preset_where_a_foil_sheet_is_laid(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    menu(monkeypatch, "foil", "done")
    o = cut_options(monkeypatch)
    assert (o.paper, o.force, o.passes, o.paper_at, o.proof_cross) == ("foil", 7, 1, (2.5, 0.0), False)


def test_foil_comes_first_when_the_newest_run_is_foil(monkeypatch, tmp_path, proxies_root):
    import os

    monkeypatch.chdir(tmp_path)  # nothing here or below: the proxies folder's runs
    old = write_run(proxies_root / "glossy", "glossy")
    os.utime(old, (1, 1))
    write_run(proxies_root / "shiny", "shiny", paper="holo")
    asked = menu(monkeypatch, "foil", "done")
    o = cut_options(monkeypatch)
    assert asked[0][1][:2] == ["Cut a foil 3x3 · Bluetooth", "Cut a laminated 3x3 · Bluetooth"]
    assert (o.paper, o.run) == ("foil", None)
    os.utime(old, None)  # a glossy run made after it: laminate first again
    asked = menu(monkeypatch, "laminate", "done")
    cut_options(monkeypatch)
    assert asked[0][1][0] == "Cut a laminated 3x3 · Bluetooth"


def test_with_no_run_anywhere_laminate_comes_first(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    asked = menu(monkeypatch, "laminate", "done")
    cut_options(monkeypatch)
    assert asked[0][1][0] == "Cut a laminated 3x3 · Bluetooth"


def test_options_pick_a_mode_then_the_paper_plain_paper_among_them(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    asked = menu(monkeypatch, "options", "proof", "paper", "done")
    o = cut_options(monkeypatch)
    assert [m for m, _ in asked[:3]] == ["Cut:", "Options:", "Paper:"]
    assert asked[1][1] == [
        "cut every card",
        "cut only some of the sheet's nine cards (asks which)",
        "a proof cut on a printed target first, then y cuts / r rescans / q stops (after the blade or its "
        "holder was reseated)",
        "dry run: no machine, checks the job",
        "probe: scan the marks, log what the machine reports, cut nothing",
        "diagnose: read across every mark, cut nothing (a sheet that won't register, ~4 min)",
    ]
    assert asked[2][1] == [
        "laminated: laminate blade, force 20 · speed 25 · depth 5 · 3 passes",
        "foil: foil blade, force 7 · speed 13 · depth 2 · 1 pass",
        "plain paper, calibration sheets: paper blade, force 10 · speed 5 · depth 1 · 1 pass",
    ]
    assert (o.paper, o.force, o.passes, o.proof, o.dry_run, o.paper_at) == (
        "paper",
        10,
        1,
        True,
        False,
        (0.0, 0.0),
    )


def test_options_diagnose_a_3x3_too(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    menu(monkeypatch, "options", "diagnose", "laminate")
    o = cut_options(monkeypatch)
    assert (o.paper, o.diagnose, o.dry_run, o.proof, o.probe) == ("laminate", True, False, False, False)


def test_a_dry_run_from_the_options_names_the_sheet_by_its_paper(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    menu(monkeypatch, "options", "dry-run", "laminate")
    o = cut_options(monkeypatch)
    assert (o.paper, o.dry_run, o.run) == ("laminate", True, None)


def test_usb_still_asks_and_says_so(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    asked = menu(monkeypatch, "laminate", "done")
    o = cut_options(monkeypatch, "--usb")
    assert asked[0][1][:2] == ["Cut a laminated 3x3 · USB", "Cut a foil 3x3 · USB"] and o.connection == "usb"


def test_any_other_flag_cuts_without_asking(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    asked = menu(monkeypatch)
    o = cut_options(monkeypatch, "--dry-run")
    assert asked == [] and o.dry_run


def test_quit_cuts_nothing(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    menu(monkeypatch, "quit")
    monkeypatch.setattr(cutting, "run_cut", lambda o: pytest.fail("cut after quit"))
    result = CliRunner().invoke(cli.app, ["cut"])
    assert result.exit_code == 0, result.output


# --- what's next after a cut ------------------------------------------------------
def cut_jobs(monkeypatch, *args: str) -> tuple[list[cutting.CutOptions], str]:
    seen: list[cutting.CutOptions] = []
    monkeypatch.setattr(cutting, "run_cut", lambda o: seen.append(o) or 0)
    result = CliRunner().invoke(cli.app, ["cut", *args])
    assert result.exit_code == 0, result.output
    return seen, result.output


def test_next_sheet_repeats_the_job_and_one_more_pass_cuts_once(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    asked = menu(monkeypatch, "next", "pass", "next", "done")
    jobs, _ = cut_jobs(monkeypatch, "--preset", "laminate")  # any flag skips the first menu
    assert [m for m, _ in asked] == [f"Sheet {n} done:" for n in (1, 2, 2, 3)]
    assert [j.sheet for j in jobs] == [1, 2, 2, 3]
    same = [replace(j, sheet=1) for j in jobs]
    assert same[0] == same[1] == same[3] and (jobs[0].passes, jobs[0].proof) == (3, False)
    assert (jobs[2].passes, jobs[2].proof, jobs[2].force) == (1, False, 20)
    assert jobs[0].scores and not jobs[2].scores  # the extra pass leaves the scored folds alone


def test_a_proofed_batch_proofs_its_first_sheet_only_unless_asked(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    asked = menu(monkeypatch, "next", "next-proof", "next", "done")
    jobs, _ = cut_jobs(monkeypatch, "--proof")
    assert [j.proof for j in jobs] == [True, False, True, False]
    assert all(j.passes == 3 for j in jobs)
    assert asked[0][1][:2] == [
        "next sheet: it's loaded, cut it now, same job, no proof cuts",
        "next sheet, proof cuts first",
    ]


def test_the_menu_flows_into_whats_next(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    asked = menu(monkeypatch, "laminate", "done")
    jobs, _ = cut_jobs(monkeypatch)
    assert len(jobs) == 1 and asked[1][0] == "Sheet 1 done:"


def test_dry_runs_and_probes_dont_ask_whats_next(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    asked = menu(monkeypatch)
    for flag in ("--dry-run", "--probe"):
        jobs, _ = cut_jobs(monkeypatch, flag)
        assert len(jobs) == 1
    assert asked == []


def watch(monkeypatch, *reloads, enter=False):
    """Script the mat watcher: each call returns the next of ``reloads`` (True: reloaded, an
    exception: raised); Enter is pressed during the countdown when ``enter``."""
    script = iter(reloads)

    def wait(o, interrupted, **kw):
        r = next(script)
        if isinstance(r, BaseException):
            raise r
        return r

    monkeypatch.setattr(cutting, "wait_for_next_sheet", wait)
    monkeypatch.setattr(cli, "_enter_within", lambda s: enter)


def test_reloading_the_mat_starts_the_next_sheet_without_a_proof(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    asked = menu(monkeypatch, "done")
    watch(monkeypatch, True, False)  # sheet 1: reloaded; sheet 2: Enter
    jobs, output = cut_jobs(monkeypatch, "--proof")
    assert [j.proof for j in jobs] == [True, False] and jobs[1].passes == 3
    assert [m for m, _ in asked] == ["Sheet 2 done:"]  # no menu after sheet 1
    assert "sheet 2 starts in 1 s" in output


def test_enter_during_the_countdown_holds_the_next_sheet(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    asked = menu(monkeypatch, "done")
    watch(monkeypatch, True, enter=True)
    jobs, _ = cut_jobs(monkeypatch, "--proof")
    assert len(jobs) == 1 and [m for m, _ in asked] == ["Sheet 1 done:"]


def test_a_mat_that_cant_be_watched_falls_back_to_the_menu(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    asked = menu(monkeypatch, "done")
    watch(monkeypatch, cutting.CutError("can't watch the mat (Cameo disconnected)"))
    jobs, output = cut_jobs(monkeypatch, "--proof")
    assert len(jobs) == 1 and len(asked) == 1 and "choose from the menu" in output


def test_from_a_script_one_cut_and_no_reminder_to_lift_a_corner(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    jobs, output = cut_jobs(monkeypatch)
    assert len(jobs) == 1 and "--passes 1" not in output and "through" not in output


def failing_then_cutting(monkeypatch, fails: int, error=None) -> list[cutting.CutOptions]:
    seen: list[cutting.CutOptions] = []

    def run_cut(o):
        seen.append(o)
        if len(seen) <= fails:
            raise error or cutting.CutError("registration marks not found")
        return 0

    monkeypatch.setattr(cutting, "run_cut", run_cut)
    return seen


def test_a_stop_before_anything_was_cut_starts_again_by_itself_once_the_sheet_is_reloaded(
    monkeypatch, tmp_path
):
    monkeypatch.chdir(tmp_path)
    asked = menu(monkeypatch, "done")
    watch(monkeypatch, True, False)  # the stop: reloaded; after the cut: Enter
    jobs = failing_then_cutting(monkeypatch, fails=1)
    result = CliRunner().invoke(cli.app, ["cut", "--proof"])
    assert result.exit_code == 0, result.output
    assert "✗ registration marks not found" in result.output
    assert "Mat loaded: sheet 1 starts again in 1 s" in result.output
    assert [m for m, _ in asked] == ["Sheet 1 done:"]  # no question before the retry
    assert jobs[0] == jobs[1] and jobs[1].proof  # the retry proofs again: no sheet has passed yet


def test_enter_while_a_stopped_sheet_waits_brings_up_try_again_or_done(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    asked = menu(monkeypatch, "retry", "next", "done")  # menu(): every watch gets Enter
    jobs = failing_then_cutting(monkeypatch, fails=1)
    result = CliRunner().invoke(cli.app, ["cut", "--proof"])
    assert result.exit_code == 0, result.output
    assert [m for m, _ in asked] == ["Sheet 1 stopped, nothing cut:", "Sheet 1 done:", "Sheet 2 done:"]
    assert asked[0][1] == [
        "try again now: same job",
        cutmenu.SCAN,  # the job registered with the sensor (the default): the Cameo's own scan instead
        "diagnose: read across every mark, cut nothing (a sheet that won't register, ~4 min)",
        "done",
    ]
    assert cutmenu.WONT_REGISTER in result.output
    assert jobs[0] == jobs[1] and jobs[1].proof
    assert replace(jobs[2], proof=True, sheet=1) == jobs[0]


def test_the_stop_menu_offers_the_cameos_own_scan_and_registers_with_it_when_chosen(monkeypatch, tmp_path):
    # The sensor's own registration stopped: the operator may register with the Cameo's own scan
    # instead, which a reload alone never does (a scan once miscut a sheet, 2026-11-11). Already on the
    # scan, there is nothing to offer.
    monkeypatch.chdir(tmp_path)
    asked = menu(monkeypatch, "scan", "done")
    jobs = failing_then_cutting(monkeypatch, fails=1)
    result = CliRunner().invoke(cli.app, ["cut", "--register", "sensor"])
    assert result.exit_code == 0, result.output
    assert [j.register for j in jobs] == ["sensor", "scan"]
    assert replace(jobs[1], register="sensor") == jobs[0]
    asked = menu(monkeypatch, "done")
    failing_then_cutting(monkeypatch, fails=1)
    CliRunner().invoke(cli.app, ["cut", "--register", "scan"])
    assert cutmenu.SCAN not in asked[0][1]


def test_a_cameo_without_the_fast_reading_goes_to_the_menu_at_once_with_the_scan_first(monkeypatch, tmp_path):
    # Firmware other than V1.04, or a2 not answering, with the default --register sensor: a reload would
    # stop the same way, and pressing the sheet flat can't help. The menu comes at once, says so, and
    # offers the Cameo's own scan first; until 2026-12-14 the run said "Rerun with --register scan",
    # which neither the wizard nor a deck box's cut could pass.
    monkeypatch.chdir(tmp_path)
    asked = menu(monkeypatch, "scan", "done")
    watched = []
    monkeypatch.setattr(cli, "_await_mat", lambda *a: watched.append(a) or True)
    no_sensor = cutting.CutError("This Cameo's fast sensor reading isn't available", sensor_missing=True)
    jobs = failing_then_cutting(monkeypatch, fails=1, error=no_sensor)
    result = CliRunner().invoke(cli.app, ["cut", "--register", "sensor"])
    assert result.exit_code == 0, result.output
    assert not watched  # no wait for a reload first
    assert asked[0] == ("Sheet 1 stopped, nothing cut:", [cutmenu.SCAN, "try again now: same job", "done"])
    assert cutmenu.NO_SENSOR in result.output and cutmenu.WONT_REGISTER not in result.output
    assert [j.register for j in jobs] == ["sensor", "scan"]


def test_a_sheet_that_wont_register_can_be_diagnosed_from_the_stop_menu_and_then_cut(monkeypatch, tmp_path):
    """The stop menu's diagnose reads the marks and cuts nothing; then the stopped job waits for the
    sheet again, and the menu comes back to try it."""
    monkeypatch.chdir(tmp_path)
    asked = menu(monkeypatch, "diagnose", "retry", "done")
    jobs = failing_then_cutting(monkeypatch, fails=1)
    result = CliRunner().invoke(cli.app, ["cut", "--proof"])
    assert result.exit_code == 0, result.output
    assert [m for m, _ in asked] == [
        "Sheet 1 stopped, nothing cut:", "Sheet 1 stopped, nothing cut:", "Sheet 1 done:",
    ]  # fmt: skip
    assert [(j.diagnose, j.proof) for j in jobs] == [(False, True), (True, True), (False, True)]
    assert replace(jobs[1], diagnose=False) == jobs[0] == jobs[2]


def test_a_cameo_that_went_off_offers_no_diagnose(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    asked = menu(monkeypatch, "done")
    failing_then_cutting(monkeypatch, 1, cutting.CutError("Lost the connection", lost=True))
    result = CliRunner().invoke(cli.app, ["cut", "--preset", "laminate"])  # a flag: no first menu
    assert result.exit_code == 1
    assert asked == [("Sheet 1 stopped, nothing cut:", ["try again now: same job", "done"])]
    assert cutmenu.WONT_REGISTER not in result.output


def test_ctrl_c_while_a_stopped_sheet_waits_brings_up_the_menu_too(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    asked = menu(monkeypatch, "done")
    watch(monkeypatch, KeyboardInterrupt())
    failing_then_cutting(monkeypatch, fails=1)
    result = CliRunner().invoke(cli.app, ["cut", "--preset", "laminate"])  # a flag: no first menu
    assert result.exit_code == 1 and [m for m, _ in asked] == ["Sheet 1 stopped, nothing cut:"]


def test_done_after_a_failure_exits_with_an_error(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    menu(monkeypatch, "done")
    failing_then_cutting(monkeypatch, fails=1)
    assert CliRunner().invoke(cli.app, ["cut", "--proof"]).exit_code == 1


def test_from_a_script_a_failure_just_fails(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    jobs = failing_then_cutting(monkeypatch, fails=1)
    result = CliRunner().invoke(cli.app, ["cut"])
    assert result.exit_code == 1 and len(jobs) == 1
    assert "✗ registration marks not found" in result.output


def test_a_job_that_cant_be_cut_stops_without_waiting_or_asking(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    asked = menu(monkeypatch)
    monkeypatch.setattr(cutting, "wait_for_next_sheet", lambda *a, **k: pytest.fail("watched the mat"))
    jobs = failing_then_cutting(monkeypatch, 1, cutting.CutError("the marks differ", stage="job"))
    result = CliRunner().invoke(cli.app, ["cut", "--proof"])
    assert result.exit_code == 1 and len(jobs) == 1 and asked == []


def test_a_stop_part_way_never_starts_again_by_itself_and_offers_the_cards_not_cut_yet(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    asked = menu(monkeypatch, "left", "done")
    watch(monkeypatch, True, False)  # the sheet reloaded after the stop; Enter after the recut
    stop = cutting.CutError("the Cameo stopped part way", stage="cut", left=(5, 6, 7, 8, 9))
    jobs = failing_then_cutting(monkeypatch, 1, stop)
    result = CliRunner().invoke(cli.app, ["cut", "--proof"])
    assert result.exit_code == 0, result.output
    assert "starts again" not in result.output
    assert [m for m, _ in asked] == ["Sheet 1 stopped part way:", "Sheet 1 done:"]
    assert asked[0][1] == [
        "the cards not cut yet: slots 5-9 (finds the marks again)",
        "this sheet from the start (finds the marks again)",
        "this sheet again, only some slots (asks which)",
        "done",
    ]
    assert [(j.sheet, j.slots, j.proof) for j in jobs] == [(1, None, True), (1, (5, 6, 7, 8, 9), False)]


def test_after_part_of_a_cut_with_no_card_known_finished_it_offers_the_sheet_from_the_start(
    monkeypatch, tmp_path
):
    monkeypatch.chdir(tmp_path)
    asked = menu(monkeypatch, "start", "done")
    jobs = failing_then_cutting(monkeypatch, 1, cutting.CutError("stopped", stage="cut"))
    result = CliRunner().invoke(cli.app, ["cut", "--slots", "4-6"])
    assert result.exit_code == 0, result.output
    assert asked[0][1][0] == "this sheet from the start (finds the marks again)"
    assert [(j.slots, j.passes) for j in jobs] == [((4, 5, 6), 3), ((4, 5, 6), 3)]


@pytest.mark.parametrize(
    "finished, want",
    [
        ((1, 2, 4), "slots 1, 2, 4 are cut, 3, 5-9 aren't"),
        ((1,), "slot 1 is cut, 2-9 aren't"),
        ((), "no card is cut whole yet"),
        (None, "part of the sheet is cut"),
    ],
)
def test_a_stop_part_way_says_which_cards_are_cut(finished, want):
    assert cutting.say_cut(finished, tuple(range(1, 10))) == want
    assert cutting.say_cut((5, 6, 7, 8), (5, 6, 7, 8, 9)) == "slots 5-8 are cut, 9 isn't"


def test_a_card_counts_as_cut_once_every_line_of_it_is_done():
    from mtgproxy.cameo import geometry

    def card(x, y):
        return geometry.Polyline(((x, y), (x + 60, y), (x + 60, y + 80), (x, y + 80), (x, y)))

    centres = ((40, 50), (110, 50), (40, 140))  # slots 1-3
    lines = [card(10, 10), card(80, 10), card(80, 10), card(10, 100)]  # slot 2 in two passes
    assert cutting.slots_cut(lines, 0, centres) == ()
    assert cutting.slots_cut(lines, 2, centres) == (1,)  # slot 2's second pass isn't done
    assert cutting.slots_cut(lines, 3, centres) == (1, 2)
    assert cutting.slots_cut(lines, 4, centres) == (1, 2, 3)


# --- the Cameo switched off mid-cut, end to end (tests/fake_cameo.py) -------------------------------
def scripted_menu(monkeypatch, *answers) -> list[tuple[str, list[str]]]:
    """Answer the cut's menus in order, the mat watched for real (unlike ``menu``)."""
    from mtgproxy import cutmenu

    asked, script = [], iter(answers)

    class Question:
        def unsafe_ask(self):
            return next(script)

    def select(message, choices):
        asked.append((message, [c.title for c in choices]))
        return Question()

    monkeypatch.setattr(cutmenu.questionary, "select", select)
    monkeypatch.setattr(cli, "_at_terminal", lambda: True)
    return asked


@needs_engine
@pytest.mark.parametrize("kind", ["ble", "usb"])
def test_a_cameo_off_before_anything_is_cut_is_waited_for_and_the_job_starts_again_by_itself(
    kind, monkeypatch, tmp_path
):
    """Off during the scan: nothing cut, so once it is on and the sheet is loaded the same job starts
    again after the countdown, with no question asked."""
    from fake_cameo import BleakStandIn, Cameo, UsbStandIn

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cutting, "ROOT", tmp_path)
    cameo = Cameo(off_on=b"TB123")
    (BleakStandIn if kind == "ble" else UsbStandIn)(cameo).install(monkeypatch)
    asked = scripted_menu(monkeypatch, "done")

    def enter_within(s):  # switches it on, loads the sheet; Enter once the sheet is cut
        if not cameo.on:
            cameo.switch_on()
        elif not cameo.loaded:
            cameo.loaded = True
        return bool(cameo.finished) and cameo.finished[-1:] == cameo.pieces[-1:] and s == 0.5

    monkeypatch.setattr(cli, "_enter_within", enter_within)
    result = CliRunner().invoke(cli.app, ["cut", "--no-check", *(["--usb"] if kind == "usb" else [])])
    out = result.output
    assert result.exit_code == 0, out
    link = "Bluetooth dropped" if kind == "ble" else "the USB cable came out"
    assert f"✗ Lost the connection to the Cameo: it went off, or {link}. Nothing was cut." in out
    assert "Load the sheet: it starts again by itself (Enter: menu)" in out
    assert "Mat loaded: sheet 1 starts again in 1 s" in out and "Sheet 1 cut" in out
    assert [m for m, _ in asked] == ["Sheet 1 done:"]


@needs_engine
def test_a_mat_that_comes_out_during_the_proof_cut_has_cut_no_card(monkeypatch, tmp_path):
    from fake_cameo import Cameo, UsbStandIn

    UsbStandIn(Cameo(unload_at=1)).install(monkeypatch)  # the proof square is the first piece
    o = cutting.CutOptions(connection="usb", check=False, register="scan", proof=True, out_dir=tmp_path)
    with pytest.raises(cutting.CutError) as e:
        cutting.run_cut(o)
    assert str(e.value) == (
        "The Cameo stopped during the proof cut (the mat came out): nothing else was cut.\nLoad the sheet again."
    )
    assert (e.value.stage, e.value.left) == ("machine", None)  # nothing cut: it starts again by itself


@needs_engine
def test_a_mat_that_comes_out_mid_cut_says_which_cards_are_cut(monkeypatch, tmp_path):
    from fake_cameo import Cameo, UsbStandIn

    cameo = Cameo(unload_at=4)
    UsbStandIn(cameo).install(monkeypatch)
    o = cutting.CutOptions(connection="usb", check=False, register="scan", out_dir=tmp_path)
    with pytest.raises(cutting.CutError) as e:
        cutting.run_cut(o)
    head, then = str(e.value).splitlines()
    said = re.fullmatch(
        r"The Cameo stopped in the middle of the cut \(the mat came out\): slots? ([\d, -]+) (?:is|are) cut, "
        r"([\d, -]+) (?:isn|aren)'t\.",
        head,
    )
    assert said, head
    assert then == "Load the sheet again, then choose what to cut."
    assert (e.value.stage, e.value.lost) == ("cut", False)
    assert e.value.left == cutting.parse_slots(said.group(2))


@needs_engine
@pytest.mark.parametrize("kind", ["ble", "usb"])
def test_switched_off_mid_cut_the_cut_says_what_is_cut_waits_for_the_cameo_and_cuts_the_rest(
    kind, monkeypatch, tmp_path
):
    """2026-12-13: the Cameo switched off mid-run crashed mtg-proxy with a traceback (bleak's
    BleakError, libusb's USBErrorNoDevice). Now: a plain stop naming the cards cut, a wait that finds
    the Cameo again once it is switched on and the sheet loaded, and the cards not cut yet."""
    from fake_cameo import BleakStandIn, Cameo, UsbStandIn

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cutting, "ROOT", tmp_path)  # the session logs
    cameo = Cameo(off_at=6)
    (BleakStandIn if kind == "ble" else UsbStandIn)(cameo).install(monkeypatch)
    asked = scripted_menu(monkeypatch, "left", "done")

    def enter_within(s):  # the operator: switches it on, then loads the sheet; Enter after the recut
        if not cameo.on:
            cameo.switch_on()
        elif not cameo.loaded:
            cameo.loaded = True
        return len(asked) == 1 and cameo.finished[-1:] == cameo.pieces[-1:] and not cameo.off_at

    monkeypatch.setattr(cli, "_enter_within", enter_within)
    real_cut = cutting.run_cut

    def run_cut(o):  # the second run: the Cameo stays on
        if o.slots is not None:
            cameo.off_at = None
        return real_cut(o)

    monkeypatch.setattr(cutting, "run_cut", run_cut)
    result = CliRunner().invoke(cli.app, ["cut", "--no-check", *(["--usb"] if kind == "usb" else [])])
    out = result.output
    assert result.exception is None or isinstance(result.exception, SystemExit), out  # no traceback
    said = re.search(
        r"✗ Lost the connection to the Cameo part way through the cut: slots? ([\d, -]+) (?:is|are) cut, ([\d, -]+) (?:isn|aren)'t\.",
        out,
    )
    assert said, out
    link = "Bluetooth dropped" if kind == "ble" else "the USB cable came out"
    assert f"It went off, or {link}: switch it on (off and on, if it stayed on)" in out
    assert "Waiting for the Cameo: switch it on… (Enter: menu)" in out
    assert "Load the sheet, then choose what to cut (Enter: menu)" in out
    finished, left = (cutting.parse_slots(g) for g in said.groups())
    assert set(finished) | set(left) == set(range(1, 10)) and not set(finished) & set(left)
    message, titles = asked[0]
    assert message == "Sheet 1 stopped part way:"
    assert titles[0] == f"the cards not cut yet: slots {layout.say_slots(left)} (finds the marks again)"
    assert asked[1][0] == "Sheet 1 done:"
    assert result.exit_code == 0, out
    assert "Sheet 1 cut" in out
    logs = sorted((tmp_path / "output" / "cut").glob("*.session.jsonl"))
    assert len(logs) == 2  # the stop's and the recut's
    (error,) = [json.loads(r) for log in logs for r in log.read_text().splitlines() if '"error"' in r]
    assert error["sent"] and error["finished"] == list(finished)


BOX_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="297mm" height="210mm" viewBox="0 0 297 210">'
    '<path d="M20,20 L120,20 L120,120 L20,120 Z" fill="none" stroke="#ff0000"/>'
    '<path d="M70,22 L70,118" fill="none" stroke="#00ff00"/>'
    '<path d="M22,70 L118,70" fill="none" stroke="#00ff00"/>'
    "</svg>"
)


@needs_engine
def test_a_dry_run_with_scored_folds_says_how_they_are_cut(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(tell, "verbose", True)
    svg = tmp_path / "box.svg"
    svg.write_text(BOX_SVG)
    o = cutting.CutOptions(reg_inset=5, svg=svg, dry_run=True, out_dir=tmp_path, force=33, speed=4, depth=6)
    assert cutting.run_cut(o) == 0
    out = capsys.readouterr().out
    assert "2 scored line(s) first: force 15 · speed 4 · depth 3 · one pass\n" in out
    assert "Scored 2 fold line(s)\n" in out and "force 15, speed 4, depth 3\n" in out
    sent = (tmp_path / "box.cmds").read_bytes().decode().split("\x03")
    assert sent.count("TF3,1") == 1 and sent.count("TF6,1") == 2
    assert cutting.run_cut(replace(o, scores=False, passes=1)) == 0
    out = capsys.readouterr().out
    assert (
        "2 fold line(s) left unscored (--no-scores)" in out
        and "TF3,1" not in (tmp_path / "box.cmds").read_text()
    )
    with pytest.raises(cutting.CutError, match="no lighter than the cut's"):
        cutting.run_cut(replace(o, force=10, speed=5, depth=1))  # --preset paper's blade


@needs_engine
def test_a_dry_run_pass_by_pass_says_so(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(tell, "verbose", True)
    o = cutting.CutOptions(dry_run=True, out_dir=tmp_path, pass_by_pass=True)
    assert cutting.run_cut(o) == 0
    out = capsys.readouterr().out
    assert "3 passes, pass by pass ·" in out and "Cutting, pass 3 of 3" in out and "scored line" not in out


def test_an_svg_sheet_says_where_its_marks_are_and_how_big_its_page_is(tmp_path):
    svg = tmp_path / "box.svg"
    svg.write_text(BOX_SVG)
    with pytest.raises(cutting.CutError, match=r"--svg box\.svg needs --reg-inset"):
        cutting.check(cutting.CutOptions(svg=svg))
    g = cutting.svg_geometry(svg)
    assert (g.page_w_mm, g.page_h_mm) == (297.0, 210.0)
    unsized = tmp_path / "unsized.svg"
    unsized.write_text(BOX_SVG.replace(' width="297mm" height="210mm"', ""))
    with pytest.raises(cutting.CutError, match=r"unsized\.svg gives no page size"):
        cutting.svg_geometry(unsized)


def test_register_defaults_to_the_sensor_and_the_scan_is_the_fallback(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    assert cut_options(monkeypatch).register == "sensor"
    assert cut_options(monkeypatch, "--register", "scan").register == "scan"
    assert cut_options(monkeypatch, "--no-check").register == "scan"


@pytest.mark.parametrize(
    "args, want",
    [
        (["--register", "laser"], "--register wants 'scan' or 'sensor', got 'laser'"),
        (["--register", "sensor", "--no-check"], "can't go with --no-check"),
    ],
)
def test_register_refuses_what_cant_work(monkeypatch, tmp_path, args, want):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cutting, "run_cut", lambda o: pytest.fail("cut"))
    result = CliRunner().invoke(cli.app, ["cut", *args])
    assert result.exit_code == 1 and want in result.output


@needs_engine
def test_a_cameo_that_cant_be_reached_stops_in_plain_words_with_its_log(monkeypatch, tmp_path):
    """Until 2026-11-29 a failed connect raised UnboundLocalError: the proof-target bookkeeping in
    run_cut's error path was only set after the connect."""
    from mtgproxy.cameo import driver
    from mtgproxy.cameo.transport import TransportError

    def unreachable(*a, **k):
        raise TransportError("Can't find the Cameo over Bluetooth (no device named like 'CAMEO 5 ALPHA').")

    monkeypatch.setattr(driver, "open_transport", unreachable)
    with pytest.raises(cutting.CutError, match="Can't find the Cameo over Bluetooth") as e:
        cutting.run_cut(cutting.CutOptions(out_dir=tmp_path))
    assert e.value.log is not None and e.value.log.parent == tmp_path
    (error,) = [json.loads(r) for r in e.value.log.read_text().splitlines() if '"error"' in r]
    assert error["msg"].startswith("Can't find the Cameo")


def test_a_stop_shows_what_happened_what_to_do_and_the_log_and_its_readings_only_when_verbose(
    monkeypatch, capsys, tmp_path
):
    """Sheet 10 of the bun-ball batch (2026-11-29): the stop the operator reads."""
    e = cutting.CutError(
        "Couldn't find the top-right mark. Nothing was cut.\n"
        "Check it printed cleanly and the sheet lies flat at that corner, then try again.",
        "the sensor found no top-right L's upright leg within 3.5 mm of 13.1 mm down, 208.2 mm in",
        tmp_path / "t.session.jsonl",
    )
    tell.failed(str(e), e.detail, e.log)
    err = capsys.readouterr().err
    assert err.splitlines() == [
        "✗ Couldn't find the top-right mark. Nothing was cut.",
        "  Check it printed cleanly and the sheet lies flat at that corner, then try again.",
        f"  Log: {tmp_path / 't.session.jsonl'}",
    ]
    monkeypatch.setattr(tell, "verbose", True)
    tell.failed(str(e), e.detail, e.log)
    assert "      the sensor found no top-right L's upright leg within 3.5 mm" in capsys.readouterr().err


# --- only some slots: a sheet whose cut went wrong part way ---------------------------
@pytest.mark.parametrize(
    "text, want",
    [
        ("5-9", (5, 6, 7, 8, 9)),
        ("1,4,7", (1, 4, 7)),
        ("7 4 1 4", (1, 4, 7)),
        ("2, 5-6", (2, 5, 6)),
        ("9", (9,)),
    ],
)
def test_slots_are_single_numbers_or_ranges_in_any_order(text, want):
    assert cutting.parse_slots(text) == want


@pytest.mark.parametrize(
    "text, want",
    [("10", "no slot 10"), ("0-3", "no slot 0"), ("9-5", "runs backwards: write 5-9"), ("a", "'a' is not a slot"),
     ("", "no slots given"), (" , ", "no slots given")],
)  # fmt: skip
def test_slots_off_the_sheet_or_unreadable_are_refused(text, want):
    with pytest.raises(ValueError, match=want):
        cutting.parse_slots(text)


def test_slots_read_as_the_operator_writes_them():
    assert layout.say_slots((1, 2, 3, 5, 7, 8)) == "1-3, 5, 7, 8"
    assert layout.say_slots((9, 5, 6, 7, 8)) == "5-9" and layout.say_slots((4,)) == "4"


def test_slots_reach_the_cut_and_bad_ones_stop_before_the_machine(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    assert cut_options(monkeypatch, "--slots", "5-9").slots == (5, 6, 7, 8, 9)
    assert cut_options(monkeypatch).slots is None
    monkeypatch.setattr(cutting, "run_cut", lambda o: pytest.fail("cut with bad --slots"))
    result = CliRunner().invoke(cli.app, ["cut", "--slots", "4,10"])
    assert result.exit_code == 1 and "--slots: the sheet has 9 slots" in result.output
    svg = tmp_path / "box.svg"
    svg.write_text(BOX_SVG)
    result = CliRunner().invoke(cli.app, ["cut", "--svg", str(svg), "--reg-inset", "5", "--slots", "1"])
    assert result.exit_code == 1 and "box.svg's paths have no slots" in result.output


@needs_engine
def test_slots_number_the_3x3_row_by_row_from_the_top_left(tmp_path):
    from mtgproxy.cameo import geometry

    whole = layout.build_cut_svg(None)
    svg = tmp_path / "some.svg"
    assert layout.build_cut_svg(svg, (1, 3, 5, 9)) == whole  # the sheet's geometry either way
    text = svg.read_text()
    assert text.count("<path ") == 4 and "slots 1, 3, 5, 9 only" in text
    assert [m for m in re.findall(r'id="card(\d)"', text)] == ["1", "3", "5", "9"]
    # Each card's (row, column) from its corner: the 63 x 88 mm cards sit about 64 and 89 mm apart.
    left, top = whole.cut_bbox_mm[:2]
    cells = [
        (round((y - top) / 89), round((x - left) / 64))
        for x, y, *_ in (pl.bbox() for pl in geometry.load_svg(svg))
    ]
    assert cells == [(0, 0), (0, 2), (1, 1), (2, 2)]
    with pytest.raises(layout.LayoutError, match="no slot 10"):
        layout.build_cut_svg(None, (10,))


@needs_engine
def test_a_dry_run_of_some_slots_cuts_only_those_and_says_so(tmp_path, capsys):
    o = cutting.CutOptions(dry_run=True, out_dir=tmp_path, slots=(5, 6, 7, 8, 9))
    assert cutting.run_cut(o) == 0
    out = capsys.readouterr().out
    assert "Dry run of a laminated 3x3: slots 5-9 of 9, laminate blade, 3 passes" in out
    assert (tmp_path / "laminate-3x3.svg").read_text().count("<path ") == 5


def test_after_some_slots_the_next_sheet_cuts_every_card_and_a_pass_keeps_them(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    menu(monkeypatch, "pass", "next", "done")
    jobs, output = cut_jobs(monkeypatch, "--slots", "4-6")
    assert [(j.sheet, j.slots, j.passes) for j in jobs] == [
        (1, (4, 5, 6), 3),
        (1, (4, 5, 6), 1),
        (2, None, 3),
    ]
    assert "Sheet 2 is a new sheet: every card on it is cut, not only slots 4-6" in output


def answer_text(monkeypatch, *answers):
    """Answer the menu's text questions in order; returns their messages."""
    from mtgproxy import cutmenu

    asked, script = [], iter(answers)

    class Question:
        def unsafe_ask(self):
            return next(script)

    def text(message, validate=None):
        asked.append((message, validate))
        return Question()

    monkeypatch.setattr(cutmenu.questionary, "text", text)
    return asked


def test_this_sheet_again_asks_which_slots_and_cuts_them_at_full_passes(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    asked = menu(monkeypatch, "slots", "next", "done")
    texts = answer_text(monkeypatch, "5-9")
    jobs, _ = cut_jobs(monkeypatch, "--proof")
    assert "this sheet again, only some slots (asks which; rescans, full passes)" in asked[0][1]
    assert [(j.sheet, j.slots, j.passes, j.proof) for j in jobs] == [
        (1, None, 3, True), (1, (5, 6, 7, 8, 9), 3, False), (2, None, 3, False),
    ]  # fmt: skip
    message, validate = texts[0]
    assert "1 2 3 / 4 5 6 / 7 8 9" in message
    assert validate("5-9") is True and "no slot 12" in validate("12")


def test_options_cut_only_some_slots(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    menu(monkeypatch, "options", "slots", "laminate", "done")
    answer_text(monkeypatch, "1,4,7")
    o = cut_options(monkeypatch)
    assert (o.paper, o.slots, o.dry_run, o.proof) == ("laminate", (1, 4, 7), False, False)


def test_an_svg_sheets_menu_offers_no_slots(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    asked = menu(monkeypatch, "done")
    svg = tmp_path / "box.svg"
    svg.write_text(BOX_SVG)
    cut_jobs(monkeypatch, "--svg", str(svg), "--reg-inset", "5", "--preset", "paper")
    assert not any("only some slots" in t for t in asked[0][1])


# --- saved blade settings ---------------------------------------------------------
def test_a_saved_force_cuts_every_sheet_after_and_a_flag_still_wins(monkeypatch, tmp_path, blade_file):
    monkeypatch.chdir(tmp_path)
    assert cutting.save_blade("laminate", force=21).force == 21
    saved = json.loads(blade_file.read_text())["laminate"]
    assert saved["force"] == 21 and saved["saved"]  # the day it was saved, for the menu
    o = cut_options(monkeypatch)
    assert (o.force, o.speed, o.depth, o.passes) == (21, 25, 5, 3)
    assert cut_options(monkeypatch, "--force", "18").force == 18
    assert cut_options(monkeypatch, "--preset", "paper").force == 10  # the other presets as built in


def test_a_value_back_at_the_built_in_drops_out_and_reset_clears_the_preset(blade_file):
    cutting.save_blade("laminate", force=21, depth=6)
    cutting.save_blade("laminate", force=20)
    assert set(json.loads(blade_file.read_text())["laminate"]) == {"depth", "saved"}
    cutting.reset_blade("laminate")
    assert not blade_file.exists() and cutting.presets() == cutting.BUILT_IN


def test_out_of_range_or_unreadable_saved_values_are_left_out(blade_file):
    blade_file.write_text(json.dumps({"laminate": {"force": 99, "depth": 6}, "cardstock": {"force": 30}}))
    assert cutting.presets()["laminate"] == replace(cutting.BUILT_IN["laminate"], depth=6)
    blade_file.write_text("garbage")
    assert cutting.presets() == cutting.BUILT_IN
    with pytest.raises(ValueError, match="outside"):
        cutting.save_blade("laminate", force=41)


def test_a_blade_value_is_a_number_or_a_change():
    assert cutting.parse_blade_value("force", "+1", 20) == 21
    assert cutting.parse_blade_value("force", " -2 ", 20) == 18
    assert cutting.parse_blade_value("force", "24", 20) == 24
    for bad in ("x", "+30", "0", ""):
        with pytest.raises(ValueError):
            cutting.parse_blade_value("force", bad, 20)


def test_the_headline_says_a_saved_blade_with_its_numbers():
    cutting.save_blade("laminate", force=21)
    o = cutting.CutOptions(force=21, dry_run=True)
    assert "laminate blade as saved, force 21, speed 25, depth 5" in cutting.headline(
        o, "t", "9 cards", False
    )
    o = cutting.CutOptions(force=20, dry_run=True)
    assert ", blade at force 20, speed 25, depth 5" in cutting.headline(o, "t", "9 cards", False)


def test_the_blade_command_saves_a_change_and_shows_it(blade_file):
    result = CliRunner().invoke(cli.app, ["blade", "laminate", "--force", "+1"])
    assert result.exit_code == 0, result.output
    assert (
        "laminate: force 21 · speed 25 · depth 5 · 3 passes  (force 21 (built-in 20), saved " in result.output
    )
    result = CliRunner().invoke(cli.app, ["blade", "foil", "--force", "-1"])
    assert result.exit_code == 0 and cutting.presets()["foil"].force == 6
    result = CliRunner().invoke(cli.app, ["blade", "laminate", "--reset"])
    assert result.exit_code == 0 and cutting.presets()["laminate"].force == 20
    result = CliRunner().invoke(cli.app, ["blade", "laminate", "--force", "50"])
    assert result.exit_code == 1 and "outside the Cameo's 1-40" in result.output


def test_the_menus_blade_settings_save_a_change_before_the_cut(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    write_run(tmp_path, "mydeck")
    asked = menu(monkeypatch, "blade", "laminate", "force", "done", "laminate", "done")
    answer_text(monkeypatch, "+1")
    o = cut_options(monkeypatch)
    assert [m for m, _ in asked][:4] == [
        "Cut:", "Blade settings of which preset?", "laminate blade, force 20 · speed 25 · depth 5 · 3 passes, as built in:",
        f"laminate blade, force 21 · speed 25 · depth 5 · 3 passes (saved {datetime.date.today()}):",
    ]  # fmt: skip
    assert asked[4][1][0] == "Cut a laminated 3x3 · Bluetooth"
    assert o.force == 21


def test_more_force_after_a_sheet_cuts_the_extra_pass_and_the_next_sheet_with_it(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    menu(monkeypatch, "blade", "force", "done", "pass", "next", "done")
    texts = answer_text(monkeypatch, "+1")
    jobs, out = cut_jobs(monkeypatch, "--preset", "laminate")
    message, validate = texts[0]
    assert message == "Force, now 20 (1-40): a number, or +1 / -1; empty keeps it:"
    assert validate("+21") == "force 41 is outside the Cameo's 1-40" and validate("+1") is True
    assert [(j.force, j.passes) for j in jobs] == [(20, 3), (21, 1), (21, 3)]
    assert "This job cuts at force 21 · speed 25 · depth 5 · 3 passes from here" in out
    assert cutting.presets()["laminate"].force == 21  # and every cut after this one


def test_a_force_given_as_a_flag_holds_when_the_preset_changes_between_sheets(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    menu(monkeypatch, "blade", "depth", "done", "next", "done")
    answer_text(monkeypatch, "6")
    jobs, out = cut_jobs(monkeypatch, "--force", "18")
    assert [(j.force, j.depth) for j in jobs] == [(18, 5), (18, 6)]
    assert "--force as given" in out
