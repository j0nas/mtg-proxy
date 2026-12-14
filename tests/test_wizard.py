"""The wizard a bare `mtg-proxy` starts: its chain (make, print, cut), its prompts and its cancels.

Questions are scripted through monkeypatched questionary; nothing is printed, cut or fetched."""

import inspect
import os

import pytest
import typer
from pypdf import PdfWriter
from typer.testing import CliRunner

from mtgproxy import build, cli, cutmenu, cutting, deckbox, ontask, printing, wizard
from mtgproxy.cameo import geometry
from mtgproxy.sidecar import RunInfo

CANCEL = object()  # Ctrl-C at a question


class Asked(list):
    def messages(self):
        return [m for _, m, _ in self]


def script(monkeypatch, *answers) -> Asked:
    """Answer the wizard's questions in order; records (kind, message, titles). CANCEL is Ctrl-C."""
    asked, replies = Asked(), iter(answers)

    def question(kind):
        def make(message, choices=None, **kw):
            asked.append((kind, message, [c.title for c in choices or []]))

            class Q:
                def ask(self):
                    a = next(replies)
                    return None if a is CANCEL else a

                def unsafe_ask(self):
                    a = next(replies)
                    if a is CANCEL:
                        raise KeyboardInterrupt
                    return a

            return Q()

        return make

    for kind in ("select", "checkbox", "text", "confirm"):
        monkeypatch.setattr(wizard.questionary, kind, question(kind))
    monkeypatch.setattr(cli, "_at_terminal", lambda: True)
    return asked


def _pdf(path, pages=1):
    w = PdfWriter()
    for _ in range(pages):
        w.add_blank_page(842, 595)  # A4 landscape, as the engine saves a sheet
    w.write(path)


def make_run(parent, name="mydeck", duplex=False, pages=1, paper=None):
    folder = parent / name
    folder.mkdir(parents=True)
    _pdf(folder / f"{name}.pdf", pages)
    if duplex:
        _pdf(folder / f"{name}-duplex.pdf")
    info = RunInfo(
        name,
        cards=9,
        generated="2026-10-01",
        proof_targets=True,
        pdf=f"{name}.pdf",
        duplex_pdf=f"{name}-duplex.pdf" if duplex else None,
        paper=paper,
    )
    return info.write(folder)


@pytest.fixture
def printed(monkeypatch):
    sent = []
    monkeypatch.setattr(printing, "print_pdf", lambda pdf, kind="glossy", **kw: sent.append((pdf.name, kind)))
    return sent


@pytest.fixture
def cuts(monkeypatch):
    jobs = []

    def flow(**kw):
        jobs.append(kw)
        raise typer.Exit(0)

    monkeypatch.setattr(cli, "cut_flow", flow)
    return jobs


@pytest.fixture
def built(monkeypatch, proxies_root):
    """build.run_build stands in: writes a run folder, records the options it was given."""
    seen = []

    def run_build(opts):
        seen.append(opts)
        name = build.TEST_SHEET_NAME if opts.test_mode else "newdeck"
        sidecar = make_run(proxies_root, name, pages=2, paper=opts.paper)
        return build.BuildResult(name, sidecar.parent, sidecar.parent / f"{name}.pdf", None, 0, 9)

    monkeypatch.setattr(build, "run_build", run_build)
    return seen


def start():
    wizard.run()


# --- chain -------------------------------------------------------------------------------------
def test_make_flows_into_print_and_cut_with_the_run_carried_along(
    monkeypatch, built, printed, cuts, proxies_root
):
    asked = script(
        monkeypatch,
        "make", ["main", "basics", "fancy"], "https://moxfield.com/decks/abc",  # make
        True,  # print now?
        True,  # confirm the queue
        True,  # cut now?
        "laminate",  # the cut menu (cut_flow is stubbed, so the job ends there)
        "quit",
    )  # fmt: skip
    start()
    opts = built[0]
    assert (opts.deck, opts.include_basics, opts.fancy_art, opts.test_mode) == (
        "https://moxfield.com/decks/abc", True, True, False,
    )  # fmt: skip
    # No card backs to tick (2026-11-15, docs/lessons.md), and the print question says how much prints.
    options = next(titles for kind, _, titles in asked if kind == "checkbox")
    assert options and not any("back" in t.lower() for t in options)
    assert (
        "Print newdeck.pdf (2 pages) on the glossy queue ('Glossy photo paper proxies')?" in asked.messages()
    )
    assert printed == [("newdeck.pdf", "glossy")]
    assert len(cuts) == 1
    assert (cuts[0]["no_run"], cuts[0]["preset"]) == (True, "laminate")  # the cut goes by the paper
    assert "Print it now?" in asked.messages() and "Cut it now?" in asked.messages()
    # the cut menu's first line is the paper this run was printed on
    cut_q = next(t for k, m, t in asked if m == "Cut:")
    assert cut_q[0] == "Cut a laminated 3x3 · Bluetooth"


