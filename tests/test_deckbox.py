"""The paper deck box: handing a printed sheet over, the blades it cuts with, and its cuts through
the cut loop, with what each keeps in the sheet's sheet.json. Nothing is cut: run_cut stands in."""

import json
from dataclasses import replace
from pathlib import Path

import pytest
from typer.testing import CliRunner

from conftest import needs_engine
from mtgproxy import cli, cutting, deckbox
from mtgproxy.cameo import geometry
from test_cutting import menu

PAGE = '<svg xmlns="http://www.w3.org/2000/svg" width="297mm" height="210mm" viewBox="0 0 297 210">{}</svg>'
BOX = PAGE.format(
    '<path d="M20,20 L120,20 L120,120 L20,120 Z" fill="none" stroke="#ff0000"/>'
    '<path d="M70,22 L70,118" fill="none" stroke="#00ff00"/>'
    '<path d="M22,70 L118,70" fill="none" stroke="#00ff00"/>'
)
WINDOW = PAGE.format('<path d="M40,30 L60,30 L60,50 L40,50 Z" fill="none" stroke="#ff0000"/>')
TARGETS = [(150.0, 56.75), (170.0, 56.75), (190.0, 56.75)]


@pytest.fixture
def files(tmp_path) -> dict[str, Path]:
    box, window = tmp_path / "box.svg", tmp_path / "window.svg"
    box.write_text(BOX)
    window.write_text(WINDOW)
    return {"box": box, "window": window}


def hand_over(files, name="anti-venom", window=True, targets=TARGETS, paper="premium", printed=None, **state):
    """A sheet as `deckbox add` takes it over, with ``state`` written into its sheet.json after."""
    s = deckbox.add(
        name,
        name.replace("-", " ").title(),
        files["box"],
        5,
        paper,
        window=files["window"] if window else None,
        targets=list(targets),
        printed=printed,
    )
    if state:
        raw = json.loads((s.dir / deckbox.SHEET_FILE).read_text())
        (s.dir / deckbox.SHEET_FILE).write_text(json.dumps({**raw, **state}))
    return deckbox.Sheet.read(s.dir)


def add_args(files, *more: str) -> list[str]:
    return [
        "deckbox", "add", "--name", "anti-venom", "--title", "Anti-Venom", "--box", str(files["box"]),
        "--inset", "5", "--paper", "premium", *more,
    ]  # fmt: skip


# --- the blade ------------------------------------------------------------------------------
def test_the_stock_the_box_blade_was_found_on_gets_the_box_presets_own():
    b = deckbox.laminated_blade(deckbox.BOX_STOCK)
    assert (b.force, b.speed, b.depth, b.passes) == (33, 4, 6, 4) and b.measured and not b.beyond
    assert b.sandwich == pytest.approx(0.393, abs=0.005)
    assert cutting.BUILT_IN["box"] == cutting.Preset(33, 4, 6, 4)
    assert deckbox.blade_notes(b) == []


def test_a_125_um_pouch_gets_a_depth_step_and_a_fifth_pass_and_is_past_what_the_blade_cuts():
    stock = deckbox.Laminated(220, 125)
    assert deckbox.sandwich_mm(stock) == pytest.approx(0.483, abs=0.005)
    b = deckbox.laminated_blade(stock)
    assert (b.force, b.speed, b.depth, b.passes) == (33, 4, 7, 5)
    assert not b.measured and b.beyond  # 2026-11-01: six passes at force 33 left its bottom film whole
    assert "past what the AutoBlade cuts through" in deckbox.blade_notes(b)[0]


def test_a_thinner_sandwich_keeps_four_passes_at_a_shallower_depth_and_says_it_is_worked_out():
    b = deckbox.laminated_blade(deckbox.Laminated(135, 80))
    assert (b.depth, b.passes, b.beyond) == (5, 4, False)
    assert "worked out from 220 gsm in 80 µm and has never cut" in deckbox.blade_notes(b)[0]


