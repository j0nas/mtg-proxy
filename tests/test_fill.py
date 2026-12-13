"""make --fill: cards from another deck on the empty slots of each PDF's last page."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from typer.testing import CliRunner

from conftest import needs_engine
from mtgproxy import build, decks, engine, fill, local, manifest, trim
from mtgproxy.build import BuildError, BuildOptions
from mtgproxy.cli import app
from mtgproxy.decks import FetchedDeck
from mtgproxy.fill import Card, FillDeck
from mtgproxy.manifest import DUPLEX, MAIN
from mtgproxy.sidecar import RunInfo

runner = CliRunner()


def lines_of(lines, fmt):
    """The engine's reading of ``1 Name (SET) cn`` lines, without the engine."""
    out = []
    for line in lines:
        got = local.read_line(line)
        printing = line.partition("(")[2].partition(")")
        out.append((got[0], printing[0], printing[2].strip(), got[1]) if got else None)
    return out


def two_faced(cards):
    return ["//" in c.name for c in cards]


def picked(deck, free, have=(), faces=two_faced, duplex_dfc=True, basics=False):
    cards = [Card(n) for n in deck]
    return fill.pick(FillDeck("filler", cards), free, set(have), faces, duplex_dfc=duplex_dfc, basics=basics)


# --- choosing ----------------------------------------------------------------------------------
def test_free_slots_are_the_last_pages_empty_ones_and_an_empty_sheet_has_none():
    assert fill.free_slots({MAIN: 72, DUPLEX: 4}, 9) == {MAIN: 0, DUPLEX: 5}
    assert fill.free_slots({MAIN: 10, DUPLEX: 0}, 9) == {MAIN: 8, DUPLEX: 0}  # no duplex PDF to fill


def test_each_card_goes_to_the_sheet_it_prints_on_in_deck_order():
    p = picked(["A // a", "B", "C // c", "D", "E // e"], {MAIN: 1, DUPLEX: 2})
    assert [(c.name, s) for c, s in p.cards] == [("A // a", DUPLEX), ("B", MAIN), ("C // c", DUPLEX)]
    assert p.free == {MAIN: 0, DUPLEX: 0}


def test_cards_the_deck_prints_are_left_out_however_they_are_spelled():
    have = [fill.card_key("Malakir Rebirth // Malakir Mire"), fill.card_key("Agadeem's Awakening")]
    deck = ["Agadeem's Awakening // Agadeem, the Undercrypt", "Malakir Rebirth / Malakir Mire", "Sink // x"]
    assert [c.name for c, _ in picked(deck, {MAIN: 0, DUPLEX: 5}, have).cards] == ["Sink // x"]


def test_copies_fill_and_basics_only_when_the_build_includes_them():
    deck = ["Swamp", "Sol Ring", "Sol Ring", "Snow-Covered Island"]
    assert [c.name for c, _ in picked(deck, {MAIN: 8, DUPLEX: 0}).cards] == ["Sol Ring", "Sol Ring"]
    assert len(picked(deck, {MAIN: 8, DUPLEX: 0}, basics=True).cards) == 4


def test_split_faces_spends_two_main_slots_on_a_double_faced_card():
    p = picked(["A // a", "B // b", "C"], {MAIN: 3}, duplex_dfc=False)
    assert [(c.name, s) for c, s in p.cards] == [("A // a", MAIN), ("C", MAIN)] and p.free == {MAIN: 0}


def test_a_card_scryfall_does_not_know_is_left_out_and_named():
    p = picked(["Typo", "B"], {MAIN: 2, DUPLEX: 0}, faces=lambda cs: [None, False])
    assert [c.name for c, _ in p.cards] == ["B"]
    report = fill.report(p, FillDeck("filler", []))
    assert report[0] == "fill: 1 card(s) of filler on the main sheet: B"
    assert "1 slot(s) stay empty on the main sheet" in report[1] and "single-sided" in report[1]
    assert report[2].endswith("couldn't look them up: Typo")


def test_nothing_is_looked_up_when_nothing_can_be_filled():
    def faces(_):
        raise AssertionError("looked up")

    assert picked(["A"], {MAIN: 0, DUPLEX: 0}, faces=faces).cards == []
    assert picked(["Swamp"], {MAIN: 3, DUPLEX: 0}, faces=faces).cards == []


def test_only_filler_indices_count_as_filler_images():
    assert fill.is_fill_image(Path("20001SeaGateRestoration1.png"))
    for name in ("2SolRing1.png", "10000Zombie_token1.png", "21996WorldChampion1.png", "test_01.png"):
        assert not fill.is_fill_image(Path(name))