def test_skipping_print_still_offers_the_cut(monkeypatch, built, printed, cuts):
    script(monkeypatch, "make", ["main"], "decks/x.txt", False, True, "laminate", "quit")
    start()
    assert printed == [] and len(cuts) == 1


def test_skipping_both_goes_back_to_the_menu(monkeypatch, built, printed, cuts):
    asked = script(monkeypatch, "make", ["main"], "decks/x.txt", False, False, "quit")
    start()
    assert printed == [] and cuts == []
    assert asked.messages().count("mtg-proxy:") == 2


def test_declining_the_queue_sends_nothing_but_offers_the_cut(monkeypatch, built, printed, cuts):
    asked = script(monkeypatch, "make", ["main"], "decks/x.txt", True, False, False, "quit")
    start()
    assert printed == [] and cuts == [] and "Cut it now?" in asked.messages()


def test_a_failed_print_is_not_retried_and_does_not_offer_the_cut(monkeypatch, built, cuts, capsys):
    calls = []

    def boom(pdf, kind="glossy", **kw):
        calls.append(pdf)
        raise printing.PrintError("cannot reach the PC")

    monkeypatch.setattr(printing, "print_pdf", boom)
    asked = script(monkeypatch, "make", ["main"], "decks/x.txt", True, True, "quit")
    start()
    assert len(calls) == 1 and "Cut it now?" not in asked.messages()
    assert "cannot reach the PC" in capsys.readouterr().err


def test_a_deck_path_is_expanded_and_a_url_kept(monkeypatch, built, printed):
    script(monkeypatch, "make", ["main"], "~/decks/x.txt", False, False, "quit")
    start()
    assert built[0].deck.endswith("/decks/x.txt") and not built[0].deck.startswith("~")


def test_the_fill_box_asks_for_the_filler_deck(monkeypatch, built, printed):
    script(
        monkeypatch,
        "make",
        ["main", "fill"],
        "decks/x.txt",
        "https://moxfield.com/decks/abc",
        False,
        False,
        "quit",
    )
    start()
    assert (built[0].deck, built[0].fill) == ("decks/x.txt", "https://moxfield.com/decks/abc")


@pytest.mark.parametrize(
    ("ticked", "boards"),
    [
        (["main"], ["main"]),
        (["main", "side"], ["main", "side"]),
        (["main", "considering", "basics"], ["main", "considering"]),
        (["side"], ["side"]),
        (["considering"], ["considering"]),
        (["side", "considering"], ["side", "considering"]),
    ],
)
def test_the_board_boxes_pick_any_mix_of_main_sideboard_and_considering(
    monkeypatch, built, printed, ticked, boards
):
    asked = script(monkeypatch, "make", ticked, "https://moxfield.com/decks/abc", False, False, "quit")
    start()
    assert built[0].boards == boards
    options = next(titles for kind, _, titles in asked if kind == "checkbox")
    assert {"the main deck", "the sideboard (Moxfield and Archidekt decks)"} <= set(options)
    assert "the considering cards (Moxfield and Archidekt decks)" in options


def test_the_main_deck_box_starts_ticked_and_a_deck_needs_some_board(monkeypatch):
    seen = {}

    def checkbox(message, choices, **kw):
        seen.update(ticked={c.value: c.checked for c in choices}, validate=kw["validate"])
        raise KeyboardInterrupt

    monkeypatch.setattr(wizard.questionary, "checkbox", checkbox)
    with pytest.raises(KeyboardInterrupt):
        wizard.make()
    assert [v for v, on in seen["ticked"].items() if on] == ["main"]
    ok = seen["validate"]
    assert ok(["main"]) is True and ok(["side"]) is True and ok(["test"]) is True
    assert "tick the main deck" in ok(["basics", "fancy"])


def test_the_test_sheet_asks_for_no_deck_and_prints_on_plain(monkeypatch, built, printed, cuts):
    asked = script(monkeypatch, "make", ["test"], True, True, False, "quit")
    start()
    assert built[0].test_mode and built[0].deck is None
    assert "text" not in [k for k, _, _ in asked]
    assert printed == [("test-sheet.pdf", "plain")]


def test_the_foil_box_builds_a_foil_run_that_prints_on_the_holo_queue_and_cuts_as_foil(
    monkeypatch, built, printed, cuts, proxies_root
):
    asked = script(monkeypatch, "make", ["main", "foil"], "decks/x.txt", True, True, True, "foil", "quit")
    start()
    opts = built[0]
    assert opts.foil and not opts.duplex_dfc and opts.paper == "holo"  # each face its own sticker
    assert (
        "Print newdeck.pdf (2 pages) on the holo queue ('Holographic sticker proxies')?" in asked.messages()
    )
    assert printed == [("newdeck.pdf", "holo")]
    cut_q = next(t for k, m, t in asked if m == "Cut:")
    assert cut_q[:2] == ["Cut a foil 3x3 · Bluetooth", "Cut a laminated 3x3 · Bluetooth"]
    assert cuts[0]["preset"] == "foil"