def test_a_saved_box_blade_moves_the_worked_out_blades_with_it():
    cutting.save_blade("box", depth=7, force=32)
    b = deckbox.laminated_blade(deckbox.BOX_STOCK)
    assert (b.force, b.depth, b.passes) == (32, 7, 4)
    b = deckbox.laminated_blade(deckbox.Laminated(220, 125))
    assert (b.force, b.depth, b.passes) == (32, 8, 5)


def test_the_window_cuts_on_its_stock():
    assert cutting.BUILT_IN["window"] == cutting.Preset(33, 4, 3, 2)  # cut Tatyova's window clean
    assert deckbox.window_blade("220") == ("window", {})
    assert deckbox.window_blade("paper") == ("paper", {})
    assert deckbox.window_blade("cardstock") == ("paper", {"force": 20, "depth": 3, "passes": 2})
    assert deckbox.window_line("220") == "force 33 · speed 4 · depth 3 · 2 passes, the window blade"
    assert deckbox.window_line("cardstock") == "force 20 · speed 5 · depth 3 · 2 passes"
    assert deckbox.WINDOW_STOCK_FOR == {"premium": "220", "glossy": "cardstock", "plain": "paper"}


def test_a_laminated_box_is_expected_where_the_cut_logs_found_them():
    # Paper corners the cut located, mm from the grid's, each pouch's corner on the grid's and the
    # margin 3 (output/cut, 2026-10-26 to 28): each within 1.6 mm of where the cut reads first.
    laid = [(6.0, 2.5), (4.48, 3.23), (6.0, 3.5), (5.27, 1.2), (6.0, 3.0), (6.0, 2.5), (4.48, 2.14),
            (6.7, 1.52), (6.23, 2.92)]  # fmt: skip
    right, down = deckbox.paper_at()
    assert (right, down) == (5.5, 2.75)
    assert all(abs(x - right) <= 1.6 and abs(y - down) <= 1.6 for x, y in laid)
    assert deckbox.paper_at(2.5) == (5.0, 2.25)
    assert cli.default_paper_at("box") == (5.5, 2.75) and cli.default_paper_at("window") == (0.0, 0.0)


# --- handing it over --------------------------------------------------------------------------
def test_add_copies_the_cut_files_and_writes_the_sheet(files, deck_boxes):
    more = ["--window", str(files["window"]), "--target", "150,56.75", "--target", "170, 56.75",
            "--target-size", "3", "--printed", "2026-12-13T21:04:00.000Z"]  # fmt: skip
    result = CliRunner().invoke(cli.app, add_args(files, *more))
    assert result.exit_code == 0, result.output
    assert result.output.strip().splitlines() == [
        'Anti-Venom is handed over: cut its window before laminating, with "Cut a deck box" in mtg-proxy '
        "(or mtg-proxy deckbox cut anti-venom --window)."
    ]
    (folder,) = deck_boxes.iterdir()
    assert folder.name.startswith("anti-venom.")
    assert sorted(p.name for p in folder.iterdir()) == ["box.svg", "sheet.json", "window.svg"]
    raw = json.loads((folder / "sheet.json").read_text())
    assert raw["name"] == "anti-venom" and raw["title"] == "Anti-Venom" and raw["paper"] == "premium"
    assert (raw["inset"], raw["targets"], raw["target_size"]) == (5, [[150, 56.75], [170, 56.75]], 3)
    assert raw["printed"] == "2026-12-13T21:04:00.000Z" and raw["handed_over"]
    assert (raw["laminated"], raw["window_cut"], raw["box_cut"], raw["proof_targets_used"]) == (
        None, None, None, 0,
    )  # fmt: skip
    # A later change to the workbench's files can't change how this printed sheet cuts.
    files["box"].write_text(PAGE.format(""))
    assert (folder / "box.svg").read_text() == BOX


