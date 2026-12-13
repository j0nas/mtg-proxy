from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from conftest import needs_engine
from mtgproxy import build, engine
from mtgproxy.build import (
    BuildError,
    BuildOptions,
    fetch_args_for,
    prepare_out,
    prune_to_tokens,
    resolve_deck,
)
from mtgproxy.cli import app
from mtgproxy.decks import FetchedDeck
from mtgproxy.paths import NOTES_NAME

runner = CliRunner()


def test_fetch_args_defaults_and_flags():
    assert fetch_args_for(BuildOptions()) == ["--skip_basics"]
    assert fetch_args_for(BuildOptions(fancy_art=True)) == [
        "--skip_basics",
        "--prefer_showcase",
        "--prefer_extra_art",
    ]
    o = BuildOptions(include_basics=True, token_copies=2, fetch_args=["--prefer_set", "sld"])
    assert fetch_args_for(o) == ["--tokens", "--token_copies", "2", "--prefer_set", "sld"]


def test_resolve_deck_file_and_errors(decklist):
    d = resolve_deck(BuildOptions(deck=str(decklist)))
    assert d.name == "mydeck" and d.path == decklist.resolve() and d.fmt == "mtga"
    assert resolve_deck(BuildOptions(deck=str(decklist), tokens_only=True)).name == "mydeck-tokens"
    assert resolve_deck(BuildOptions(test_mode=True)).name == "test-sheet"
    with pytest.raises(BuildError, match="no decklist given"):
        resolve_deck(BuildOptions())
    with pytest.raises(BuildError, match="decklist not found"):
        resolve_deck(BuildOptions(deck="nope.txt"))


def test_resolve_deck_url_uses_fetched_name(monkeypatch):
    fetched = FetchedDeck("archidekt", "Baby Lasagna", {"considering": ["1 Sol Ring"]})
    monkeypatch.setattr(build, "fetch_deck", lambda ref, boards: fetched)
    d = resolve_deck(BuildOptions(deck="https://archidekt.com/decks/1/x", boards=["considering"]))
    assert d.name == "baby-lasagna-considering" and d.path is None and d.fetched is fetched


def test_a_decklist_file_has_no_boards_and_says_so(decklist, capsys):
    """A decklist prints every line in it: another board alongside main is a warning, on its own an error."""
    d = resolve_deck(BuildOptions(deck=str(decklist), boards=["main", "side", "considering"]))
    assert d.name == "mydeck"
    assert (
        "warning: only Moxfield and Archidekt deck URLs have boards, so the sideboard and the considering "
        "cards add nothing: a decklist file prints every line in it (mydeck.txt)"
    ) in capsys.readouterr().err
    with pytest.raises(BuildError, match="--board side: only Moxfield and Archidekt deck URLs have boards"):
        resolve_deck(BuildOptions(deck=str(decklist), boards=["side"]))
    resolve_deck(BuildOptions(deck=str(decklist)))
    assert capsys.readouterr().err == ""


def test_prepare_out_keeps_everything_and_clear_stale_removes_only_our_artifacts(tmp_path):
    out = tmp_path / "deck"
    out.mkdir()
    for n in ("deck.pdf", "deck-duplex.pdf", NOTES_NAME, "deck.txt", "run.json", "keep.png"):
        (out / n).write_text("x")
    assert prepare_out(tmp_path, "deck") == out
    assert len(list(out.iterdir())) == 6  # a failed run must not have wiped the previous PDF
    build.clear_stale(out, "deck")
    assert sorted(p.name for p in out.iterdir()) == ["deck.txt", "keep.png", "run.json"]
    with pytest.raises(BuildError, match="--out dir not found"):
        prepare_out(tmp_path / "missing", "deck")


def test_prune_to_tokens(tmp_path, monkeypatch):
    front, ds = tmp_path / "front", tmp_path / "ds"
    front.mkdir(), ds.mkdir()
    for n in ("1SolRing1.png", "2Ophiomancer_token1.png", "3Card1.jpg"):
        (front / n).write_bytes(b"x")
    (ds / "4Dfc1.png").write_bytes(b"x")
    monkeypatch.setattr(engine, "FRONT", front)
    monkeypatch.setattr(engine, "DOUBLE_SIDED", ds)
    assert prune_to_tokens() == 3
    assert [p.name for p in front.iterdir()] == ["2Ophiomancer_token1.png"]