def test_a_build_that_fails_says_so_and_returns_to_the_menu(monkeypatch, capsys):
    def boom(opts):
        raise build.BuildError("no decklist given")

    monkeypatch.setattr(build, "run_build", boom)
    asked = script(monkeypatch, "make", ["main"], "decks/x.txt", "quit")
    start()
    assert "no decklist given" in capsys.readouterr().err
    assert asked.messages().count("mtg-proxy:") == 2


# --- print -------------------------------------------------------------------------------------
def test_print_picks_a_run_newest_first_and_sends_it_once_on_glossy(monkeypatch, proxies_root, printed, cuts):
    old = make_run(proxies_root, "old")
    new = make_run(proxies_root, "new")
    os.utime(old, (1, 1))
    asked = script(monkeypatch, "print", str(new), True, False, "quit")
    start()
    assert asked[1][2] == ["new: 9 cards", "old: 9 cards"]
    assert printed == [("new.pdf", "glossy")] and cuts == []
    assert "Print new.pdf (1 page) on the glossy queue ('Glossy photo paper proxies')?" in asked.messages()


def test_the_duplex_choice_appears_only_when_the_run_has_one(
    monkeypatch, proxies_root, printed, cuts, capsys
):
    plain_run = make_run(proxies_root, "plainrun")
    asked = script(monkeypatch, "print", str(plain_run), True, False, "quit")
    start()
    assert "Which PDF?" not in asked.messages()

    two = make_run(proxies_root, "twosided", duplex=True)
    asked = script(
        monkeypatch, "print", str(two), str(two.parent / "twosided-duplex.pdf"), True, False, "quit"
    )
    start()
    assert asked[2][1] == "Which PDF?" and len(asked[2][2]) == 2
    assert printed[-1] == ("twosided-duplex.pdf", "glossy")
    assert "manual duplex, long-edge flip" in capsys.readouterr().out


def test_print_with_no_runs_says_so(monkeypatch, proxies_root, printed, capsys):
    script(monkeypatch, "print", "quit")
    start()
    assert printed == [] and "no runs in" in capsys.readouterr().out


# --- cut ---------------------------------------------------------------------------------------
def test_cut_from_the_menu_runs_the_chosen_job(monkeypatch, proxies_root, cuts):
    make_run(proxies_root, "mydeck")
    script(monkeypatch, "cut", "options", "dry-run", "paper", "quit")
    start()
    assert len(cuts) == 1
    k = cuts[0]
    assert (k["no_run"], k["preset"], k["dry_run"], k["proof"], k["probe"]) == (
        True,
        "paper",
        True,
        False,
        False,
    )


def test_quitting_the_cut_menu_cuts_nothing(monkeypatch, proxies_root, cuts):
    make_run(proxies_root, "mydeck")
    script(monkeypatch, "cut", "quit", "quit")
    start()
    assert cuts == []


def test_blade_settings_from_the_menu_save_more_force(monkeypatch, capsys):
    from mtgproxy import cutting

    asked = script(monkeypatch, "blade", "laminate", "force", "+1", "done", "quit")
    start()
    assert "Blade settings: more force for a dull blade" in asked[0][2]
    assert asked[1][1] == "Blade settings of which preset?"
    assert cutting.presets()["laminate"].force == 21
    assert (
        "laminate: force 21 · speed 25 · depth 5 · 3 passes  (force 21 (built-in 20)"
        in capsys.readouterr().out
    )


def test_cut_flow_defaults_are_cuts():
    """The wizard calls cut_flow on its defaults, which must be the cut command's."""
    defaults = {n: p.default for n, p in inspect.signature(cli.cut_flow).parameters.items()}
    cmd = typer.main.get_command(cli.app).commands["cut"]
    for param in cmd.params:
        if param.name in ("scan", "allow_stale"):
            continue
        assert defaults[param.name] == param.default, param.name


# --- redo, backlog, notes ---------------------------------------------------------------------
def test_redo_collects_refs_until_an_empty_line(monkeypatch, proxies_root):
    sidecar = make_run(proxies_root, "mydeck")
    seen = []
    monkeypatch.setattr(cli, "queue_redo", lambda refs, run: seen.append((refs, run)))
    script(monkeypatch, "redo", str(sidecar), "p3", "Atraxa, Praetors' Voice", "", "quit")
    start()
    assert seen == [(["p3", "Atraxa, Praetors' Voice"], sidecar)]


def test_redo_with_nothing_typed_queues_nothing(monkeypatch, proxies_root):
    sidecar = make_run(proxies_root, "mydeck")
    monkeypatch.setattr(cli, "queue_redo", lambda *a: pytest.fail("queued"))
    script(monkeypatch, "redo", str(sidecar), "", "quit")
    start()