def test_a_box_without_a_window_says_to_laminate_it_first(files):
    result = CliRunner().invoke(cli.app, add_args(files))
    assert result.exit_code == 0, result.output
    assert "Anti-Venom is handed over: laminate it, then cut it" in result.output
    assert "mtg-proxy deckbox cut anti-venom)" in result.output


def test_each_add_is_a_new_printed_sheet_and_the_deck_id_finds_the_newest(files, deck_boxes):
    old = hand_over(files, printed="2026-12-01T10:00:00", proof_targets_used=3, box_cut="2026-12-02")
    new = hand_over(files, printed="2026-12-13T10:00:00")
    assert old.id != new.id and len(list(deck_boxes.iterdir())) == 2
    assert deckbox.find("anti-venom").id == new.id and new.proof_targets_used == 0
    assert deckbox.find(old.id).id == old.id
    with pytest.raises(deckbox.DeckBoxError, match="no deck box sheet 'gisa' has been handed over"):
        deckbox.find("gisa")


@pytest.mark.parametrize(
    ("args", "want"),
    [
        (["--name", "Anti Venom"], "--name wants the deck's id"),
        (["--title", " "], "--title wants the box's title on one line"),
        (["--paper", "matte"], "--paper is one of plain, glossy, premium, got 'matte'"),
        (["--inset", "2"], "--inset wants the marks' distance from the paper's edges, 3-30 mm, got 2"),
        (["--inset", "nan"], "got nan"),
        (["--target", "2,2"], "the proof target at 2,2 mm falls outside the mark frame"),
        (["--target", "150"], "--target wants X,Y in mm"),
        (["--target-size", "20"], "--target-size wants the proof targets' side, 1-10 mm, got 20"),
        (["--printed", "yesterday"], "--printed wants an ISO date-time"),
        (["--box", "missing.svg"], "--box missing.svg: no such file"),
        (["--window", "notes.txt"], "--window notes.txt can't be read as an SVG"),
        (
            ["--window", "half.svg"],
            "--window's page is 148.5 x 210 mm, the box's 297 x 210: they are one sheet",
        ),
        (["--window", "empty.svg"], "--window empty.svg has no paths to cut"),
        (["--window", "off.svg"], "its cut runs off the 297 x 210 mm page"),
    ],
)
def test_add_refuses_what_cant_describe_a_printed_sheet_and_keeps_nothing(
    files, deck_boxes, tmp_path, monkeypatch, args, want
):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "notes.txt").write_text("not an svg")
    (tmp_path / "half.svg").write_text(WINDOW.replace('width="297mm"', 'width="148.5mm"'))
    (tmp_path / "empty.svg").write_text(PAGE.format(""))
    (tmp_path / "off.svg").write_text(PAGE.format('<path d="M280,30 L300,30 L300,50 Z" stroke="#f00"/>'))
    base = add_args(files)
    for flag, value in zip(args[::2], args[1::2], strict=True):
        if flag in base:
            base[base.index(flag) + 1] = value
        else:
            base += [flag, value]
    result = CliRunner().invoke(cli.app, base)
    assert result.exit_code == 1, result.output
    assert want in result.output
    assert list(deck_boxes.iterdir()) == []


def test_a_missing_option_is_a_usage_error(files):
    result = CliRunner().invoke(cli.app, ["deckbox", "add", "--name", "x", "--box", str(files["box"])])
    assert result.exit_code == 2 and "Missing option" in result.output