@needs_engine
def test_cli_make_dry_run_resolves_without_network(decklist, tmp_path):
    r = runner.invoke(
        app, ["make", str(decklist), "-o", str(tmp_path), "--dry-run", "--", "--prefer_set", "sld"]
    )
    assert r.exit_code == 0, r.output
    assert "dry run: mydeck" in r.output and "'--prefer_set', 'sld'" in r.output
    assert (tmp_path / "mydeck").is_dir()


@needs_engine
def test_cli_make_dry_run_url_writes_decklist_into_output(monkeypatch, tmp_path):
    fetched = FetchedDeck("moxfield", "My Deck", {"main": ["1 Sol Ring (CMM) 464"]})
    monkeypatch.setattr(build, "fetch_deck", lambda ref, boards: fetched)
    r = runner.invoke(app, ["make", "https://moxfield.com/decks/abc", "-o", str(tmp_path), "--dry-run"])
    assert r.exit_code == 0, r.output
    assert (tmp_path / "my-deck" / "my-deck.txt").read_text() == "1 Sol Ring (CMM) 464\n"


@needs_engine
def test_make_takes_several_boards_and_records_them(monkeypatch, tmp_path):
    """--board repeats or takes a list; the run is named after the boards, its decklist keeps them under
    MTGA headers the engine skips (a card on two boards prints twice), and run.json records them."""
    from mtgproxy import decks

    asked = []

    def fetch(ref, boards):
        asked.append(boards)
        return FetchedDeck(
            "moxfield",
            "My Deck",
            {b: ["1 Sol Ring (CMM) 464", f"1 Card {b}"] for b in boards},
            ["'My Deck' has no considering cards, so this prints the main deck and the sideboard"],
        )

    monkeypatch.setattr(build, "fetch_deck", fetch)
    url = "https://moxfield.com/decks/abc"
    for args in (["--board", "main", "--board", "side"], ["--board", "side,main"]):
        r = runner.invoke(app, ["make", url, "-o", str(tmp_path), "--dry-run", *args])
        assert r.exit_code == 0, r.output
        assert asked.pop() == ["main", "side"]
    assert "[main 2, side 2] — 4 entries" in r.output
    assert "warning: 'My Deck' has no considering cards" in r.output
    text = (tmp_path / "my-deck-with-side" / "my-deck-with-side.txt").read_text()
    assert text == "Deck\n1 Sol Ring (CMM) 464\n1 Card main\n\nSideboard\n1 Sol Ring (CMM) 464\n1 Card side\n"
    read = engine.read_deck_lines(text.splitlines(), "mtga")
    assert [c[0] for c in read if c] == ["Sol Ring", "Card main", "Sol Ring", "Card side"]
    assert decks.SECTION_HEADERS["side"] in text

    r = runner.invoke(app, ["make", url, "-o", str(tmp_path), "--dry-run", "--board", "side"])
    assert r.exit_code == 0 and asked.pop() == ["side"]
    assert (
        tmp_path / "my-deck-side" / "my-deck-side.txt"
    ).read_text() == "1 Sol Ring (CMM) 464\n1 Card side\n"
    r = runner.invoke(app, ["make", url, "--dry-run", "--board", "main,commander"])
    assert r.exit_code == 1 and "unknown board 'commander'" in r.output and not asked
    assert BuildOptions(boards=["main", "side"]).recorded()["boards"] == ["main", "side"]


@needs_engine
def test_engine_usage_errors_become_clean_messages(decklist):
    with pytest.raises(RuntimeError, match="fetch: No such option '--nope'"):
        engine.fetch_cards(decklist, "mtga", ["--nope"])


