"""`mtg-proxy duplex` (combine.py): one duplex run from several runs' double-faced cards. Which runs
can go in, what each card carries over, and the command around it; the build itself is stood in."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from pypdf import PdfWriter
from typer.testing import CliRunner

from conftest import needs_engine
from mtgproxy import build, combine
from mtgproxy.cli import app
from mtgproxy.manifest import DUPLEX, MAIN, Sheet, SlotCard
from mtgproxy.sidecar import RunInfo

runner = CliRunner()


def _dfc(name, set_="znr", cn="1", image=""):
    return SlotCard(f"1{name}1.png", name, set_, cn, dfc=True, image=image)


def make_run(parent: Path, name: str, cards=(), *, when=0, pdf=True, **kw) -> Path:
    """A run folder with a duplex sheet of ``cards`` (and its PDF unless ``pdf`` is False), built
    ``when`` seconds after the others."""
    folder = parent / name
    folder.mkdir(parents=True)
    sheets = {MAIN: Sheet(MAIN, f"{name}.pdf", 9, [SlotCard("1A1.png", "Sol Ring", "cmm", "464")]).as_dict()}
    if cards:
        sheets[DUPLEX] = Sheet(DUPLEX, f"{name}-duplex.pdf", 9, list(cards)).as_dict()
    duplex = f"{name}-duplex.pdf" if cards else None
    if duplex and pdf:
        w = PdfWriter()
        w.add_blank_page(842, 595)
        w.write(folder / duplex)
        os.utime(folder / duplex, (1_000_000 + when, 1_000_000 + when))
    info = RunInfo(
        name, cards=1 + len(cards), generated="2026-12-01", pdf=f"{name}.pdf", duplex_pdf=duplex,
        dfc_count=len(cards), sheets=sheets, **kw,
    )  # fmt: skip
    return info.write(folder)


@pytest.fixture
def runs(tmp_path) -> Path:
    """Three runs with a duplex sheet (oldest a, newest c), and runs that can't go in."""
    make_run(tmp_path, "a", [_dfc("Agadeem")], when=1)
    make_run(tmp_path, "b", [_dfc("Sejiri"), _dfc("Witch")], when=2, trims={"all": 0.3})
    make_run(tmp_path, "c", [_dfc("Etali", "mom", "137")], when=3)
    make_run(tmp_path, "no-dfcs", [], when=4)
    make_run(tmp_path, "pdf-gone", [_dfc("Delver")], when=5, pdf=False)
    make_run(tmp_path, "test-sheet", [_dfc("Gauge")], when=6)
    make_run(
        tmp_path, "duplex-2026-12-01", [_dfc("Agadeem")], when=7,
        drawn_from=[{"run": "a", "pdf": "a-duplex.pdf", "cards": 1}],
    )  # fmt: skip
    return tmp_path


def test_candidates_are_runs_with_a_duplex_sheet_newest_first(runs):
    """Test sheets, runs without double-faced cards or their PDF, and combined runs stay out."""
    assert [s.name for s in combine.candidates(runs)] == ["c", "b", "a"]
    assert combine.covered(runs) == {"a": "duplex-2026-12-01"}
    lines = [combine.describe(s, combine.covered(runs)) for s in combine.candidates(runs)]
    assert lines == [
        "c: 1 double-faced card, built 2026-12-01",
        "b: 2 double-faced cards, built 2026-12-01",
        "a: 1 double-faced card, built 2026-12-01 (already in duplex-2026-12-01)",
    ]


def test_select_takes_the_newest_and_named_runs_once_each_oldest_first(runs):
    assert [s.name for s in combine.select(runs, [], 2)] == ["b", "c"]
    assert [s.name for s in combine.select(runs, ["c", "a"], None)] == ["a", "c"]
    assert [s.name for s in combine.select(runs, ["b", str(runs / "a")], 2)] == ["a", "b", "c"]
    for names, last, why in [
        ([], 1, "give two runs or more"),
        (["c", "c"], None, "give two runs or more"),
        (["c", "nope"], None, "no run 'nope' in"),
        (["c", "no-dfcs"], None, "no-dfcs has no duplex sheet"),
        (["c", "pdf-gone"], None, "pdf-gone's duplex PDF is gone"),
        (["c", "duplex-2026-12-01"], None, "duplex-2026-12-01 is a combined duplex run itself"),
        (["c", "test-sheet"], None, "test-sheet is the test sheet"),
    ]:
        with pytest.raises(combine.CombineError, match=why):
            combine.select(runs, names, last)