# --- the sheets and their state -----------------------------------------------------------------
def test_the_list_puts_work_left_first_newest_first_and_says_whats_next(files):
    done = hand_over(files, "orah", printed="2026-12-14T09:00:00", box_cut="2026-12-14T10:00:00")
    window = hand_over(files, "tatyova", printed="2026-12-10T09:00:00")
    box = hand_over(files, "rocco", window=False, printed="2026-12-12T09:00:00")
    opened = hand_over(files, "gisa", printed="2026-12-11T09:00:00", laminated=True)
    assert [s.name for s in deckbox.sheets()] == ["rocco", "gisa", "tatyova", "orah"]
    assert window.describe() == "Tatyova · printed 2026-12-10 09:00 · window next"
    assert box.describe() == "Rocco · printed 2026-12-12 09:00 · box next"
    assert opened.describe() == "Gisa · printed 2026-12-11 09:00 · box next, its window open with it"
    assert done.describe() == "Orah · printed 2026-12-14 09:00 · cut 2026-12-14 10:00"
    result = CliRunner().invoke(cli.app, ["deckbox"])
    assert result.exit_code == 0 and result.output.splitlines()[0].endswith(
        "Rocco · printed 2026-12-12 09:00 · box next"
    )


def test_a_state_written_by_hand_is_read_and_fields_it_doesnt_know_are_kept(files):
    s = hand_over(
        files, laminated="2026-12-12", window_cut=True, proof_targets_used=2, note="from the old app"
    )
    assert (s.next(), s.targets_left(), s.window_uncut()) == ("box", 1, False)
    s.save()
    assert json.loads((s.dir / "sheet.json").read_text())["note"] == "from the old app"


def test_an_unreadable_sheet_is_left_out_of_the_list_with_why(files, deck_boxes):
    hand_over(files)
    bad = deck_boxes / "broken.20261201-000000"
    bad.mkdir()
    (bad / "sheet.json").write_text("{")
    problems: list[str] = []
    assert [s.name for s in deckbox.sheets(problems)] == ["anti-venom"]
    assert len(problems) == 1 and "broken" in problems[0]


# --- cutting it -------------------------------------------------------------------------------
def cut(monkeypatch, *args: str, run_cut=None) -> tuple[list[cutting.CutOptions], object]:
    seen: list[cutting.CutOptions] = []

    def stand_in(o):
        seen.append(replace(o))
        return run_cut(o) if run_cut else 0

    monkeypatch.setattr(cutting, "run_cut", stand_in)
    result = CliRunner().invoke(cli.app, ["deckbox", "cut", *args])
    return seen, result


def test_the_window_cuts_on_the_bare_print_with_the_print_papers_blade(files, monkeypatch):
    s = hand_over(files)
    (o,), result = cut(monkeypatch, "anti-venom", "--window")
    assert result.exit_code == 0, result.output
    assert o.svg == s.dir / "anti-venom-window.svg" and o.svg.read_text() == WINDOW
    assert (o.force, o.speed, o.depth, o.passes, o.paper) == (33, 4, 3, 2, "window")
    assert (o.reg_inset, o.paper_at, o.proof, o.run) == (5, (0.0, 0.0), False, None)
    (o,), _ = cut(monkeypatch, "anti-venom", "--window", "--stock", "cardstock")
    assert (o.force, o.speed, o.depth, o.passes) == (20, 5, 3, 2)
    (o,), _ = cut(monkeypatch, "anti-venom", "--window", "--stock", "paper", "--passes", "1")
    assert (o.force, o.speed, o.depth, o.passes) == (10, 5, 1, 1)
    hand_over(files, "plain-one", paper="plain")
    (o,), _ = cut(monkeypatch, "plain-one", "--window")
    assert o.paper == "paper"


def test_the_window_is_cut_once_the_cut_is_through_and_a_dry_run_keeps_nothing(files, monkeypatch):
    s = hand_over(files)
    _, result = cut(monkeypatch, "anti-venom", "--window", "--dry-run")
    assert result.exit_code == 0 and deckbox.Sheet.read(s.dir).window_cut is None
    _, result = cut(monkeypatch, "anti-venom", "--window")
    after = deckbox.Sheet.read(s.dir)
    assert result.exit_code == 0 and after.window_cut and not after.laminated and not after.box_cut
    assert after.next() == "box"