def test_cli_validation():
    assert runner.invoke(app, ["--version"]).output.startswith("mtg-proxy ")
    r = runner.invoke(app, ["make", "x.txt", "-t", "2", "--tokens-only", "2"])
    assert r.exit_code == 1 and "mutually exclusive" in r.output
    r = runner.invoke(app, ["make", "--bogus"])
    assert r.exit_code == 2 and "No such option" in r.output  # strict parsing: typos never reach the engine
    r = runner.invoke(app, ["make", "x.txt", "--bogus"])
    assert r.exit_code == 2 and "No such option" in r.output
    r = runner.invoke(app, ["make", "--test", "--print", "EPSON_ET_8550_Series"])
    assert r.exit_code == 1 and "takes no decklist" in r.output  # --print is a flag, no printer argument
    r = runner.invoke(app, ["make", "--test", "--printer", "X"])
    assert r.exit_code == 2 and "No such option" in r.output
    r = runner.invoke(app, ["cut", "--bogus"])
    assert r.exit_code == 2 and "No such option" in r.output
    r = runner.invoke(app, ["make", "missing.txt", "--dry-run"])
    assert r.exit_code == 1 and "decklist not found" in r.output
    r = runner.invoke(app, ["make", "x.txt", "-r", "3", "--dry-run"])
    assert r.exit_code == 2 and "No such option" in r.output  # every sheet is 3-mark: no -r


def test_cli_notes_and_cut_errors(tmp_path):
    r = runner.invoke(app, ["notes", "-o", str(tmp_path)])
    assert r.exit_code == 1 and "no make-proxies output" in r.output
    (tmp_path / "d").mkdir()
    (tmp_path / "d" / NOTES_NAME).write_text("# d notes\n")
    r = runner.invoke(app, ["make", "--notes", "d", "-o", str(tmp_path)])
    assert r.exit_code == 0 and "# d notes" in r.output
    r = runner.invoke(app, ["cut", "--run", str(tmp_path / "nowhere")])
    assert r.exit_code == 1 and "no run.json" in r.output


def test_cli_cut_takes_geometry_from_sidecar(tmp_path, monkeypatch):
    (tmp_path / "run.json").write_text(json.dumps({
        "name": "orah", "paper": "a4", "card_size": "standard", "layout": "3x3", "registration": "3",
        "cards": 9, "fronts_only": True, "generated": "2026-09-17",
    }))  # fmt: skip
    captured = {}

    def fake_run_cut(o):
        captured.update(vars(o))
        return 0

    from mtgproxy import cutting

    monkeypatch.setattr(cutting, "run_cut", fake_run_cut)
    r = runner.invoke(app, ["cut", "--run", str(tmp_path), "--passes", "4"])
    assert r.exit_code == 0, r.output
    assert (captured["label"], captured["passes"]) == ("orah", 4)  # run.json's older fields are ignored
    assert isinstance(captured["out_dir"], Path)
    assert captured["connection"] == "ble"  # Bluetooth unless asked otherwise
    r = runner.invoke(app, ["cut", "--run", str(tmp_path), "--usb"])
    assert captured["connection"] == "usb"


def test_move_tokens_last_reindexes_by_token_name(tmp_path, monkeypatch):
    front, ds = tmp_path / "front", tmp_path / "ds"
    front.mkdir(), ds.mkdir()
    for n in (
        "1SolRing1.png",
        "5FaerieDragon_token1.png",
        "5FaerieDragon_token2.png",
        "9Treasure_token1.png",
        "14Beast_token1.png",
        "96Forest3.png",
    ):
        (front / n).write_bytes(b"x")
    (ds / "5FaerieDragon_token1.png").write_bytes(b"back")  # double-faced token back
    monkeypatch.setattr(engine, "FRONT", front)
    monkeypatch.setattr(engine, "DOUBLE_SIDED", ds)
    assert build.move_tokens_last() == 5
    from natsort import natsorted

    assert natsorted(p.name for p in front.iterdir()) == [
        "1SolRing1.png", "96Forest3.png",
        "10000Beast_token1.png", "10001FaerieDragon_token1.png", "10001FaerieDragon_token2.png", "10002Treasure_token1.png",
    ]  # fmt: skip
    assert [p.name for p in ds.iterdir()] == ["10001FaerieDragon_token1.png"]
    assert build.move_tokens_last() == 0  # idempotent
    assert build.prune_to_tokens() == 2  # --tokens-only still recognises the renamed files


@needs_engine
def test_cli_make_is_nine_a_sheet(decklist, tmp_path):
    r = runner.invoke(app, ["make", str(decklist), "-o", str(tmp_path), "--dry-run"])
    assert r.exit_code == 0, r.output
    assert "(3x3 layout of 9 cards, format" in r.output