# --- the filler deck -----------------------------------------------------------------------------
def test_the_deck_is_a_file_or_a_url(tmp_path, monkeypatch):
    f = tmp_path / "staples.txt"
    f.write_text("2 Sol Ring (CMM) 464\n\n1 Counterspell\n")
    deck = fill.read_deck(str(f), "mtga", "main", lines_of)
    assert deck == FillDeck(
        "staples", [Card("Sol Ring", "cmm", "464"), Card("Sol Ring", "cmm", "464"), Card("Counterspell")]
    )
    assert deck.cards[0].line == "1 Sol Ring (CMM) 464"
    fetched = FetchedDeck("moxfield", "Staple MDFCs", {"main": ["1 Sink // x (MH3) 241"]})
    monkeypatch.setattr(fill, "fetch_deck", lambda ref, board: fetched)
    deck = fill.read_deck("https://moxfield.com/decks/abc", "archidekt", "main", lines_of)
    assert deck == FillDeck("staple-mdfcs", [Card("Sink // x", "mh3", "241")])


def test_a_bad_filler_deck_says_why(tmp_path):
    f = tmp_path / "empty.txt"
    f.write_text("\n")
    for ref, fmt, why in (
        ("nope.txt", "mtga", "not found: nope.txt"),
        (str(f), "scryfall_json", "works with the mtga"),
        (str(f), "mtga", "no cards in it"),
    ):
        with pytest.raises(fill.FillError, match=why):
            fill.read_deck(ref, fmt, "main", lines_of)


def test_faces_are_looked_up_75_a_request_by_printing_or_front_name(monkeypatch):
    asked = []

    def fetch_json(url, timeout=30, body=None):
        asked.append(body["identifiers"])
        data = []
        for i in body["identifiers"]:
            if i.get("name") == "Typo":
                continue
            name = {"name": "Fell the Profane // Fell Mire"} if "name" in i else {"name": "X"}
            layout = "modal_dfc" if "name" in i else "normal"
            data.append({**name, "set": i.get("set", "mh3"), "collector_number": i.get("collector_number", "244"),
                         "layout": layout})  # fmt: skip
        return {"data": data}

    monkeypatch.setattr(decks, "fetch_json", fetch_json)
    cards = [("Fell the Profane // Fell Mire", "", ""), ("Typo", "", "")]
    cards += [("X", "CMM", str(n)) for n in range(80)]
    assert decks.are_double_sided(cards) == [True, None] + [False] * 80
    assert [len(a) for a in asked] == [75, 7]
    assert asked[0][0] == {"name": "Fell the Profane"}  # the collection API knows the front face only
    assert asked[0][2] == {"set": "cmm", "collector_number": "0"}

    def down(*a, **kw):
        raise OSError("offline")

    monkeypatch.setattr(decks, "fetch_json", down)
    assert decks.are_double_sided(cards[:2]) == [None, None]


# --- the build -----------------------------------------------------------------------------------
@pytest.fixture
def engine_stub(tmp_path, monkeypatch):
    """game/ in tmp_path, a fetch that writes images named as the engine does, a PDF step stood in."""
    game = tmp_path / "game"
    for name in ("FRONT", "BACK", "DOUBLE_SIDED", "OUTPUT"):
        (game / name.lower()).mkdir(parents=True)
        monkeypatch.setattr(engine, name, game / name.lower())
    front, ds = game / "front", game / "double_sided"
    monkeypatch.setattr(manifest, "STATE_FILE", game / ".manifest.json")
    monkeypatch.setattr(trim, "STATE_FILE", game / ".trimmed.json")
    monkeypatch.setattr(
        engine, "clean_images", lambda: [f.unlink() for d in (front, ds) for f in d.iterdir()]
    )
    monkeypatch.setattr(build, "duplex_offset_args", lambda: [])

    def fetch_card_art(
        index, quantity, clean_card_name, card_set, card_collector_number, layout, card_name=None, card_json=None
    ):  # fmt: skip
        for n in range(1, quantity + 1):
            (front / f"{index}{clean_card_name}{n}.png").write_bytes(b"front")
            if layout == "modal_dfc":
                (ds / f"{index}{clean_card_name}{n}.png").write_bytes(b"back")

    def fetch_card(index, quantity, card_set, cn, name):
        layout = "modal_dfc" if "//" in name else "normal"
        if name != "Gone":
            scry.fetch_card_art(index, quantity, local.clean(name), card_set, cn, layout, card_name=name)

    scry = SimpleNamespace(fetch_card=fetch_card, fetch_card_art=fetch_card_art)
    fetches = []

    def fetch_cards(deck_path, fmt, args):
        fetches.append((Path(deck_path).read_text(), args))
        cards = [c for c in lines_of(Path(deck_path).read_text().splitlines(), fmt) if c]
        for k, (name, set_code, cn, qty) in enumerate(cards, 1):
            scry.fetch_card(k, qty, set_code, cn, name)

    def create_pdf(args):
        out = (
            args[args.index("--output_path") + 1] if "--output_path" in args else game / "output" / "game.pdf"
        )
        Path(out).write_bytes(b"%PDF-1.4\n")

    monkeypatch.setattr(engine, "scryfall_module", lambda: scry)
    monkeypatch.setattr(build.printings, "install", lambda *a, **kw: None)
    monkeypatch.setattr(engine, "fetch_cards", fetch_cards)
    monkeypatch.setattr(engine, "read_deck_lines", lines_of)
    monkeypatch.setattr(engine, "create_pdf", create_pdf)
    monkeypatch.setattr(build, "are_double_sided", lambda cards: ["//" in n for n, _, _ in cards])
    return SimpleNamespace(fetches=fetches, front=front, ds=ds)