def test_the_backlog_sheet_asks_its_options_and_flows_into_print(monkeypatch, proxies_root, printed, cuts):
    seen = []

    def build_backlog(out, **kw):
        seen.append(kw)
        sidecar = make_run(proxies_root, "backlog-2026-11-10")
        pdf = sidecar.parent / "backlog-2026-11-10.pdf"
        return build.BuildResult("backlog-2026-11-10", sidecar.parent, pdf, None, 0, 9)

    monkeypatch.setattr(cli, "_show_backlog", lambda out: None)
    monkeypatch.setattr(cli, "build_backlog", build_backlog)
    asked = script(monkeypatch, "backlog", ["full_only"], True, True, False, "quit")
    start()
    assert seen == [{"full_only": True}]
    options = next(titles for kind, _, titles in asked if kind == "checkbox")
    assert not any("back" in t.lower() for t in options)
    assert printed == [("backlog-2026-11-10.pdf", "glossy")]


def test_an_empty_backlog_returns_to_the_menu(monkeypatch, proxies_root, capsys):
    asked = script(monkeypatch, "backlog", "quit")
    start()
    assert "backlog empty" in capsys.readouterr().out
    assert asked.messages().count("mtg-proxy:") == 2


# --- duplex: several runs' double-faced cards on one sheet ------------------------------------
@pytest.fixture
def duplex_runs(proxies_root):
    """Three runs with a duplex sheet, c the newest; a is in an earlier combined run already."""
    from test_combine import _dfc
    from test_combine import make_run as make_dfc_run

    made = {n: make_dfc_run(proxies_root, n, [_dfc(f"Card {n}")], when=i) for i, n in enumerate("abc", 1)}
    make_dfc_run(
        proxies_root, "duplex-old", [_dfc("Card a")], when=0, drawn_from=[{"run": "a", "pdf": "a-duplex.pdf"}]
    )
    return made


@pytest.fixture
def combined(monkeypatch, proxies_root):
    """cli.build_duplex stands in: records the runs it was given, writes a run of one duplex PDF."""
    seen = []

    def build_duplex(sources, out):
        seen.append(([s.name for s in sources], out))
        folder = proxies_root / "duplex-new"
        folder.mkdir()
        _pdf(folder / "duplex-new-duplex.pdf")
        info = RunInfo("duplex-new", 2, "2026-12-13", proof_targets=True, duplex_pdf="duplex-new-duplex.pdf")
        info.drawn_from = [{"run": n, "pdf": f"{n}-duplex.pdf", "cards": 1} for n in seen[-1][0]]
        sidecar = info.write(folder)
        return build.BuildResult("duplex-new", folder, None, sidecar.parent / info.duplex_pdf, 2, 2)

    monkeypatch.setattr(cli, "build_duplex", build_duplex)
    return seen


def test_the_duplex_step_puts_the_ticked_runs_together_and_flows_into_print_and_cut(
    monkeypatch, duplex_runs, combined, printed, cuts, proxies_root, capsys
):
    asked = script(
        monkeypatch,
        "duplex", [str(duplex_runs["c"]), str(duplex_runs["a"])],
        True, True,  # print now? the queue
        True, "laminate",  # cut now? the cut menu
        "quit",
    )  # fmt: skip
    start()
    _, message, titles = next(q for q in asked if q[0] == "checkbox")
    assert message == "Whose double-faced cards? Space ticks, Enter builds:"
    assert titles == [
        "c: 1 double-faced card, built 2026-12-01",
        "b: 1 double-faced card, built 2026-12-01",
        "a: 1 double-faced card, built 2026-12-01 (already in duplex-old)",
    ]
    assert combined == [(["a", "c"], proxies_root)]  # oldest first
    assert "Which PDF?" not in asked.messages()  # a run of double-faced cards only
    assert printed == [("duplex-new-duplex.pdf", "glossy")]
    assert "manual duplex, long-edge flip" in capsys.readouterr().out
    assert cuts[0]["preset"] == "laminate"


def test_the_duplex_step_wants_two_runs(monkeypatch, duplex_runs, combined, capsys):
    script(monkeypatch, "duplex", [str(duplex_runs["c"])], "quit")
    start()
    assert combined == [] and "tick two runs or more" in capsys.readouterr().out


def test_the_duplex_step_with_fewer_than_two_runs_says_so(monkeypatch, proxies_root, combined, capsys):
    from test_combine import _dfc
    from test_combine import make_run as make_dfc_run

    make_dfc_run(proxies_root, "only", [_dfc("Card")])
    asked = script(monkeypatch, "duplex", "quit")
    start()
    assert combined == [] and "checkbox" not in [k for k, _, _ in asked]
    assert "1 run(s) in" in capsys.readouterr().out