def test_every_sheet_is_3_mark_3x3_in_the_engines_tighter_layout_without_a_label():
    args = build.PDF_BASE_ARGS
    assert args[args.index("--registration") + 1] == "3"
    assert args[args.index("--paper_size") + 1] == "a4" and args[args.index("--card_size") + 1] == "standard"
    assert "--borderless" in args and args[args.index("--label") + 1] == ""


@pytest.fixture
def game(tmp_path, monkeypatch):
    """The engine's game/ dirs in tmp_path, its PDF step a stand-in that records its arguments."""
    from mtgproxy import manifest, trim

    game = tmp_path / "game"
    for name in ("FRONT", "BACK", "DOUBLE_SIDED", "OUTPUT"):
        (game / name.lower()).mkdir(parents=True)
        monkeypatch.setattr(engine, name, game / name.lower())
    monkeypatch.setattr(manifest, "STATE_FILE", game / ".manifest.json")
    monkeypatch.setattr(trim, "STATE_FILE", game / ".trimmed.json")
    monkeypatch.setattr(engine, "clean_images", lambda: [f.unlink() for f in (game / "front").iterdir()])
    monkeypatch.setattr(build, "duplex_offset_args", lambda: [])
    calls: list[list[str]] = []

    def create_pdf(args):
        calls.append(args)
        out = (
            args[args.index("--output_path") + 1] if "--output_path" in args else game / "output" / "game.pdf"
        )
        Path(out).write_bytes(b"%PDF-1.4\n")

    monkeypatch.setattr(engine, "create_pdf", create_pdf)
    return calls


@needs_engine
def test_a_run_records_its_marks_for_cut_proxies(tmp_path, monkeypatch, game):
    """The test sheet through the whole build (the engine's PDF step stood in): the engine is asked
    for its tighter layout with 3 marks, one sheet holds 9, and run.json and the notes say so."""
    from mtgproxy.sidecar import RunInfo

    monkeypatch.setattr(
        build,
        "write_test_cards",
        lambda n, front: [(front / f"test_{i:02d}.png").write_bytes(b"x") for i in range(1, n + 1)],
    )
    out = tmp_path / "out"
    out.mkdir()
    result = build.run_build(BuildOptions(test_mode=True, out_parent=out))
    assert result.cards == 9  # one full sheet of gauges
    args = game[0]
    assert "--borderless" in args and args[args.index("--registration") + 1] == "3"
    info = RunInfo.read(result.out / "run.json")
    assert (info.registration, info.cards) == ("3", 9)
    assert info.marks == {"inset": 3.5, "inset_y": 9.0, "length": 6.0}
    notes = (result.out / NOTES_NAME).read_text()
    assert "| 3x3 on A4 | registration: 3-mark | cards: 9" in notes


@needs_engine
def test_a_3x3_deck_gets_pages_of_nine_and_a_duplex_sheet(tmp_path, monkeypatch, game):
    from mtgproxy import manifest
    from mtgproxy.sidecar import RunInfo

    for i in range(1, 11):
        (engine.FRONT / f"{i}Card{chr(64 + i)}1.png").write_bytes(b"x")  # 1CardA1.png ..
    files, _ = manifest.partition(duplex_dfc=True)  # in the engine's order
    per_page = build.per_page()
    sheet = manifest.make_sheet(manifest.MAIN, files, "d.pdf", per_page, manifest.Recorder())
    assert (sheet.per_page, sheet.pages, len(sheet.page(2))) == (9, 2, 1)
    assert manifest.locate(sheet.cards[9], {manifest.MAIN: sheet}) == "p2.1"  # slot numbers per 9
    assert sheet.cards[9].name == "CardJ"
    assert build._defer(files, 9)[1] == files[9:]  # --defer-partial leaves the tenth for the backlog

    # A double-faced card goes on a 3x3 duplex sheet: pages front and back (no --only_fronts) with
    # the saved duplex offset, in the tighter layout.
    monkeypatch.setattr(build, "duplex_offset_args", lambda: ["--load_offset"])
    (engine.DOUBLE_SIDED / files[0].name).write_bytes(b"back")
    deck = tmp_path / "deck.txt"
    deck.write_text("1 Card\n")
    result = build.run_build(BuildOptions(deck=str(deck), skip_fetch=True, out_parent=tmp_path))
    fronts, duplex = game
    assert "--only_fronts" in fronts and "--load_offset" not in fronts and "--no_back_marks" not in fronts
    assert "--only_fronts" not in duplex and "--load_offset" in duplex and "--no_back_marks" in duplex
    assert duplex[duplex.index("--registration") + 1] == "3" and "--borderless" in duplex
    assert (result.cards, result.dfc_count, result.duplex_pdf.name) == (10, 1, "deck-duplex.pdf")
    info = RunInfo.read(result.out / "run.json")
    assert (info.sheets["duplex"]["per_page"], info.duplex_pdf) == (9, "deck-duplex.pdf")

    game.clear()
    split = build.run_build(
        BuildOptions(deck=str(deck), skip_fetch=True, out_parent=tmp_path, duplex_dfc=False)
    )
    assert split.cards == 11 and len(game) == 1  # --split-faces: both faces on the 3x3 sheet


