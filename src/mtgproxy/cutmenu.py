"""The menu a bare ``mtg-proxy cut`` shows at a terminal (and the wizard's Cut step, with its run preselected).

Enter on the first question cuts the default: this folder's run.json, else the newest run
below it, or a plain A4 sheet (standard cards, the default layout) when there is none, with the
sheet's preset (foil for a foil run, else laminate). "Choose…" asks
which run, which preset and what to do (cut, only some slots, proof first, dry run, probe). "Blade
settings…" changes a preset's force, speed, depth or passes for every cut after (``edit_blade``,
saved in data/blade.json). The connection is never asked: Bluetooth LE unless ``--usb`` is given.

After every cut at a terminal, however it was started, cut-proxies watches the mat: unloading
it and loading the next sheet starts that sheet by itself (cli._await_next_sheet). Enter instead
brings up ``after_cut``: the same job on a new sheet (without proof cuts once a first sheet
passed them, unless asked), one more pass on this one, only some slots of this one again (after a
cut that went wrong part way, the sheet reloaded), the blade settings, or done.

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
)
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
    own = sheet_preset(default.run)
    while True:
        changed = blade_changes(own)
        first = _select(
            "Cut:",
            [
                Choice(f"Cut {sheet} · {own}{' as saved' if changed else ''} · {via}", "default"),
                Choice("Choose run, preset, mode…", "choose"),
                Choice("Blade settings: force, speed, depth, passes…", "blade"),
                Choice("Quit", "quit"),
            ],
        )
        if first != "blade":
            break
        edit_blade(first=own)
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
    preset = _select("Preset:", preset_choices(own))  # the sheet's own preset first, so Enter keeps it
    mode = _select("Mode:", [Choice(title, key) for key, title in MODES.items()])
    slots = None
    if mode == "slots":
        slots = ask_slots()
        if slots is None:
            return None
    return Picked(Path(run) if run else None, preset, mode, slots)


def preset_choices(first: str) -> list[Choice]:
    """A choice per preset, ``first`` first, each with its blade as it now cuts."""
    now = presets()
    return [
        Choice(f"{n}: {blade_line(p)}{' (saved)' if blade_changes(n) else ''}", n)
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


def after_cut(sheet: int, proof: bool = False, slots: bool = True) -> str:
    """What's next: "next" (same job, new sheet), "pass" (one more pass on this sheet), "slots"
    (some of this sheet's cards again, at full passes: ``slots`` False leaves it out, for an --svg
    sheet), "blade" (the blade settings, then this menu again) or "done". A proofed job's next sheet
    skips the proof cuts; "next-proof" asks for them again."""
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