def test_printing_a_duplex_pdf_a_combined_run_holds_says_so(monkeypatch, duplex_runs, printed, capsys):
    """The runs here have only their duplex PDF on disk, so the print step asks no "Which PDF?"."""
    script(monkeypatch, "print", str(duplex_runs["a"]), False, False, "quit")
    start()
    assert "duplex-old holds these double-faced cards too, with other runs'" in capsys.readouterr().out
    script(monkeypatch, "print", str(duplex_runs["b"]), False, False, "quit")
    start()
    out = capsys.readouterr().out
    assert "manual duplex" in out and "holds these double-faced cards too" not in out
    assert printed == []


def test_notes_shows_the_picked_runs(monkeypatch, proxies_root):
    sidecar = make_run(proxies_root, "mydeck")
    seen = []
    monkeypatch.setattr(cli, "_notes", lambda name, parent: seen.append((name, parent)))
    script(monkeypatch, "notes", str(sidecar), "quit")
    start()
    assert seen == [("mydeck", proxies_root)]


# --- cancelling --------------------------------------------------------------------------------
CANCEL_POINTS = {
    "top menu": [CANCEL],
    "make options": ["make", CANCEL],
    "make deck": ["make", ["main"], CANCEL],
    "print now": ["make", ["main"], "d.txt", CANCEL],
    "print run": ["print", CANCEL],
    "print confirm": ["print", "{new}", CANCEL],
    "cut now": ["make", ["main"], "d.txt", False, CANCEL],
    "cut menu": ["cut", CANCEL],
    "redo run": ["redo", CANCEL],
    "redo refs": ["redo", "{new}", CANCEL],
    "backlog options": ["backlog", CANCEL],
    "duplex runs": ["duplex", CANCEL],
    "notes run": ["notes", CANCEL],
}


@pytest.mark.parametrize("where", CANCEL_POINTS)
def test_cancelling_leaves_cleanly_and_does_nothing_more(
    where, monkeypatch, built, printed, cuts, proxies_root
):
    new = make_run(proxies_root, "existing")
    from test_combine import _dfc
    from test_combine import make_run as make_dfc_run

    for n in ("x", "y"):  # the duplex step asks only when two runs have a duplex sheet
        make_dfc_run(proxies_root, n, [_dfc("Card")])
    os.utime(new, None)  # still the newest run, which "{new}" stands for
    monkeypatch.setattr(cli, "build_duplex", lambda *a: pytest.fail("built"))
    answers = [str(new) if a == "{new}" else a for a in CANCEL_POINTS[where]]
    monkeypatch.setattr(cli, "_show_backlog", lambda out: None)
    monkeypatch.setattr(cli, "build_backlog", lambda *a, **k: pytest.fail("built"))
    monkeypatch.setattr(cli, "queue_redo", lambda *a: pytest.fail("queued"))
    monkeypatch.setattr(cli, "_notes", lambda *a: pytest.fail("shown"))
    script(monkeypatch, *answers)  # no "quit" left: running past the cancel would raise StopIteration
    start()
    assert printed == [] and cuts == []


# --- entry point -------------------------------------------------------------------------------
def test_bare_at_a_terminal_starts_the_wizard(monkeypatch):
    started = []
    monkeypatch.setattr(cli, "_at_terminal", lambda: True)
    monkeypatch.setattr(wizard, "run", lambda: started.append(True))
    result = CliRunner().invoke(cli.app, [])
    assert result.exit_code == 0 and started == [True]


def test_bare_off_a_terminal_prints_help(monkeypatch):
    monkeypatch.setattr(wizard, "run", lambda: pytest.fail("wizard off a terminal"))
    result = CliRunner().invoke(cli.app, [])
    assert result.exit_code == 2 and "Usage:" in result.output and "make" in result.output


def test_a_subcommand_does_not_start_the_wizard(monkeypatch):
    monkeypatch.setattr(cli, "_at_terminal", lambda: True)
    monkeypatch.setattr(wizard, "run", lambda: pytest.fail("wizard with a subcommand"))
    assert CliRunner().invoke(cli.app, ["doctor"]).exit_code in (0, 1)


def test_the_wizard_checks_freshness_once_at_the_start(monkeypatch):
    calls = []
    monkeypatch.setattr(cli, "_fresh", lambda allow: calls.append(allow))
    script(monkeypatch, "quit")
    start()
    assert calls == [False]


def test_the_build_summary_points_at_mtg_proxy(proxies_root, capsys):
    r = build.BuildResult("mydeck", proxies_root / "mydeck", None, None, 0, 9)
    build.print_summary(r, build.BuildOptions())
    out = capsys.readouterr().out
    assert "mtg-proxy notes mydeck" in out and "cut-proxies" not in out and "make-proxies" not in out


