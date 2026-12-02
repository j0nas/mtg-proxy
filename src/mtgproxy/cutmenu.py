"""The menu a bare ``mtg-proxy cut`` shows at a terminal (and the wizard's Cut step, with its run preselected).

Enter on the first question cuts the default: this folder's run.json, else the newest run
below it, or a plain A4 sheet (standard cards, the default layout) when there is none, with the
sheet's preset (foil for a foil run, else laminate). "Choose…" asks
which run, which preset and what to do (cut, only some slots, proof first, dry run, probe). The
connection is never asked: Bluetooth LE unless ``--usb`` is given.

After every cut at a terminal, however it was started, cut-proxies watches the mat: unloading
it and loading the next sheet starts that sheet by itself (cli._await_next_sheet). Enter instead
brings up ``after_cut``: the same job on a new sheet (without proof cuts once a first sheet
passed them, unless asked), one more pass on this one, only some slots of this one again (after a
cut that went wrong part way, the sheet reloaded), or done. ``after_error`` offers a retry
when a job fails.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import questionary
from questionary import Choice

from .cutting import PRESETS, SLOTS_HELP, parse_slots, preset_for
from .layout import say_slots
from .paths import SIDECAR_NAME
from .sidecar import RunInfo

PLAIN = "plain A4 sheet: standard cards, 3x3"
MODES = {
    "cut": "cut",
    "slots": "cut only some of the sheet's nine cards (asks which)",
    "proof": "a proof cut on a printed target first, then y cuts / r rescans / q stops (first sheet only)",
    "dry-run": "dry run: no machine, checks the job",
    "probe": "probe: scan the marks, log what the machine reports, cut nothing",
}


@dataclass
class Picked:
    run: Path | None  # run.json to cut; None = the plain sheet
    preset: str | None = None  # None = the sheet's (cutting.preset_for)
    mode: str = "cut"  # a key of MODES
    slots: tuple[int, ...] | None = None  # mode "slots": which; None = all


def runs_below(where: Path) -> list[Path]:
    """run.json here first, then the folders right below, newest first."""
    below = sorted(where.glob(f"*/{SIDECAR_NAME}"), key=lambda p: p.stat().st_mtime, reverse=True)
    here = where / SIDECAR_NAME
    return [p for p in [here, *below] if p.is_file() and describe(p)]


def sheet_preset(sidecar: Path | None) -> str:
    """The preset a sheet cuts with when none is chosen: its run.json's paper's (cutting.preset_for)."""
    try:
        return preset_for(RunInfo.read(sidecar).paper if sidecar else None)
    except (OSError, ValueError, TypeError):
        return preset_for(None)


def describe(sidecar: Path) -> str | None:
    """One line for the menu; None when run.json can't be read."""
    try:
        i = RunInfo.read(sidecar)
    except (OSError, ValueError, TypeError):
        return None
    return f"{i.name}: {i.cards} cards" + (" (foil)" if i.paper == "holo" else "")


def ask(where: Path, via: str, run: Path | None = None) -> Picked | None:
    """Ask at the terminal; None when the operator quits. Ctrl-C raises KeyboardInterrupt.
    ``run`` (a run.json) is the default sheet when the caller has one in hand, as the wizard after a print."""
    runs = runs_below(where)
    if run is not None and run not in runs and describe(run):
        runs.insert(0, run)
    here = where / SIDECAR_NAME
    default = Picked(run or (here if here in runs else (runs[0] if runs else None)))
    sheet = describe(default.run) if default.run else PLAIN
    first = _select(
        "Cut:",
        [
            Choice(f"Cut {sheet} · {sheet_preset(default.run)} · {via}", "default"),
            Choice("Choose run, preset, mode…", "choose"),
            Choice("Quit", "quit"),
        ],
    )
    if first == "default":
        return default
    if first == "quit":
        return None
    # The default sheet first, so Enter keeps it.
    sheets = [Choice(describe(p), str(p)) for p in runs]
    plain = Choice(PLAIN, "")
    sheets = [*sheets, plain] if default.run else [plain, *sheets]
    run = _select("Sheet:", sheets)
    own = sheet_preset(Path(run) if run else None)
    preset = _select(  # the sheet's own preset first, so Enter keeps it
        "Preset:",
        [
            Choice(f"{n}: force {p.force} · speed {p.speed} · depth {p.depth} · {p.passes} pass(es)", n)
            for n, p in sorted(PRESETS.items(), key=lambda kv: kv[0] != own)
        ],
    )
    mode = _select("Mode:", [Choice(title, key) for key, title in MODES.items()])
    slots = None
    if mode == "slots":
        slots = ask_slots()
        if slots is None:
            return None
    return Picked(Path(run) if run else None, preset, mode, slots)


def say(slots: tuple[int, ...] | None) -> str | None:
    """Slots as ``--slots`` takes them, or None."""
    return None if slots is None else say_slots(slots)


def ask_slots() -> tuple[int, ...] | None:
    """Which of the 3x3's slots to cut; None when the operator leaves it empty."""

    def check(text: str) -> bool | str:
        if not text.strip():
            return True
        try:
            parse_slots(text)
        except ValueError as e:
            return str(e)
        return True

    text = questionary.text(
        f"Slots to cut ({SLOTS_HELP}), e.g. 5-9 or 1,4,7; empty to stop:", validate=check
    ).unsafe_ask()
    return parse_slots(text) if text.strip() else None


def after_cut(sheet: int, proof: bool = False, slots: bool = True) -> str:
    """What's next: "next" (same job, new sheet), "pass" (one more pass on this sheet), "slots"
    (some of this sheet's cards again, at full passes: ``slots`` False leaves it out, for an --svg
    sheet) or "done". A proofed job's next sheet skips the proof cuts; "next-proof" asks for them
    again."""
    nxt = "next sheet: it's loaded, cut it now, same job"
    choices = [Choice(f"{nxt}, no proof cuts" if proof else nxt, "next")]
    if proof:
        choices.append(Choice("next sheet, proof cuts first", "next-proof"))
    return _select(
        f"Sheet {sheet} done:",
        [
            *choices,
            Choice("one more pass on this sheet (rescans, cuts once, no proof)", "pass"),
            *(
                [Choice("this sheet again, only some slots (asks which; rescans, full passes)", "slots")]
                if slots
                else []
            ),
            Choice("done", "done"),
        ],
    )


def after_error(sheet: int) -> str:
    """After a failed job (marks not found, proof stopped, connection lost): "retry" or "done"."""
    return _select(
        f"Sheet {sheet} stopped. Once it's sorted:",
        [Choice("try again: same job", "retry"), Choice("done", "done")],
    )


def _select(message: str, choices: list[Choice]) -> str:
    return questionary.select(message, choices=choices).unsafe_ask()