def test_a_run_from_before_manifests_says_to_rebuild_it(tmp_path):
    sidecar = make_run(tmp_path, "old", [_dfc("Agadeem")])
    info = RunInfo.read(sidecar)
    info.sheets = {}
    info.write(sidecar.parent)
    with pytest.raises(combine.CombineError, match=r"old.s run\.json lists no cards for its duplex sheet"):
        combine.read(sidecar)


def test_each_card_keeps_its_printing_trim_and_alter_image(tmp_path):
    alter = _dfc("Athreos, God of Passage", "jou", "146", image="/cards/athreos.png")
    cards = [_dfc("Agadeem", "znr", "90"), alter] + [_dfc(f"Card {i}", "sld", str(i)) for i in range(9)]
    s = combine.read(make_run(tmp_path, "deck", cards, trims={"Agadeem": 0.5, "all": 0.3}))
    entries = s.entries()
    assert [(e.card, e.ref, e.trim, e.dfc) for e in entries[:2]] == [
        ("Agadeem (ZNR) 90", "d1.1", 0.5, True),
        ("Athreos, God of Passage (JOU) 146", "d1.2", None, True),  # `all` leaves a local image alone
    ]
    assert entries[1].image == "/cards/athreos.png" and entries[0].deck == "deck"
    assert entries[-1].ref == "d2.2" and entries[-1].trim == 0.3
    assert s.record() == {"run": "deck", "pdf": "deck-duplex.pdf", "cards": 11}


def test_art_options_carry_over_only_for_cards_without_a_printing(tmp_path):
    pinned = combine.read(make_run(tmp_path, "pinned", [_dfc("A")], options={"fancy_art": True}))
    plain = combine.read(make_run(tmp_path, "plain", [_dfc("B")], options={"fancy_art": False}))
    bare = combine.read(make_run(tmp_path, "bare", [_dfc("C", "", "")], options={"fancy_art": False}))
    old = combine.read(make_run(tmp_path, "old", [_dfc("D", "", "")]))  # before run.json said: fancy art on
    assert combine.options([pinned, plain]) == (
        {"fancy_art": False, "alt_names": False, "fetch_args": []},
        [],
    )
    assert combine.options([pinned, bare])[0]["fancy_art"] is False
    picked, notes = combine.options([bare, old])
    assert picked["fancy_art"] is True
    assert notes == [
        "the runs that name no printing for some of their cards differ on fancy art: those cards are built with it"
    ]
    ja = combine.read(make_run(tmp_path, "ja", [_dfc("E")], options={"fetch_args": ["--prefer_lang", "ja"]}))
    ja2 = combine.read(
        make_run(tmp_path, "ja2", [_dfc("F")], options={"fetch_args": ["--prefer_lang", "ja"]})
    )
    assert combine.options([ja, ja2])[0]["fetch_args"] == ["--prefer_lang", "ja"]
    picked, notes = combine.options([ja, pinned])
    assert (
        picked["fetch_args"] == [] and "different extra fetch arguments (none; --prefer_lang ja)" in notes[0]
    )


# --- the command ------------------------------------------------------------------------------
@pytest.fixture
def built(monkeypatch):
    """build.run_build stands in: records the options and the decklist it was given."""
    seen = []

    def run_build(opts):
        seen.append((opts, Path(opts.deck).read_text()))
        out = opts.out_parent / Path(opts.deck).stem
        return build.BuildResult(out.name, out, None, out / f"{out.name}-duplex.pdf", 4, 4)

    monkeypatch.setattr(build, "run_build", run_build)
    return seen


def test_bare_duplex_lists_the_runs_it_can_put_together(runs, monkeypatch, built):
    monkeypatch.chdir(runs)
    r = runner.invoke(app, ["duplex"])
    assert r.exit_code == 0, r.output
    assert r.output.splitlines()[1:4] == [
        "  c: 1 double-faced card, built 2026-12-01",
        "  b: 2 double-faced cards, built 2026-12-01",
        "  a: 1 double-faced card, built 2026-12-01 (already in duplex-2026-12-01)",
    ]
    assert built == []