def test_the_cut_after_a_print_puts_that_runs_paper_first_whatever_was_made_since(
    monkeypatch, proxies_root, cuts
):
    foil = make_run(proxies_root, "shiny", paper="holo")
    later = make_run(proxies_root, "glossy")
    os.utime(foil, (1, 1))  # the glossy run is the newest
    asked = script(monkeypatch, "quit")
    assert cutmenu.ask("Bluetooth", cutmenu.sheet_preset(foil)) is None
    assert asked[0][2][0] == "Cut a foil 3x3 · Bluetooth"
    asked = script(monkeypatch, "quit")
    assert cutmenu.ask("Bluetooth") is None  # the newest run decides
    assert asked[0][2][0] == "Cut a laminated 3x3 · Bluetooth" and later.is_file()


# --- deck box ----------------------------------------------------------------------------------
@pytest.fixture
def sheet_files(tmp_path):
    from test_deckbox import BOX, WINDOW

    box, window = tmp_path / "box.svg", tmp_path / "window.svg"
    box.write_text(BOX)
    window.write_text(WINDOW)
    return {"box": box, "window": window}


def hand(sheet_files, name="anti-venom", window=True, printed="2026-12-13T21:04:00", **state):
    from test_deckbox import hand_over

    return hand_over(sheet_files, name, window=window, printed=printed, **state)


class Jobs(list):
    through: dict


@pytest.fixture
def box_cuts(monkeypatch):
    """cli.cut_flow stands in: records its arguments and tells the sheet's recorder the cut went
    through (``through`` False: it stopped), its proof cuts moving ``proof_from`` on by one."""
    jobs = Jobs()
    through = {"ok": True}

    def flow(**kw):
        jobs.append(kw)
        o = cutting.CutOptions(dry_run=kw.get("dry_run", False), proof_from=kw.get("proof_from", 0))
        o.proof_from += bool(kw.get("proof"))
        kw["after_run"](o, through["ok"])
        raise typer.Exit(0 if through["ok"] else 1)

    monkeypatch.setattr(cli, "cut_flow", flow)
    jobs.through = through
    return jobs


def test_cut_a_deck_box_with_none_handed_over_says_so(monkeypatch, cuts, capsys):
    asked = script(monkeypatch, "deckbox", "quit")
    start()
    assert "Cut a deck box" in asked[0][2]
    assert cuts == [] and "no deck box handed over yet" in capsys.readouterr().out


def test_a_window_box_cuts_its_window_from_the_bare_print_first(monkeypatch, sheet_files, box_cuts, capsys):
    s = hand(sheet_files)
    asked = script(monkeypatch, "deckbox", s.id, "cut", "220", "quit")
    start()
    assert asked[1][1:] == (
        "Which deck box?",
        ["Anti Venom · printed 2026-12-13 21:04 · window next", "back"],
    )
    assert asked[2][1:] == (
        "Anti Venom's window isn't cut:",
        [
            "cut it now, from the bare print (before laminating)",
            cutmenu.MODES["dry-run"],
            cutmenu.MODES["probe"],
            cutmenu.MODES["diagnose"],
            "laminated already: cut the window open with the box",
            "back",
        ],
    )  # the cut menu's modes, no proof cut: the sheet's targets are for the box
    assert asked[3][1] == "Printed on:"  # the print paper's stock first
    assert (
        asked[3][2][0] == "220 gsm Premium Glossy: force 33 · speed 4 · depth 3 · 2 passes, the window blade"
    )
    (k,) = box_cuts
    assert (k["svg"].name, k["preset"], k["reg_inset"]) == ("anti-venom-window.svg", "window", 5)
    assert "paper_at" not in k  # a bare print lies where cutting.PAPER_AT puts any: on the grid's corner
    assert k["one_sheet"] and k["no_run"] and not (k["dry_run"] or k["probe"] or k["diagnose"])
    out = capsys.readouterr().out
    assert wizard.BARE_PRINT in out and wizard.AFTER_WINDOW in out
    after = deckbox.Sheet.read(s.dir)
    assert after.window_cut and not after.laminated and after.next() == "box"


def test_a_window_dry_run_keeps_nothing(monkeypatch, sheet_files, box_cuts, capsys):
    s = hand(sheet_files, paper="glossy")
    asked = script(monkeypatch, "deckbox", s.id, "dry-run", "cardstock", "quit")
    start()
    assert asked[3][2][0].startswith("cardstock or glossy photo paper: force 20")  # glossy's stock first
    assert box_cuts[0]["dry_run"] and box_cuts[0]["preset"] == "window-cardstock"
    assert deckbox.Sheet.read(s.dir).window_cut is None and wizard.AFTER_WINDOW not in capsys.readouterr().out