def _duplex_pages(tmp_path, extra: tuple[str, ...] = (), ppi: int = 50):
    """The engine's real duplex PDF (``tmp_path``/sheet.pdf) for 9 flat-coloured cards at 50 ppi: a
    front's own top-right carries a white square, a back's own top-left a black one. Returns the
    two pages (landscape, as the engine saves every sheet) and the colours."""
    import numpy as np
    from PIL import Image, ImageDraw
    from pypdf import PdfReader

    colours = [(230, 25, 75), (60, 180, 75), (0, 130, 200), (245, 130, 48), (145, 30, 180),
               (70, 240, 240), (240, 50, 230), (210, 245, 60), (128, 128, 0)]  # fmt: skip
    dirs = {d: tmp_path / d for d in ("front", "back", "ds")}
    for d in dirs.values():
        d.mkdir(parents=True)
    for i, c in enumerate(colours, 1):
        for side, (x0, fill) in (("front", (126 - 46, "white")), ("ds", (16, "black"))):
            im = Image.new("RGB", (126, 176), c)
            ImageDraw.Draw(im).rectangle([x0, 16, x0 + 30, 46], fill=fill)
            im.save(dirs[side] / f"{i}Card{i}1.png")
    # The back folder stays empty, as the build leaves game/back: a duplex card's back is its own face.
    out = tmp_path / "sheet.pdf"
    engine.create_pdf([
        *build.PDF_BASE_ARGS, "--front_dir_path", str(dirs["front"]), "--double_sided_dir_path", str(dirs["ds"]),
        "--back_dir_path", str(dirs["back"]), "--output_path", str(out), "--ppi", str(ppi), *extra,
    ])  # fmt: skip
    pages = [np.asarray(p.images[0].image.convert("RGB")).astype(int) for p in PdfReader(out).pages]
    return pages, colours


def _card(page, colour, marker):
    """(bbox incl. bleed, marker centre) of the card in ``colour`` on ``page``."""
    import numpy as np

    mask = np.abs(page - np.array(colour)).sum(axis=2) < 60
    cols, rows = mask.sum(axis=0), mask.sum(axis=1)  # JPEG fringes elsewhere hold a few pixels at most
    xs, ys = np.nonzero(cols > cols.max() / 2)[0], np.nonzero(rows > rows.max() / 2)[0]
    x0, y0, x1, y1 = xs.min(), ys.min(), xs.max(), ys.max()
    sub = page[y0 : y1 + 1, x0 : x1 + 1]
    my, mx = np.nonzero(sub.min(axis=2) > 235 if marker == "white" else sub.max(axis=2) < 60)
    return (x0, y0, x1, y1), (x0 + mx.mean(), y0 + my.mean())