def test_duplex_last_builds_one_run_and_names_the_pdfs_it_replaces(
    runs, monkeypatch, built, tmp_path_factory
):
    monkeypatch.chdir(runs)
    out = tmp_path_factory.mktemp("out")
    r = runner.invoke(app, ["duplex", "--last", "3", "-o", str(out)])
    assert r.exit_code == 0, r.output
    ((opts, deck),) = built
    assert (
        deck == "1 Agadeem (ZNR) 1\n1 Sejiri (ZNR) 1\n1 Witch (ZNR) 1\n1 Etali (MOM) 137\n"
    )  # oldest run first
    assert opts.out_parent == out.resolve() and Path(opts.deck).parent.name.startswith("duplex-")
    assert opts.duplex_dfc and opts.include_basics and not opts.fancy_art
    assert {(t.name, t.mm) for t in opts.trims} == {("Sejiri", 0.3), ("Witch", 0.3)}  # b's --trim all
    assert [d["run"] for d in opts.drawn_from] == ["a", "b", "c"]
    assert "4 double-faced card(s) of 3 runs" in r.output
    assert "Replaces: these 3 duplex PDFs; print this run's instead of them:" in r.output
    assert "b/b-duplex.pdf (2 cards)" in r.output and "c/c-duplex.pdf (1 card)" in r.output

    r = runner.invoke(app, ["duplex", "a", "c", "-n"])
    assert r.exit_code == 0 and len(built) == 1
    assert "  a (a-duplex.pdf):\n    d1.1   Agadeem (ZNR) 1\n" in r.output
    r = runner.invoke(app, ["duplex", "c"])
    assert r.exit_code == 1 and "give two runs or more" in r.output


def test_duplex_carries_an_alter_and_its_image_into_the_run(tmp_path, monkeypatch, built):
    image = tmp_path / "art" / "athreos.png"
    image.parent.mkdir()
    image.write_bytes(b"alter")
    proxies = tmp_path / "proxies"
    make_run(proxies, "x", [_dfc("Athreos, God of Passage", "jou", "146", image=str(image))], when=1)
    make_run(proxies, "y", [_dfc("Etali", "mom", "137")], when=2)
    monkeypatch.chdir(proxies)
    r = runner.invoke(app, ["duplex", "--last", "2", "-o", str(proxies), "--name", "both"])
    assert r.exit_code == 0, r.output
    ((opts, _),) = built
    assert opts.images == proxies.resolve() / "both" / "images" and opts.real_backs == [
        "Athreos, God of Passage"
    ]
    assert (opts.images / "athreos-god-of-passage.png").read_bytes() == b"alter"
    image.unlink()
    r = runner.invoke(app, ["duplex", "--last", "2", "-o", str(proxies), "--name", "again"])
    assert r.exit_code == 1 and "local image missing" in r.output and "leave its run out" in r.output


@needs_engine
def test_a_combined_run_is_a_run_of_its_own_that_names_its_sources(tmp_path, monkeypatch, game):
    """Through the real build (the engine's fetch and PDF steps stood in): one duplex PDF and no main
    one, run.json and CUT-NOTES name the runs it drew from, and it is no candidate itself."""
    from dataclasses import replace

    from mtgproxy import cutmenu, engine
    from mtgproxy.paths import NOTES_NAME

    proxies = tmp_path / "proxies"
    make_run(proxies, "a", [_dfc("Agadeem", "znr", "90")], when=1)
    make_run(proxies, "b", [_dfc("Etali", "mom", "137")], when=2)
    for f in ("1Agadeem1.png", "2Etali1.png"):  # what the fetch of the run's decklist leaves
        (engine.FRONT / f).write_bytes(b"x")
        (engine.DOUBLE_SIDED / f).write_bytes(b"back")
    real = build.run_build
    monkeypatch.setattr(build, "run_build", lambda opts: real(replace(opts, skip_fetch=True)))
    monkeypatch.chdir(proxies)
    r = runner.invoke(app, ["duplex", "a", "b", "--name", "both"])
    assert r.exit_code == 0, r.output
    assert len(game) == 1 and "--only_fronts" not in game[0]  # the duplex sheet alone
    info = RunInfo.read(proxies / "both" / "run.json")
    assert (info.pdf, info.duplex_pdf, info.cards, info.dfc_count) == (None, "both-duplex.pdf", 2, 2)
    assert info.drawn_from == [
        {"run": "a", "pdf": "a-duplex.pdf", "cards": 1},
        {"run": "b", "pdf": "b-duplex.pdf", "cards": 1},
    ]
    assert (proxies / "both" / "both.txt").read_text() == "1 Agadeem (ZNR) 90\n1 Etali (MOM) 137\n"
    text = (proxies / "both" / NOTES_NAME).read_text()
    assert "This run reprints the double-faced cards of a (a-duplex.pdf), b (b-duplex.pdf)" in text
    assert (
        "2. **both-duplex.pdf** holds the 2 double-sided card image(s)" in text and "Fronts only" not in text
    )
    assert [s.name for s in combine.candidates(proxies)] == ["b", "a"]
    assert combine.covered(proxies) == {"a": "both", "b": "both"}
    assert cutmenu.describe(proxies / "both" / "run.json") == "both: 2 cards"