def test_laminated_already_cuts_the_window_open_with_the_box(monkeypatch, sheet_files, box_cuts):
    s = hand(sheet_files)
    asked = script(monkeypatch, "deckbox", s.id, "open", "usual", "cut", "quit")
    start()
    assert asked[3][1:] == (
        "Laminated in:",
        [
            "80 µm pouch, 220 gsm paper: force 33 · speed 4 · depth 6 · 4 passes, folds scored at force 15 · "
            "speed 10 · depth 3",
            "another pouch or paper (asks)",
            "back",
        ],
    )
    (k,) = box_cuts
    assert (k["svg"].name, k["preset"], k["paper_at"]) == ("anti-venom-box.svg", "box", "5.5,2.75")
    assert len(geometry.load_kinds(k["svg"])[0]) == 2  # the box's outline and the window's
    assert k["blade"]() == cutting.presets()["box"]  # its score blade with it
    assert not any(key.startswith("score_") for key in k)
    after = deckbox.Sheet.read(s.dir)
    assert after.box_cut and after.window_cut and after.window_open and after.next() == "cut"


def test_a_sheet_laminated_before_its_window_was_cut_goes_straight_to_the_box(
    monkeypatch, sheet_files, box_cuts, capsys
):
    s = hand(sheet_files, laminated=True)
    asked = script(monkeypatch, "deckbox", s.id, "back", "quit")
    start()
    assert asked[2][1] == "Laminated in:" and box_cuts == []
    assert (
        "laminated before its window was cut: the window is cut open with the box" in capsys.readouterr().out
    )


def test_the_box_offers_a_proof_cut_on_the_next_target_and_keeps_count(monkeypatch, sheet_files, box_cuts):
    s = hand(sheet_files, window=False, proof_targets_used=1)
    asked = script(monkeypatch, "deckbox", s.id, "usual", "proof", "quit")
    start()
    assert asked[3][1:] == (
        "Box:",
        [
            "cut the box",
            "a proof cut on target 2 of 3 first, then y cuts / r rescans / q stops (after the blade or its "
            "holder was reseated)",
            "dry run: no machine, checks the job",
            "probe: scan the marks, log what the machine reports, cut nothing",
            "diagnose: read across every mark, cut nothing (a sheet that won't register, ~4 min)",
            "back",
        ],
    )
    options = [c.title for c in cutmenu.mode_choices("every card", "a printed target")]
    assert asked[3][2][2:5] == options[2:5]  # the 3x3's options, word for word
    (k,) = box_cuts
    assert k["proof"] and k["proof_from"] == 1 and len(k["proof_target"]) == 3
    after = deckbox.Sheet.read(s.dir)
    assert after.proof_targets_used == 2 and after.box_cut and after.laminated


def test_a_cut_box_offers_one_more_pass_first_and_no_proof_once_its_targets_are_used(
    monkeypatch, sheet_files, box_cuts, capsys
):
    s = hand(sheet_files, window=False, box_cut="2026-12-14T10:00:00", proof_targets_used=3)
    asked = script(monkeypatch, "deckbox", s.id, "usual", "pass", "quit")
    start()
    assert asked[1][2][0] == "Anti Venom · printed 2026-12-13 21:04 · cut 2026-12-14 10:00"
    assert asked[3][2][:2] == [cutmenu.PASS, "cut the whole box again"]  # as after any cut
    assert not any(t.startswith("a proof cut") for t in asked[3][2])
    assert "All 3 proof targets on this sheet are cut" in capsys.readouterr().out
    (k,) = box_cuts
    assert (k["passes"], k["no_scores"]) == (1, True)


def test_another_pouch_asks_its_numbers_and_warns_past_what_the_blade_cuts(
    monkeypatch, sheet_files, box_cuts, capsys
):
    s = hand(sheet_files, window=False)
    asked = script(monkeypatch, "deckbox", s.id, "other", "125", "", "cut", "quit")
    start()
    assert [m for k, m, _ in asked if k == "text"] == [
        "Laminate, µm a film (now 80; empty keeps it):",
        "Paper, g/m² (now 220; empty keeps it):",
    ]
    (k,) = box_cuts
    b = k["blade"]()
    assert (b.force, b.speed, b.depth, b.passes) == (33, 4, 7, 5)
    assert any("past what the AutoBlade cuts through" in n for n in k["notes"])
    assert (deckbox.Sheet.read(s.dir).laminate_um, deckbox.Sheet.read(s.dir).paper_gsm) == (125, 220)


def test_a_box_that_wont_register_is_diagnosed_from_the_cut_loops_stop_menu_and_isnt_done(
    monkeypatch, sheet_files, capsys
):
    """The advice and the diagnose come from the cut loop's stop menu, as for a 3x3 sheet."""
    s = hand(sheet_files, window=False)
    jobs = []

    def run_cut(o):
        jobs.append(o)
        if not o.diagnose:
            raise cutting.CutError("No scan agreed with the marks. Nothing was cut.")
        return 0

    monkeypatch.setattr(cutting, "run_cut", run_cut)
    monkeypatch.setattr(cutting, "wait_for_next_sheet", lambda *a, **k: False)  # Enter: the menu
    asked = script(monkeypatch, "deckbox", s.id, "usual", "cut", "diagnose", "done", "quit")
    start()
    assert [m for _, m, _ in asked][-3:] == [
        "Sheet 1 stopped, nothing cut:", "Sheet 1 stopped, nothing cut:", "mtg-proxy:",
    ]  # fmt: skip
    assert cutmenu.MODES["diagnose"] in asked[-3][2]
    assert cutmenu.WONT_REGISTER in capsys.readouterr().out
    assert [(j.diagnose, j.svg.name) for j in jobs] == [
        (False, "anti-venom-box.svg"),
        (True, "anti-venom-box.svg"),
    ]
    after = deckbox.Sheet.read(s.dir)
    assert after.box_cut is None and after.laminated and after.next() == "box"