@needs_engine
def test_each_back_sits_behind_its_front_for_a_long_edge_flip(tmp_path):
    """Both pages are landscape, so a long-edge flip mirrors the page top to bottom: a front at
    (x, y) is backed by the back page's (x, h - y). Each back's box is its front's, mirrored, and its
    own top-left (the black square) sits behind its front's top-right (the white one), so the back
    reads upright once the card is turned over side to side. At 300 ppi (2026-10-25) each back sat
    within 0 px of its mirrored front, and the saved duplex offset moved the back pages alone, by
    (-2, +2) px."""
    (front, back), colours = _duplex_pages(tmp_path)
    h = front.shape[0]
    for c in colours:  # within 2 px, 1 mm at 50 ppi (JPEG edges); a wrong flip is a card off
        (fx0, fy0, fx1, fy1), white = _card(front, c, "white")
        (bx0, by0, bx1, by1), black = _card(back, c, "black")
        assert abs(bx0 - fx0) <= 2 and abs(bx1 - fx1) <= 2
        assert abs(by0 - (h - 1 - fy1)) <= 2 and abs(by1 - (h - 1 - fy0)) <= 2
        assert abs(black[0] - white[0]) <= 2 and abs(black[1] - (h - 1 - white[1])) <= 2


@needs_engine
def test_back_pages_carry_no_registration_marks(tmp_path):
    """Turned over the long edge, a back page's square sits behind the front's top-right L and showed
    through enough to make the cutter misread it (2026-10-26), so mtg-proxy's back pages have none:
    nothing dark on a back page outside its cards. The engine's own default still prints them."""
    import numpy as np

    def stray_ink(page, colours):
        cards = np.zeros(page.shape[:2], bool)
        for c in colours:
            (x0, y0, x1, y1), _ = _card(page, c, "black")
            cards[max(0, y0 - 2) : y1 + 3, max(0, x0 - 2) : x1 + 3] = True  # JPEG fringes at the edges
        return int(((page.sum(axis=2) < 150) & ~cards).sum())

    (_, marked), colours = _duplex_pages(tmp_path / "marked")
    (_, plain), _ = _duplex_pages(tmp_path / "plain", extra=tuple(build.BACK_PAGES))
    assert stray_ink(marked, colours) > 20 and stray_ink(plain, colours) == 0


def test_there_is_no_card_back_option():
    """Every sheet is fronts only: a card back behind every card printed 12 sheets of nothing but
    backs on 2026-11-15, from a wizard box labelled as something else (docs/lessons.md)."""
    for args in (["make", "x.txt", "--backs", "--dry-run"], ["make", "x.txt", "--back", "b.png", "--dry-run"],
                 ["backlog", "build", "--backs", "-n"], ["make-back"]):  # fmt: skip
        r = runner.invoke(app, args)
        assert r.exit_code == 2 and ("No such option" in r.output or "No such command" in r.output), args


def test_cli_trim_parsing():
    r = runner.invoke(app, ["make", "x.txt", "--trim", "Temple Garden:9", "--dry-run"])
    assert r.exit_code == 1 and "between 0 and 3" in r.output


@pytest.mark.parametrize(
    ("opts", "why"),
    [
        (dict(test_mode=True, duplex_dfc=False), "--foil cannot be combined with --test"),
        (dict(deck="x.txt", defer_partial=True, duplex_dfc=False), "the backlog prints on glossy"),
        (dict(deck="x.txt"), "a foil sheet is single-sided"),
    ],
)
def test_a_foil_build_refuses_what_a_sticker_sheet_cant_be(opts, why):
    with pytest.raises(build.BuildError, match=why):
        build.run_build(BuildOptions(foil=True, **opts))


def test_a_runs_paper_comes_from_run_json_and_older_runs_by_name():
    from mtgproxy.sidecar import RunInfo

    def info(name, paper=None):
        return RunInfo(name, cards=9, generated="2026-11-15", paper=paper)

    assert build.paper_for(info("deck", "holo")) == "holo"
    assert build.paper_for(info("deck")) == "glossy"
    assert build.paper_for(info(build.TEST_SHEET_NAME)) == "plain"
    assert BuildOptions(foil=True).paper == "holo" and BuildOptions(test_mode=True).paper == "plain"
    assert BuildOptions().paper == "glossy"


def test_redo_refuses_a_foil_run_since_the_backlog_prints_on_glossy(tmp_path):
    from mtgproxy.sidecar import RunInfo

    RunInfo("foily", cards=9, generated="2026-11-15", paper="holo").write(tmp_path)
    r = runner.invoke(app, ["redo", "Sol Ring", "--run", str(tmp_path)])
    assert r.exit_code == 1 and "foily is a foil sheet" in r.output
