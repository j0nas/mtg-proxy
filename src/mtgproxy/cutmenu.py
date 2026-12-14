"""The menu a bare ``mtg-proxy cut`` shows at a terminal, and the wizard's Cut step.

Every proxy sheet is the same 3x3 (layout.py), so the menu asks for the paper, not the deck. Enter
on the first question cuts a laminated 3x3, or a foil one when the newest run is foil
(``newest_preset``; the wizard's cut after a print puts that run's paper first). The other paper is
the second line. "Options…" asks what to do (cut every card, only some slots, a proof cut first, a
dry run or a probe), then the paper, plain paper for calibration sheets among them. "Blade
settings…" changes a preset's force, speed, depth or passes for every cut after (``edit_blade``,
saved in data/blade.json). The connection is never asked: Bluetooth LE unless ``--usb`` is given.
No run.json is read: a cut names its session log and headline by the paper and the time.

After every cut at a terminal, however it was started, cut-proxies watches the mat: unloading
it and loading the next sheet starts that sheet by itself (cli._await_next_sheet). Enter instead
brings up ``after_cut``: the same job on a new sheet (without proof cuts once a first sheet
passed them, unless asked), one more pass on this one, only some slots of this one again (after a
cut that went wrong part way, the sheet reloaded), the blade settings, or done. A deck box
(deckbox.py) is a job one sheet carries: after its cut the menu comes at once, without a next sheet.

After a stop it watches the mat too (cli._after_stop), finding the Cameo again if it went off. A stop
before anything was cut starts the job again by itself once the sheet is reloaded, and Enter brings
up ``after_error`` (try again now, or done). A stop part way through the cut never starts again by
itself: ``after_stop`` offers the cards not cut yet (when the cut knows them), the sheet from the
start, only some slots, or done.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import questionary
from questionary import Choice

from .cutting import (
    BLADE_RANGES,
    BUILT_IN,
    PAPER_WORDS,
    PRESET_WORDS,
    SLOTS_HELP,
    blade_changes,
    blade_line,
    parse_blade_value,
    parse_slots,
    preset_for,
    presets,
    reset_blade,
    save_blade,
    saved_blades,
    sheet_name,
)
from .layout import say_slots
from .paths import SIDECAR_NAME
from .sidecar import RunInfo, newest_run, runs_parent

CUTS = ("laminate", "foil")  # the papers the first question cuts at once
MODES = {
    "cut": "cut every card",
    "slots": "cut only some of the sheet's nine cards (asks which)",
    "proof": "a proof cut on a printed target first, then y cuts / r rescans / q stops (first sheet only)",
    "dry-run": "dry run: no machine, checks the job",
    "probe": "probe: scan the marks, log what the machine reports, cut nothing",
}


@dataclass
class Picked:
    preset: str  # the paper's: laminate, foil or paper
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


def newest_preset() -> str:
    """The preset of the newest run's paper (sidecar.newest_run in sidecar.runs_parent): foil just
    after a foil sheet was made, else laminate."""
    return sheet_preset(newest_run(runs_parent()))


def describe(sidecar: Path) -> str | None:
    """One line for the wizard's run lists; None when run.json can't be read."""
    try:
        i = RunInfo.read(sidecar)
    except (OSError, ValueError, TypeError):
        return None
    return f"{i.name}: {i.cards} cards" + (" (foil)" if i.paper == "holo" else "")


def ask(via: str, first: str | None = None) -> Picked | None:
    """Ask at the terminal; None when the operator quits. Ctrl-C raises KeyboardInterrupt. ``first``
    is the preset whose paper goes first, so that Enter cuts it: the newest run's when None."""
    first = first or newest_preset()
    cuts = sorted(CUTS, key=lambda n: n != first)
    while True:
        pick = _select(
            "Cut:",
            [
                *(Choice(f"Cut {sheet_name(n)} · {via}", n) for n in cuts),
                Choice("Options: slots, proof, dry run…", "options"),
                Choice("Blade settings: more force for a dull blade", "blade"),
                Choice("Quit", "quit"),
            ],
        )
        if pick != "blade":
            break
        edit_blade(first=cuts[0])
    if pick == "quit":
        return None
    if pick != "options":
        return Picked(pick)
    mode = _select("Options:", [Choice(title, key) for key, title in MODES.items()])
    preset = _select("Paper:", paper_choices(cuts[0]))
    slots = None
    if mode == "slots":
        slots = ask_slots()
        if slots is None:
            return None
    return Picked(preset, mode, slots)