def _decks(tmp_path, deck: list[str], filler: list[str]) -> tuple[str, str]:
    d, f = tmp_path / "deck.txt", tmp_path / "filler.txt"
    d.write_text("".join(f"1 {n}\n" for n in deck))
    f.write_text("".join(f"1 {n}\n" for n in filler))
    return str(d), str(f)


def _cards(out: Path, sheet: str) -> list[str]:
    return [c["name"] for c in RunInfo.read(out / "run.json").sheets[sheet]["cards"]]


SINGLES = [f"Card {c}" for c in "ABCDEFGH"]  # one slot free on the main sheet
DFCS = ["Agadeem // Crypt", "Fell // Mire", "Malakir // Mire", "Sephiroth // Angel"]


@needs_engine
def test_the_last_pages_fill_up_and_the_decks_own_cards_keep_their_slots(tmp_path, engine_stub, capsys):
    filler = ["Agadeem // Crypt", "Bala // Ged", "Card A", "Extra One", "Extra Two", "Malakir // Mire"]
    filler += ["Sea // Gate", "Shatter // Skull", "Sink // Springs", "Valakut // Forge", "Witch // Meadow"]
    deck, fill_deck = _decks(tmp_path, SINGLES + DFCS, filler)
    plain = build.run_build(BuildOptions(deck=deck, out_parent=tmp_path, use_cache=False))
    before = _cards(plain.out, MAIN), _cards(plain.out, DUPLEX)
    r = build.run_build(
        BuildOptions(deck=deck, out_parent=tmp_path, use_cache=False, fill=fill_deck, token_copies=2)
    )
    main, duplex = _cards(r.out, MAIN), _cards(r.out, DUPLEX)
    assert main == [*before[0], "Extra One"]
    assert duplex == [*before[1], "Bala // Ged", "Sea // Gate", "Shatter // Skull", "Sink // Springs", "Valakut // Forge"]  # fmt: skip
    assert (len(main), len(duplex), r.cards, r.filled, r.dfc_count) == (9, 9, 18, 6, 9)
    assert RunInfo.read(r.out / "run.json").options["fill"] == fill_deck
    # The filler's fetch asks for its own cards only, and for no tokens.
    text, args = engine_stub.fetches[-1]
    assert text.count("\n") == 6 and "Agadeem" not in text and "--tokens" not in args
    out = capsys.readouterr().out
    assert "fill: 5 card(s) of filler on the duplex sheet: Bala, Sea, Shatter, Sink, Valakut" in out
    assert "stay empty" not in out


@needs_engine
def test_full_sheets_and_a_missing_duplex_sheet_get_nothing(tmp_path, engine_stub, capsys):
    deck, fill_deck = _decks(tmp_path, [*SINGLES, "Card I"], ["Sea // Gate", "Extra"])
    r = build.run_build(BuildOptions(deck=deck, out_parent=tmp_path, use_cache=False, fill=fill_deck))
    assert (r.filled, r.cards, r.duplex_pdf, len(engine_stub.fetches)) == (0, 9, None, 1)
    assert "every sheet is full already" in capsys.readouterr().out