def test_a_deck_box_runs_through_the_real_cut_loop_with_no_next_sheet(monkeypatch, sheet_files):
    s = hand(sheet_files, window=False)
    jobs = []
    monkeypatch.setattr(cutting, "run_cut", lambda o: jobs.append(o) or 0)
    monkeypatch.setattr(
        cutting, "wait_for_next_sheet", lambda *a, **k: pytest.fail("watched for a next sheet")
    )
    asked = script(monkeypatch, "deckbox", s.id, "usual", "cut", "pass", "done", "quit")
    start()
    assert [m for _, m, _ in asked][-3:] == ["Sheet 1 done:", "Sheet 1 done:", "mtg-proxy:"]
    assert not any("next sheet" in t for t in asked[-2][2])
    assert [(j.passes, j.scores, j.svg.name) for j in jobs] == [
        (4, True, "anti-venom-box.svg"),
        (1, False, "anti-venom-box.svg"),
    ]
    assert deckbox.Sheet.read(s.dir).box_cut


# --- work that needs the Cameo -------------------------------------------------------------------
@pytest.fixture(autouse=True)
def no_tasks(monkeypatch, tmp_path):
    """docs/on-the-machine/ points at an empty folder unless a test puts a task there."""
    monkeypatch.setattr(ontask, "DIR", tmp_path / "on-the-machine")


@pytest.fixture
def task(no_tasks):
    ontask.DIR.mkdir()
    path = ontask.DIR / "faster-sensor-readings.md"
    path.write_text("# Faster sensor readings\n\nWhat it is.\n")
    return path


REMINDER = (
    "Waiting for a run at the Cameo: Faster sensor readings. "
    "Pick 'Start: Faster sensor readings' in the main menu to begin it."
)


def test_no_task_no_reminder_and_no_entry(monkeypatch, capsys):
    asked = script(monkeypatch, "quit")
    start()
    assert "Waiting for a run" not in capsys.readouterr().out
    assert not any(t.startswith("Start:") for t in asked[0][2])


def test_a_pending_task_is_reminded_at_start_and_before_a_cut(monkeypatch, capsys, task, proxies_root, cuts):
    make_run(proxies_root, "mydeck")
    asked = script(monkeypatch, "cut", "quit", "quit")
    start()
    out = capsys.readouterr().out
    assert out.count(REMINDER) == 2  # above the menu, then before the cut's own prompts
    assert "Start: Faster sensor readings" in asked[0][2]


def test_the_entry_goes_when_the_file_does(monkeypatch, task):
    assert [t.title for t in ontask.pending()] == ["Faster sensor readings"]
    task.unlink()
    asked = script(monkeypatch, "quit")
    start()
    assert ontask.pending() == []
    assert not any(t.startswith("Start:") for t in asked[0][2])


def test_the_launcher_runs_claude_in_the_repo_with_the_prompt(monkeypatch, capsys, task):
    calls = []
    monkeypatch.setattr(ontask.shutil, "which", lambda name: "/bin/claude")
    monkeypatch.setattr(ontask.subprocess, "run", lambda cmd, **kw: calls.append((cmd, kw)))
    asked = script(monkeypatch, f"task:{task.name}", True, "quit")
    start()
    assert calls == [
        (
            [
                "/bin/claude",
                "Read docs/on-the-machine/faster-sensor-readings.md and work through it with me. "
                "I'm at the Cameo.",
            ],
            {"cwd": ontask.ROOT, "check": False},
        )
    ]
    assert "Start it?" in asked.messages()


def test_declining_the_launcher_starts_nothing(monkeypatch, task):
    calls = []
    monkeypatch.setattr(ontask.subprocess, "run", lambda *a, **kw: calls.append(a))
    script(monkeypatch, f"task:{task.name}", False, "quit")
    start()
    assert calls == []


def test_without_claude_the_launcher_prints_the_command(monkeypatch, capsys, task):
    monkeypatch.setattr(ontask.shutil, "which", lambda name: None)
    monkeypatch.setattr(ontask.subprocess, "run", lambda *a, **kw: pytest.fail("ran"))
    script(monkeypatch, f"task:{task.name}", True, "quit")
    start()
    assert "claude 'Read docs/on-the-machine/faster-sensor-readings.md and work through it" in (
        capsys.readouterr().out
    )