def paper_choices(first: str) -> list[Choice]:
    """A choice per paper a 3x3 is printed on, ``first`` first and plain paper last, each with its
    preset's blade as it now cuts. The deck box's presets cut no 3x3 and aren't among them."""
    now = {n: p for n, p in presets().items() if n in PAPER_WORDS}
    also = {"paper": ", calibration sheets"}
    return [
        Choice(
            f"{PAPER_WORDS[n]}{also.get(n, '')}: {n} blade, {blade_line(p)}"
            + (" (saved)" if blade_changes(n) else ""),
            n,
        )
        for n, p in sorted(now.items(), key=lambda kv: (kv[0] != first, kv[0] not in CUTS))
    ]


def preset_choices(first: str) -> list[Choice]:
    """A choice per preset, ``first`` first, each with what it cuts and its blade as it now cuts."""
    now = presets()
    return [
        Choice(
            f"{n} ({PRESET_WORDS.get(n, n)}): {blade_line(p)}" + (" (saved)" if blade_changes(n) else ""),
            n,
        )
        for n, p in sorted(now.items(), key=lambda kv: kv[0] != first)
    ]


def edit_blade(name: str | None = None, first: str = "laminate") -> None:
    """Change a preset's force, speed, depth or passes until "done", each change saved at once for
    every cut after (cutting.save_blade). ``name`` None asks which preset, ``first`` first."""
    if name is None:
        name = _select("Blade settings of which preset?", [*preset_choices(first), Choice("back", "")])
        if not name:
            return
    while True:
        p, built = presets()[name], BUILT_IN[name]
        saved = saved_blades().get(name)
        choices = [
            Choice(
                f"{k} {getattr(p, k)}"
                + ("" if getattr(p, k) == getattr(built, k) else f" (built-in {getattr(built, k)})"),
                k,
            )
            for k in BLADE_RANGES
        ]
        if saved:
            choices.append(Choice(f"back to the built-in {blade_line(built)} (a new blade)", "reset"))
        choices.append(Choice("done", "done"))
        what = _select(
            f"{name} blade, {blade_line(p)}{f' (saved {saved["saved"]})' if saved else ', as built in'}:",
            choices,
        )
        if what == "done":
            return
        if what == "reset":
            reset_blade(name)
            continue
        now = getattr(p, what)
        lo, hi = BLADE_RANGES[what]

        def check(text: str, what=what, now=now) -> bool | str:
            if not text.strip():
                return True
            try:
                parse_blade_value(what, text, now)
            except ValueError as e:
                return str(e)
            return True

        text = questionary.text(
            f"{what.capitalize()}, now {now} ({lo}-{hi}): a number, or +1 / -1; empty keeps it:",
            validate=check,
        ).unsafe_ask()
        if text.strip():
            save_blade(name, **{what: parse_blade_value(what, text, now)})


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


def after_cut(sheet: int, proof: bool = False, slots: bool = True, next_sheet: bool = True) -> str:
    """What's next: "next" (same job, new sheet), "pass" (one more pass on this sheet), "slots"
    (some of this sheet's cards again, at full passes: ``slots`` False leaves it out, for an --svg
    sheet), "blade" (the blade settings, then this menu again) or "done". A proofed job's next sheet
    skips the proof cuts; "next-proof" asks for them again. ``next_sheet`` False leaves the next
    sheet out, for a job only one sheet carries (a deck box)."""
    nxt = "next sheet: it's loaded, cut it now, same job"
    choices = [Choice(f"{nxt}, no proof cuts" if proof else nxt, "next")] if next_sheet else []
    if proof and next_sheet:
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
            Choice("blade settings: more force for a dull blade, saved for later cuts too…", "blade"),
            Choice("done", "done"),
        ],
    )


def after_error(sheet: int) -> str:
    """After a stop before anything was cut (marks not found, proof stopped, the Cameo gone), when the
    operator pressed Enter instead of reloading the sheet: "retry" or "done"."""
    return _select(
        f"Sheet {sheet} stopped, nothing cut:",
        [Choice("try again now: same job", "retry"), Choice("done", "done")],
    )


def after_stop(sheet: int, left: tuple[int, ...] | None, slots: bool = True) -> str:
    """After a stop part way through the cut: "left" (the cards not cut yet, offered when the cut
    knows which: ``left``), "start" (this sheet's job again from the start), "slots" (asks which;
    ``slots`` False leaves it out, for an --svg sheet) or "done". Each finds the marks again."""
    choices = []
    if left:
        many = "s" if len(left) > 1 else ""
        choices.append(
            Choice(f"the cards not cut yet: slot{many} {say_slots(left)} (finds the marks again)", "left")
        )
    choices.append(Choice("this sheet from the start (finds the marks again)", "start"))
    if slots:
        choices.append(Choice("this sheet again, only some slots (asks which)", "slots"))
    choices.append(Choice("done", "done"))
    return _select(f"Sheet {sheet} stopped part way:", choices)


def _select(message: str, choices: list[Choice]) -> str:
    return questionary.select(message, choices=choices).unsafe_ask()