@needs_engine
def test_a_short_filler_says_how_many_slots_stay_empty(tmp_path, engine_stub, capsys):
    deck, fill_deck = _decks(tmp_path, DFCS, ["Sea // Gate", "Gone // Missing", "Extra"])
    r = build.run_build(BuildOptions(deck=deck, out_parent=tmp_path, use_cache=False, fill=fill_deck))
    assert r.filled == 2 and "3 slot(s) stay empty on the duplex sheet" in capsys.readouterr().out
    deck, fill_deck = _decks(tmp_path, SINGLES, ["Gone"])  # its fetch writes no image
    r = build.run_build(BuildOptions(deck=deck, out_parent=tmp_path, use_cache=False, fill=fill_deck))
    assert r.filled == 0 and "1 fill card(s) could not be fetched" in capsys.readouterr().err


@needs_engine
def test_skip_fetch_replaces_the_last_runs_filler_and_trims_reach_it(tmp_path, engine_stub, monkeypatch):
    deck, first = _decks(tmp_path, DFCS, ["Sea // Gate"])
    build.run_build(BuildOptions(deck=deck, out_parent=tmp_path, use_cache=False, fill=first))
    second = tmp_path / "second.txt"
    second.write_text("1 Sink // Springs\n")
    trimmed = []
    monkeypatch.setattr(trim, "apply_trims", lambda specs, own: trimmed.extend(p.name for p in engine_stub.front.iterdir()) or (["x"], []))  # fmt: skip
    r = build.run_build(
        BuildOptions(
            deck=deck, out_parent=tmp_path, use_cache=False, skip_fetch=True, fill=str(second),
            trims=[trim.TrimSpec("all")],
        )
    )  # fmt: skip
    assert _cards(r.out, DUPLEX) == [*DFCS, "Sink // Springs"]
    assert "20001SinkSprings1.png" in trimmed


@needs_engine
def test_split_faces_fills_the_main_sheet_with_both_faces(tmp_path, engine_stub):
    deck, fill_deck = _decks(tmp_path, SINGLES[:6], ["Sea // Gate", "Sink // Springs", "Extra"])
    r = build.run_build(
        BuildOptions(deck=deck, out_parent=tmp_path, use_cache=False, fill=fill_deck, duplex_dfc=False)
    )
    assert _cards(r.out, MAIN)[6:] == ["Sea // Gate", "Sea // Gate", "Extra"] and r.duplex_pdf is None


@needs_engine
def test_a_filler_that_would_start_a_page_stops_before_the_old_pdf_is_touched(
    tmp_path, engine_stub, monkeypatch
):
    deck, fill_deck = _decks(tmp_path, SINGLES + DFCS[:1], ["Extra", "Odd // One"])
    old = build.run_build(BuildOptions(deck=deck, out_parent=tmp_path, use_cache=False))
    # Scryfall's lookup says single-sided where the engine fetches two faces, and the other way round.
    monkeypatch.setattr(build, "are_double_sided", lambda cards: ["//" not in n for n, _, _ in cards])
    _, fill_deck = _decks(tmp_path, SINGLES + DFCS[:1], ["Extra", "Extra Two"])
    with pytest.raises(BuildError, match=r"1 card\(s\) too many on the main sheet; nothing was built"):
        build.run_build(BuildOptions(deck=deck, out_parent=tmp_path, use_cache=False, fill=fill_deck))
    assert old.pdf.is_file() and old.duplex_pdf.is_file()


def test_fill_refuses_what_it_contradicts():
    with pytest.raises(BuildError, match="--fill cannot be combined with --test"):
        build.run_build(BuildOptions(test_mode=True, fill="x.txt"))
    with pytest.raises(BuildError, match="give one of them"):
        build.run_build(BuildOptions(deck="x.txt", fill="y.txt", defer_partial=True))


@needs_engine
def test_cli_make_fill_dry_run_and_errors(tmp_path):
    deck, fill_deck = _decks(tmp_path, SINGLES, ["Sol Ring", "Counterspell"])
    out = tmp_path / "out"
    out.mkdir()
    r = runner.invoke(app, ["make", deck, "-o", str(out), "--fill", fill_deck, "--dry-run"])
    assert r.exit_code == 0 and "fill: each PDF's last page from filler (2 card(s))" in r.output, r.output
    r = runner.invoke(app, ["make", deck, "-o", str(out), "--fill", "nope.txt", "--dry-run"])
    assert r.exit_code == 1 and "--fill decklist not found: nope.txt" in r.output
