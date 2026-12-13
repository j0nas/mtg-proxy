"""The wizard a bare ``mtg-proxy`` starts at a terminal: make, print and cut a deck from one menu.

Each step calls what the subcommand of the same name calls (cli.build_and_report, printing.print_pdf,
cli.cut_flow, ...), so the wizard only asks for arguments. A run made or printed is carried into
the next step: after a build it asks about printing, after a print about cutting. Ctrl-C at any
question leaves the wizard.
"""

from __future__ import annotations

import contextlib
from pathlib import Path

import questionary
import typer
from pypdf import PdfReader
from questionary import Choice

from . import build, cli, combine, cutmenu, printing, scans
from .paths import SIDECAR_NAME
from .sidecar import RunInfo, runs_parent


class Cancelled(Exception):
    """The operator cancelled a question (Ctrl-C): leave the wizard."""


def _ask(question):
    answer = question.ask()  # None on Ctrl-C
    if answer is None:
        raise Cancelled
    return answer


def _yes(message: str) -> bool:
    return _ask(questionary.confirm(message, default=True))


def run() -> None:
    cli._fresh(False)
    actions = {
        "make": ("Make sheets from a deck", make),
        "print": ("Print a sheet", print_sheet),
        "cut": ("Cut a sheet", cut_sheet),
        "blade": ("Blade settings: more force for a dull blade", blade_settings),
        "redo": ("Requeue miscut cards", redo),
        "backlog": ("Make the backlog sheet", backlog_sheet),
        "duplex": ("Put several runs' double-faced cards on one duplex sheet", duplex_sheet),
        "notes": ("Show cut notes", notes),
    }
    menu = [Choice(title, key) for key, (title, _) in actions.items()] + [Choice("Quit", "quit")]
    try:
        while (pick := _ask(questionary.select("mtg-proxy:", choices=menu))) != "quit":
            with contextlib.suppress(typer.Exit):  # a step failed and said why; the menu is still useful
                actions[pick][1]()
    except (Cancelled, KeyboardInterrupt):
        typer.echo()


def _pick_run(message: str) -> Path | None:
    """A run.json, newest first; None (after saying so) when there is no run yet."""
    where = runs_parent()
    runs = cutmenu.runs_below(where)
    if not runs:
        typer.echo(f"no runs in {where} yet: make one first")
        return None
    return Path(
        _ask(questionary.select(message, choices=[Choice(cutmenu.describe(p), str(p)) for p in runs]))
    )


def _ask_deck(message: str) -> str:
    """A deck URL as typed, or a decklist path with ~ expanded and a drag-and-drop's quotes off."""
    deck = _ask(questionary.text(message, validate=lambda t: bool(t.strip()))).strip()
    return deck if "://" in deck else str(Path(deck.strip("'\"")).expanduser())


# --- make ---------------------------------------------------------------------
BOARDS = ("main", "side", "considering")


def _some_board(picked: list[str]) -> bool | str:
    """The make options' check: a deck build needs at least one board ticked."""
    if "test" in picked or any(b in picked for b in BOARDS):
        return True
    return "tick the main deck, the sideboard or the considering cards"


def make() -> None:
    picked = _ask(
        questionary.checkbox(
            "Options (space ticks, Enter goes on):",
            choices=[
                Choice("the main deck", "main", checked=True),
                Choice("the sideboard (Moxfield and Archidekt decks)", "side"),
                Choice("the considering cards (Moxfield and Archidekt decks)", "considering"),
                Choice("include basic lands", "basics"),
                Choice(
                    "fancy art for cards the list gives no printing (showcase, borderless, extended, full art)",
                    "fancy",
                ),
                Choice(
                    "foil: holographic sticker paper (holo queue, kiss-cut, faces as own stickers)", "foil"
                ),
                Choice("fill the last page of each PDF with cards from another deck", "fill"),
                Choice("test gauge sheet instead of a deck (no Scryfall)", "test"),
            ],
            validate=_some_board,
        )
    )
    deck = fill = None
    if "test" not in picked:
        deck = _ask_deck("Deck URL (Moxfield, Archidekt, edh.land share link) or decklist path:")
        if "fill" in picked:
            fill = _ask_deck("Fill with cards from which deck (URL or decklist path):")
    result = cli.build_and_report(
        build.BuildOptions(
            deck=deck,
            boards=[b for b in BOARDS if b in picked],
            fancy_art="fancy" in picked,
            include_basics="basics" in picked,
            test_mode="test" in picked,
            foil="foil" in picked,
            duplex_dfc="foil" not in picked,
            fill=fill,
        )
    )
    if result is not None:
        _after_build(result)


def _after_build(result: build.BuildResult) -> None:
    if not (result.pdf or result.duplex_pdf):  # everything went to the backlog
        return
    sidecar = result.out / SIDECAR_NAME
    if _yes("Print it now?"):
        print_sheet(sidecar)
    else:
        _offer_cut(sidecar)