@pytest.mark.parametrize(
    ("args", "want"),
    [
        (["--window", "--proof"], "--proof is for the box cut, not --window's"),
        (["--window", "--laminate", "125", "--margin", "2"], "--laminate, --margin are for the box cut"),
        (["--stock", "220"], "--stock is the window's bare print: give it with --window"),
        (["--window", "--stock", "vellum"], "the window's stock is one of 220, cardstock, paper"),
        ([], "Anti Venom's window isn't cut. Cut it first, from the bare print (--window), or, laminated"),
    ],
)
def test_a_cut_that_doesnt_fit_the_sheet_stops_before_the_machine(files, monkeypatch, args, want):
    hand_over(files)
    seen, result = cut(monkeypatch, "anti-venom", *args)
    assert result.exit_code == 1 and want in result.output and seen == []


def test_a_laminated_sheets_window_can_only_be_cut_open_with_the_box(files, monkeypatch):
    hand_over(files, laminated="2026-12-12T10:00:00")
    _, result = cut(monkeypatch, "anti-venom", "--window")
    assert (
        result.exit_code == 1 and "is laminated already: its window is cut open with the box" in result.output
    )
    hand_over(files, "rocco", window=False)
    _, result = cut(monkeypatch, "rocco", "--open-window")
    assert result.exit_code == 1 and "Rocco has no window to cut open" in result.output


def test_the_box_cuts_from_its_pouch_with_the_folds_scored_first(files, monkeypatch):
    s = hand_over(files, window_cut="2026-12-12T10:00:00")
    (o,), result = cut(monkeypatch, "anti-venom")
    assert result.exit_code == 0, result.output
    assert o.svg == s.dir / "anti-venom-box.svg" and o.svg.read_text() == BOX
    assert (o.force, o.speed, o.depth, o.passes, o.paper) == (33, 4, 6, 4, "box")
    assert (o.scores, o.score_force, o.score_depth, o.score_speed) == (True, 15, 3, 10)
    assert (o.reg_inset, o.paper_at, o.proof) == (5, (5.5, 2.75), False)
    (o,), _ = cut(monkeypatch, "anti-venom", "--margin", "2.5", "--laminate", "125")
    assert o.paper_at == (5.0, 2.25) and (o.force, o.speed, o.depth, o.passes) == (33, 4, 7, 5)
    (o,), result = cut(monkeypatch, "anti-venom", "--passes", "1")
    assert (o.passes, o.scores) == (1, False)  # one more pass leaves the scored folds alone
    hand_over(files, "glossy-one", window=False, paper="glossy")
    (o,), result = cut(monkeypatch, "glossy-one")
    assert (o.depth, o.passes) == (5, 4)  # 135 gsm in 80 µm, worked out
    assert "worked out from 220 gsm in 80 µm and has never cut" in result.output


def test_an_open_window_is_cut_through_the_laminate_with_the_box(files, monkeypatch):
    s = hand_over(files)
    (o,), result = cut(monkeypatch, "anti-venom", "--open-window")
    assert result.exit_code == 0, result.output
    assert "an open window, no film across it" in result.output
    cuts, scores = geometry.load_kinds(o.svg)
    assert (len(cuts), len(scores)) == (2, 2)
    assert geometry.load_kinds(s.window_svg)[0][0] in cuts
    after = deckbox.Sheet.read(s.dir)
    assert after.box_cut and after.window_cut and after.window_open and after.laminated
    (o,), result = cut(monkeypatch, "anti-venom", "--passes", "1")  # one more pass goes round it too
    assert result.exit_code == 0 and len(geometry.load_kinds(o.svg)[0]) == 2 and not o.scores
    (o,), result = cut(monkeypatch, "anti-venom")
    assert "box is cut already: this cuts all of it again and scores the folds again" in result.output