# --- print --------------------------------------------------------------------
def print_sheet(run: Path | None = None) -> None:
    """Print one of a run's PDFs on the PC, once, then offer to cut the run."""
    sidecar = run or _pick_run("Print which run?")
    if sidecar is None:
        return
    info = RunInfo.read(sidecar)
    sheets = [
        (title, sidecar.parent / name)
        for title, name in (("sheet", info.pdf), ("duplex sheet (double-sided cards)", info.duplex_pdf))
        if name and (sidecar.parent / name).is_file()
    ]
    if not sheets:
        typer.echo(f"{info.name} has no PDF to print")
        return
    pdf = sheets[0][1]
    if len(sheets) > 1:
        pdf = Path(_ask(questionary.select("Which PDF?", choices=[Choice(t, str(p)) for t, p in sheets])))
    paper = build.paper_for(info)
    queue = printing.QUEUES[paper]
    if pdf.name == info.duplex_pdf:
        typer.echo("This is the duplex sheet: print it with manual duplex, long-edge flip.")
        if by := combine.covered(sidecar.parent.parent).get(info.name):
            typer.echo(
                f"{by} holds these double-faced cards too, with other runs': print only one of the two."
            )
    if blurry := scans.for_pdf(pdf):
        scans.shout(scans.warning(blurry))
    pages = len(PdfReader(pdf).pages)
    if _yes(f"Print {pdf.name} ({pages} page{'s' if pages != 1 else ''}) on the {paper} queue ('{queue}')?"):
        try:  # once, never retried (printing.print_pdf says why)
            printing.print_pdf(pdf, paper, say=typer.echo)
        except printing.PrintError as e:
            typer.echo(f"error: {e}", err=True)
            return
    _offer_cut(sidecar)


def _offer_cut(sidecar: Path) -> None:
    if _yes("Cut it now?"):
        cut_sheet(sidecar)


# --- cut ----------------------------------------------------------------------
def cut_sheet(run: Path | None = None) -> None:
    """The cut menu (cutmenu.ask), then cli.cut_flow's cut loop. ``run``, the run just made or
    printed, puts its paper first; the cut itself goes by the paper alone."""
    picked = cutmenu.ask("Bluetooth", cutmenu.sheet_preset(run) if run else None)
    if picked is None:
        return
    dry_run, proof, probe = (picked.mode == m for m in ("dry-run", "proof", "probe"))
    cli.cut_flow(
        no_run=True,
        preset=picked.preset,
        dry_run=dry_run,
        proof=proof,
        probe=probe,
        slots=cutmenu.say(picked.slots),
    )


def blade_settings() -> None:
    """A preset's force, speed, depth or passes, saved for every cut after (cutmenu.edit_blade)."""
    cutmenu.edit_blade()
    cli.say_blades()


# --- redo, backlog, notes -----------------------------------------------------
def redo() -> None:
    sidecar = _pick_run("Requeue cards of which run?")
    if sidecar is None:
        return
    refs: list[str] = []
    while ref := _ask(
        questionary.text(
            "Card name, p3 (page), p3.5 (page 3 slot 5), last, d1 (duplex page); Enter when done:"
        )
    ).strip():
        refs.append(ref)
    if refs:
        cli.queue_redo(refs, sidecar)


def backlog_sheet() -> None:
    out = runs_parent()
    cli._show_backlog(out)  # leaves the step when the backlog is empty
    picked = _ask(
        questionary.checkbox(
            "Sheet options (space ticks, Enter builds):",
            choices=[
                Choice("full sheets only, a partial last page stays queued", "full_only"),
            ],
        )
    )
    result = cli.build_backlog(out, full_only="full_only" in picked)
    if result is not None:
        _after_build(result)


DUPLEX_CHOICES = 15  # the newest runs with a duplex sheet the step offers


def duplex_sheet() -> None:
    """The double-faced cards of the runs ticked, as one run with one duplex sheet (cli.build_duplex)."""
    where = runs_parent()
    found = combine.candidates(where)
    if len(found) < 2:
        typer.echo(f"{len(found) or 'no'} run(s) in {where} with a duplex sheet: nothing to put together")
        return
    covered = combine.covered(where)
    newest = f" (the {DUPLEX_CHOICES} newest)" if len(found) > DUPLEX_CHOICES else ""
    picked = _ask(
        questionary.checkbox(
            f"Whose double-faced cards{newest}? Space ticks, Enter builds:",
            choices=[Choice(combine.describe(s, covered), str(s.sidecar)) for s in found[:DUPLEX_CHOICES]],
        )
    )
    if len(picked) < 2:
        typer.echo("tick two runs or more: one run's duplex PDF is a sheet of its own already")
        return
    try:
        sources = combine.select(where, picked, None)
    except combine.CombineError as e:
        typer.echo(f"error: {e}", err=True)
        return
    result = cli.build_duplex(sources, where)
    if result is not None:
        _after_build(result)


def notes() -> None:
    sidecar = _pick_run("Notes of which run?")
    if sidecar is not None:
        cli._notes(sidecar.parent.name, sidecar.parent.parent)