def test_a_proof_cut_takes_the_first_target_no_cut_has_traced_and_the_sheet_keeps_count(files, monkeypatch):
    s = hand_over(files, window=False, proof_targets_used=1)

    def traces_one(o):
        o.proof_from += 1  # as run_cut does for each target it cuts
        return 0

    (o,), result = cut(monkeypatch, "anti-venom", "--proof", run_cut=traces_one)
    assert result.exit_code == 0, result.output
    assert o.proof and o.proof_targets == TARGETS and o.proof_target_size == 3 and o.proof_from == 1
    after = deckbox.Sheet.read(s.dir)
    assert after.proof_targets_used == 2 and after.box_cut and after.laminated
    assert (after.paper_gsm, after.laminate_um) == (220, 80)


def test_a_stopped_cut_keeps_its_proof_targets_and_is_not_done(files, monkeypatch):
    s = hand_over(files, window=False)

    def stops(o):
        o.proof_from += 2
        raise cutting.CutError("the marks weren't found")

    _, result = cut(monkeypatch, "anti-venom", "--proof", run_cut=stops)
    assert result.exit_code == 1
    after = deckbox.Sheet.read(s.dir)
    assert (after.proof_targets_used, after.box_cut) == (2, None) and after.laminated
    with pytest.raises(deckbox.DeckBoxError, match="cut it without a proof cut"):
        deckbox.plan_box(replace(after, proof_targets_used=3), proof=True)
    hand_over(files, "plain-box", window=False, targets=[])
    _, result = cut(monkeypatch, "plain-box", "--proof")
    assert result.exit_code == 1 and "printed without proof targets" in result.output


def test_a_box_cut_at_a_terminal_offers_one_more_pass_but_no_next_sheet(files, monkeypatch):
    hand_over(files, window=False)
    asked = menu(monkeypatch, "pass", "done")
    monkeypatch.setattr(
        cutting, "wait_for_next_sheet", lambda *a, **k: pytest.fail("watched for a next sheet")
    )
    jobs, result = cut(monkeypatch, "anti-venom", "--proof")
    assert result.exit_code == 0, result.output
    assert "Lift a corner before you unload: if it holds on, one more pass" in result.output
    assert [m for m, _ in asked] == ["Sheet 1 done:", "Sheet 1 done:"]
    assert not any("next sheet" in t for t in asked[0][1])
    assert asked[0][1][0] == "one more pass on this sheet (rescans, cuts once, no proof)"
    assert [(j.passes, j.scores, j.proof) for j in jobs] == [(4, True, True), (1, False, False)]


@needs_engine
def test_a_dry_run_of_the_anti_venom_sized_box_runs_its_whole_job(files, monkeypatch):
    hand_over(files)
    monkeypatch.setattr(cutting, "ROOT", files["box"].parent)  # keep the dry run's transcript out of output/
    result = CliRunner().invoke(
        cli.app, ["deckbox", "cut", "anti-venom", "--open-window", "--proof", "--dry-run"]
    )
    assert result.exit_code == 0, result.output
    assert "box blade, 4 passes, folds scored first" in result.output and "✓ Dry run OK" in result.output


# --- the blade settings cover the deck box -----------------------------------------------------
def test_the_blade_settings_list_the_deck_boxs_presets_and_a_saved_force_cuts_the_box(files, monkeypatch):
    result = CliRunner().invoke(cli.app, ["blade", "box", "--force", "-1"])
    assert result.exit_code == 0, result.output
    assert "box: force 32 · speed 4 · depth 6 · 4 passes  (force 32 (built-in 33)" in result.output
    hand_over(files, window=False)
    (o,), _ = cut(monkeypatch, "anti-venom")
    assert (o.force, o.depth) == (32, 6)
    from mtgproxy import cutmenu

    titles = [c.title for c in cutmenu.preset_choices("box")]
    assert titles[0].startswith("box (the laminated deck box): force 32") and titles[0].endswith("(saved)")
    assert "window (a deck box's window, bare 220 gsm): force 33 · speed 4 · depth 3 · 2 passes" in titles
    assert [c.value for c in cutmenu.paper_choices("laminate")] == ["laminate", "foil", "paper"]
