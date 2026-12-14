"""Cut a printed sheet on the Cameo 5 Alpha with our own driver (``mtgproxy.cameo``).

Every proxy sheet is the same 3x3 (layout.py), with 3-mark registration (the square top-left, L
marks top-right and bottom-left), so a cut depends only on the paper it is printed on, never on the
deck: the cut menu picks the paper, and the session log and the job's headline are named by it and
the time ("Cutting a laminated 3x3, sheet 2", output/cut/laminate-3x3.<time>.session.jsonl). The
mark frame comes from the same layouts.json that placed the marks in the PDF, and the blade settings
come from the paper's preset (laminate, plain paper or foil; ``preset_for`` when a run.json gives
the paper), each overridable by a plain flag. The operator's saved changes to a preset (a duller
blade wants more force) live in data/blade.json and apply on top of the built-in ones (``presets``).
The deck box (deckbox.py) cuts with presets of its own here too, so a saved change reaches every
workflow the same way, and where each kind of sheet lies on the mat is here (``PAPER_AT``).

A stop is a ``CutError`` that says how far it got (``stage``): before the machine, at the machine with
nothing cut, or part way through the cut, with the 3x3's slots the machine is known to have finished
(``slots_cut``, from the session's ``Progress``) and whether the Cameo was lost. ``run_cut`` words the
stop for the operator (``lost_message``, ``say_cut``), and the cut loop (cli.cut_flow) decides what
comes next from it.
"""

from __future__ import annotations

import datetime
import json
import select
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path

from . import freshness, layout, tell
from .papers import PAPERS
from .paths import BLADE_FILE, CUT_OFFSET_FILE, ROOT


class CutError(Exception):
    """A cut that stopped. The message is the operator's (``tell.failed``: what happened, then what to
    do); ``detail`` the readings behind it and ``log`` the session log that holds them.

    ``stage`` is how far it got: "job" before the machine (the job can't be cut as given, and trying
    again stops the same way), "machine" at the machine before any of the job's cut went to it, "cut"
    part way through the cut. ``lost``: the Cameo couldn't be reached, or stopped answering. ``left``:
    after part of a 3x3's cut, its slots not known to be cut whole, when some are (else None).
    ``scored``: an --svg's scored lines were cut before it stopped. ``sensor_missing``: the sensor's own
    registration can't run on this Cameo (its fast reading isn't there), so only the Cameo's own scan can
    register the sheet."""

    def __init__(
        self,
        msg: str,
        detail: str | None = None,
        log: Path | None = None,
        *,
        stage: str = "machine",
        lost: bool = False,
        left: tuple[int, ...] | None = None,
        scored: bool = False,
        sensor_missing: bool = False,
    ):
        super().__init__(msg)
        self.detail = detail
        self.log = log
        self.stage = stage
        self.lost = lost
        self.left = left
        self.scored = scored
        self.sensor_missing = sensor_missing


@dataclass(frozen=True)
class Score:
    """The blade for an SVG's scored lines (cameo.geometry.SCORE): one pass before the cut, meant to
    mark a laminated sheet's top film along each fold and leave the sheet whole."""

    force: int
    speed: int
    depth: int


@dataclass(frozen=True)
class Preset:
    force: int
    speed: int
    depth: int
    passes: int
    # The proof cut on a printed target uses this preset's own blade (one pass) instead of
    # cameo.proof.BLADE's light score: a kiss cut's proof is the test of its depth.
    proof_at_job_blade: bool = False
    # The proof cut crosses its square with an X (cameo.proof.Target.cuts); a kiss cut's proof leaves
    # it out, so the square peels off whole and shows the edge the cards will have.
    proof_cross: bool = True
    # The blade for the sheet's scored lines, when it has its own; None: SCORE_FORCE and SCORE_DEPTH
    # at the cut's speed.
    score: Score | None = None


# The presets as built in; cuts take ``presets()``, these with the operator's saved changes on top.
BUILT_IN = {
    # Jonas's proven proxy preset: 130 gsm glossy in 80 µm pouches. Depth 5 cut four laminated 3x3
    # sheets cleanly in a row, where depth 4 left spots attached (2026-10-25).
    "laminate": Preset(force=20, speed=25, depth=5, passes=3),
    # Plain copier paper, cut cleanly through (calibration sheets and deck-box outlines, 2026-09-28).
    "paper": Preset(force=10, speed=5, depth=1, passes=1),
    # Foil: holographic sticker paper, kiss-cut through the holo film and adhesive and not the backing,
    # so each card peels off to go on a bulk common. Started from Silhouette Studio's "Sticker Paper,
    # Holographic" for the Cameo 5 Alpha with the AutoBlade (force 14, speed 13, blade_depth 0.2 = depth
    # 2, 1 pass; Jonas's user materials on the PC). The first foil sheet (foil-staples, 2026-11-15) cut
    # cleanly at 14 but flaked a little ink along the cards' edges, and proof squares on its margin
    # still cut through the film at force 10 and at 7, the edge clean at 7, though that square needed
    # a slight tug to come free: 7 is near the least that cuts. Proof cuts trace a square (no X) at
    # this same blade, so a sheet's proof shows whether the film peels and leaves the backing whole.
    "foil": Preset(force=7, speed=13, depth=2, passes=1, proof_at_job_blade=True, proof_cross=False),
    # The paper deck box (deckbox.py), laminated: Epson Premium Glossy 220 gsm in an 80 µm pouch. Force
    # 33, speed 4, depth 6 cut it through in 3 passes (2026-10-26); at force 20, depths 7, 8 and 9
    # all stopped equally short, so the force limits it. Tatyova's box held on after 3 passes and was
    # torn out (2026-11-11), so it makes 4. Another paper or pouch gets a blade worked out from this
    # one (deckbox.laminated_blade), so a change saved here moves those too.
    # Its folds are 3.5 mm dashes stroked #00ff00, scored first in one pass of their own: force 15 and
    # depth 3 cut the top film and left the sheet whole on Orah's and Rocco's 220 gsm boxes
    # (2026-10-26), at speed 10 since Rocco's (the dashes are short, so the blade's ups and downs take
    # most of the pass; 134 of them at speed 4 still took minutes).
    "box": Preset(force=33, speed=4, depth=6, passes=4, score=Score(force=15, speed=10, depth=3)),
    # A deck box's window, cut from the bare 220 gsm print before laminating: the box's force and
    # speed at half its depth, 2 passes, cut Tatyova's window out clean (2026-11-11).
    "window": Preset(force=33, speed=4, depth=3, passes=2),
    # A deck box's window on a bare print of cardstock or glossy photo paper: the paper preset's speed,
    # deeper and firmer, two passes. A guess that has never cut a window (deckbox.plan_window says so).
    "window-cardstock": Preset(force=20, speed=5, depth=3, passes=2),
}

# The blade an SVG's scored lines get when the preset has no score blade of its own (cut --svg with
# --preset laminate, say): the box's force and depth, at the cut's speed.
SCORE_FORCE = BUILT_IN["box"].score.force
SCORE_DEPTH = BUILT_IN["box"].score.depth

# What the operator can change in a preset (cutmenu.edit_blade, `mtg-proxy blade`), each in the Alpha's
# range as `cut`'s own flags take it, and in a preset with a score blade, that blade's too.
BLADE_RANGES = {"force": (1, 40), "speed": (1, 30), "depth": (0, 10), "passes": (1, 8)}
SCORE_RANGES = {"score_force": (1, 40), "score_speed": (1, 30), "score_depth": (0, 10)}


def ranges(name: str) -> dict[str, tuple[int, int]]:
    """The settings preset ``name`` has, each with its range: the blade's, and its score blade's."""
    return {**BLADE_RANGES, **(SCORE_RANGES if BUILT_IN[name].score else {})}


def setting(p: Preset, key: str) -> int:
    """One of a preset's settings by its key in ``ranges``: 'depth', 'score_force'."""
    return getattr(p.score, key.removeprefix("score_")) if key in SCORE_RANGES else getattr(p, key)


def say_setting(key: str) -> str:
    """'score force' for 'score_force': a setting as the operator reads it."""
    return key.replace("_", " ")


def saved_blades() -> dict[str, dict]:
    """data/blade.json: the operator's changes per preset, each with the day it was saved,
    ``{"laminate": {"force": 21, "saved": "2026-12-13"}}``. Values out of range are left out, and an
    unreadable file counts as empty."""
    try:
        raw = json.loads(BLADE_FILE.read_text())
    except (OSError, ValueError):
        return {}
    out: dict[str, dict] = {}
    for name, values in raw.items() if isinstance(raw, dict) else []:
        if name not in BUILT_IN or not isinstance(values, dict):
            continue
        within = ranges(name)
        kept = {
            k: v
            for k, v in values.items()
            if k in within and type(v) is int and within[k][0] <= v <= within[k][1]
        }
        if kept:
            out[name] = {**kept, "saved": str(values.get("saved", "?"))}
    return out


def with_settings(p: Preset, values: dict) -> Preset:
    """``p`` with ``values`` (keys of ``ranges``) in place of its own; other keys are left out."""
    p = replace(p, **{k: v for k, v in values.items() if k in BLADE_RANGES})
    score = {k.removeprefix("score_"): v for k, v in values.items() if k in SCORE_RANGES}
    return replace(p, score=replace(p.score, **score)) if p.score and score else p


def presets() -> dict[str, Preset]:
    """The presets as cuts use them: the built-in ones with the saved changes (data/blade.json) on top."""
    saved = saved_blades()
    return {n: with_settings(p, saved.get(n, {})) for n, p in BUILT_IN.items()}


def save_blade(name: str, **values: int) -> Preset:
    """Save ``values`` (force, speed, depth, passes, and score_force, score_speed, score_depth for a
    preset with a score blade) for preset ``name`` from now on; a value equal to the built-in one
    drops out of the file. Returns the preset as it now cuts."""
    within = ranges(name)
    for k, v in values.items():
        if k not in within:
            raise ValueError(f"{name} has no {say_setting(k)}: it scores no folds")
        lo, hi = within[k]
        if not lo <= v <= hi:
            raise ValueError(f"{say_setting(k)} {v} is outside the Cameo's {lo}-{hi}")
    saved = saved_blades()
    built = BUILT_IN[name]
    mine = {k: v for k, v in {**saved.get(name, {}), **values}.items() if k in within}
    mine = {k: v for k, v in mine.items() if v != setting(built, k)}
    if mine:
        saved[name] = {**mine, "saved": datetime.date.today().isoformat()}
    else:
        saved.pop(name, None)
    _write_blades(saved)
    return presets()[name]


def reset_blade(name: str) -> Preset:
    """Preset ``name`` back to its built-in settings (a new blade)."""
    saved = saved_blades()
    saved.pop(name, None)
    _write_blades(saved)
    return BUILT_IN[name]


def _write_blades(saved: dict[str, dict]) -> None:
    if not saved:
        BLADE_FILE.unlink(missing_ok=True)
        return
    BLADE_FILE.parent.mkdir(parents=True, exist_ok=True)
    BLADE_FILE.write_text(json.dumps(saved, indent=2) + "\n")


def parse_blade_value(key: str, text: str, now: int) -> int:
    """A new ``key`` (force, speed, depth, passes or a score blade's) as typed: a number, or +N / -N
    from ``now``."""
    lo, hi = {**BLADE_RANGES, **SCORE_RANGES}[key]
    text = text.strip()
    try:
        value = now + int(text) if text.startswith(("+", "-")) else int(text)
    except ValueError:
        raise ValueError(f"{say_setting(key)} wants a number ({lo}-{hi}) or +1 / -1, got {text!r}") from None
    if not lo <= value <= hi:
        raise ValueError(f"{say_setting(key)} {value} is outside the Cameo's {lo}-{hi}")
    return value


def cut_at(force: int, speed: int, depth: int) -> str:
    """'force 21 · speed 25 · depth 5'."""
    return f"force {force} · speed {speed} · depth {depth}"


def say_passes(n: int) -> str:
    return f"{n} pass{'' if n == 1 else 'es'}"


def blade_line(p: Preset) -> str:
    """'force 21 · speed 25 · depth 5 · 3 passes', and for a preset with a score blade ', folds scored
    at force 15 · speed 10 · depth 3'."""
    line = f"{cut_at(p.force, p.speed, p.depth)} · {say_passes(p.passes)}"
    return line + (
        f", folds scored at {cut_at(p.score.force, p.score.speed, p.score.depth)}" if p.score else ""
    )


def blade_changes(name: str) -> str | None:
    """What the saved settings change in preset ``name``: 'force 21 (built-in 20), saved 2026-12-13';
    None when it cuts as built in."""
    saved = saved_blades().get(name)
    if not saved:
        return None
    built = BUILT_IN[name]
    changed = ", ".join(
        f"{say_setting(k)} {saved[k]} (built-in {setting(built, k)})" for k in ranges(name) if k in saved
    )
    return f"{changed}, saved {saved['saved']}"


# The 3x3 sheets, by the preset that cuts each, as the operator calls them: "Cut a laminated 3x3", the
# job's headline. A laminated sheet goes by its pouch, whatever paper is in it (glossy photo paper, or
# plain for the test sheet); the others by their paper. The deck box's presets cut no 3x3, so the
# 3x3's paper question leaves them out.
SHEETS = {"laminate": "laminated", "foil": PAPERS["holo"].words, "paper": PAPERS["plain"].words}
# What each preset cuts, for the blade settings menu.
PRESET_WORDS = {
    "laminate": "laminated proxy sheets",
    "paper": "plain paper",
    "foil": "holographic sticker paper",
    "box": "the laminated deck box",
    "window": "a deck box's window, bare 220 gsm",
    "window-cardstock": "a deck box's window, bare cardstock or glossy photo paper; untested",
}


def sheet_name(preset: str) -> str:
    """'a laminated 3x3': the 3x3 printed on the paper ``preset`` cuts."""
    return f"a {SHEETS.get(preset, preset)} 3x3"


def preset_for(paper: str | None) -> str:
    """The blade a sheet printed on ``paper`` (papers.PAPERS) cuts with: foil for holographic sticker
    paper, laminate for everything else (glossy sheets, and the test sheet, both laminated)."""
    known = PAPERS.get(paper or "")
    return known.preset if known else "laminate"


# --- where each kind of sheet lies on the mat --------------------------------------------------------
# The paper's top-left corner on the loaded mat, (right, down) mm from the grid's corner, for each
# kind of sheet, named by the preset that cuts it; --paper-at overrides. The sensor finds the sheet
# within a few millimetres of it and follows it, and after the scan everything is measured from the
# top-left mark. A kind not in PAPER_AT (plain paper, a deck box's bare print before laminating)
# lies with the paper's own corner on the grid's.
#
# A laminated deck box lies with its whole pouch on the tack and the pouch's top-left corner on the
# grid's: a pouch margin left on the mat's untacky border lifts, and a lifted corner misreads its
# mark. The pouch reaches about POUCH_MARGIN past the paper, so the paper's corner lies that far right
# of and below the grid's, and then LAID_SHIFT further: with the margin at 3, the boxes the cut logs
# located from 2026-10-26 to 28 lay 4.5-6.7 mm right and 1.2-3.5 mm down, and their middle puts each
# within 1.6 mm of where the cut reads first (the square's middle reads ink 2.5 mm either way).
POUCH_MARGIN = 3.0
LAID_SHIFT = (2.5, -0.25)


def pouch_at(margin: float = POUCH_MARGIN) -> tuple[float, float]:
    """Where a pouch laid with its corner on the grid's has its paper's corner, (right, down) mm from
    the grid's, ``margin`` the pouch's reach past the paper (deckbox cut --margin)."""
    return round(margin + LAID_SHIFT[0], 3), round(margin + LAID_SHIFT[1], 3)


PAPER_AT = {
    # A laminated 3x3: the middle of where the cut logs found them. On 2026-10-28, the first proxy
    # sheets printed through the PC, all six 3x3 sheets lay 4.2-6.1 mm right of and 0.7-3.4 mm above
    # the grid's corner, and the placement hunted for every one, 50-160 s each; within 1.1 mm right or
    # left and 1.7 mm up or down of this, their squares' middles read ink where it looks first
    # (cameo.driver.check_placement: 2.5 mm either way). Sheets printed from the Mac (until
    # 2026-10-26) lay at the grid's corner, 5 mm off this: the hunt finds those.
    "laminate": (5.0, -1.75),
    # An unlaminated foil 3x3, laid 2.5 mm right of the grid's corner. On the corner itself the 3x3's
    # left marks, 3.5 mm in, leave the blank-paper readings outside them at the sensor's reach
    # (reading.HEAD_LEFT_LIMIT, 1.7 mm in on the mat): on 2026-11-15 the first foil sheet, tacked down
    # on the corner, stopped there on two of six loads, the mat going in up to 0.74 mm further left on
    # a reload.
    "foil": (2.5, 0.0),
    # A laminated deck box, its pouch's corner on the grid's (above).
    "box": pouch_at(),
}


def paper_at(preset: str) -> tuple[float, float]:
    """Where the sheet ``preset`` cuts lies, (right, down) mm from the grid's corner (``PAPER_AT``)."""
    return PAPER_AT.get(preset, (0.0, 0.0))


def blade_settings(p: Preset) -> dict[str, int | None]:
    """A preset's blade as CutOptions takes it: force, speed, depth, passes and the score blade's,
    SCORE_FORCE and SCORE_DEPTH at the cut's speed (None) for a preset without one."""
    s = p.score
    return {
        "force": p.force,
        "speed": p.speed,
        "depth": p.depth,
        "passes": p.passes,
        "score_force": s.force if s else SCORE_FORCE,
        "score_speed": s.speed if s else None,
        "score_depth": s.depth if s else SCORE_DEPTH,
    }


@dataclass
class CutOptions:
    force: int = BUILT_IN["laminate"].force
    speed: int = BUILT_IN["laminate"].speed
    depth: int = BUILT_IN["laminate"].depth
    passes: int = BUILT_IN["laminate"].passes
    x_off: float | None = None  # None = data/cut_offset.json
    y_off: float | None = None
    connection: str = "ble"  # ble | usb
    ble_name: str = "CAMEO 5 ALPHA"
    svg: Path | None = None
    dry_run: bool = False
    # The printed marks (mm). Leg length None = the sheet's: 6 on the 3x3, 9.4 on an --svg sheet.
    reg_length: float | None = None
    reg_thickness: float = 1.0
    # Mark corners' distance from the paper edges (mm). None = the 3x3's, 3.5 from the sides and 9
    # from the top and bottom; an --svg sheet must give it.
    reg_inset: float | None = None
    out_dir: Path = field(default_factory=lambda: ROOT / "output" / "cut")
    # The preset of the 3x3's paper, which names its session log and headline ("laminate-3x3.<time>",
    # "a laminated 3x3"), and the run.json's name when one was read (--run), logged with the job.
    paper: str = "laminate"
    run: str | None = None
    probe: bool = False  # scan and query the machine, cut nothing (see cameo.driver.probe)
    sense: bool = False  # scan, then read the marks back with the sensor; cut nothing (cameo.sensing)
    check: bool = True  # read the marks with the sensor before and after the scan; stop on a misread
    # "sensor": the driver's own a2 survey, no scan (cameo.driver.cut); "scan": TB123, the fallback
    register: str = "sensor"
    diagnose: bool = False  # read across every mark before any scan and say what they show; cut nothing
    proof: bool = False  # a proof cut around a printed target after the scan; the job waits for y / r / q
    # The sheet's proof targets' centres (page mm, y down) and side: None = the layout's, which an
    # --svg sheet doesn't have. The first proof_from are cut already: a run on this sheet that cuts
    # one moves it on, so a retry takes the next (cameo.proof).
    proof_targets: list[tuple[float, float]] | None = None
    proof_target_size: float | None = None
    proof_from: int = 0
    proof_blade: tuple[int, int, int] | None = None  # (force, speed, depth); None = cameo.proof.BLADE
    proof_cross: bool = True  # an X across each proof square as well as its edge
    scan_starts: list[tuple[float, float]] | None = None  # (top, left) mm; None = the driver's defaults
    # (right, down) mm: the paper's corner from the grid's (cli.cut_flow: the preset's, PAPER_AT)
    paper_at: tuple[float, float] = (0.0, 0.0)
    printed_marks: dict | None = None  # run.json's marks: what the sheet printed, compared with the layout
    # The SVG's scored lines (cameo.geometry.SCORE), cut first in one pass; False leaves them out.
    scores: bool = True
    score_force: int = SCORE_FORCE
    score_speed: int | None = None  # None = the cut's speed
    score_depth: int = SCORE_DEPTH
    pass_by_pass: bool = False  # every path once, then every path again, `passes` times
    sheet: int = 1  # which sheet of the batch this is, for the operator
    # The 3x3's slots to cut, 1 to 9, rows from the top, each left to right; None = all of them.
    # For a sheet whose cut went wrong part way (the blade caught and the sheet moved).
    slots: tuple[int, ...] | None = None


def scan_starts(o: CutOptions, frame) -> tuple[list[tuple[float, float]], str]:
    """The starts to try in order, and where the first came from: ``--scan-start`` as given (it is
    in the loaded mat's frame already), else the one start 2 mm or more into the square, moved
    with the paper (``driver.default_start``). TB123's area search covers the millimetre or two the
    marks move from one load to the next."""
    from .cameo import driver

    if o.scan_starts:
        return o.scan_starts, "--scan-start"
    top, left = driver.default_start(frame)
    return [(top, left)], f"{top - frame.on_mat(frame.top, 0)[0]:g} mm into the square"


SLOTS_HELP = "1 2 3 / 4 5 6 / 7 8 9: rows from the top-left, each left to right"


def parse_slots(text: str, cards: int = layout.NOMINAL_CARDS) -> tuple[int, ...]:
    """'5-9', '1,4,7', '1 4 7' or '2, 5-6' -> the slots in order, each once. ValueError says what is
    wrong, for the operator."""
    out: set[int] = set()
    for part in text.replace(",", " ").split():
        lo, sep, hi = part.partition("-")
        try:
            a, b = int(lo), int(hi) if sep else int(lo)
        except ValueError:
            raise ValueError(f"{part!r} is not a slot or a range like 5-9") from None
        if a > b:
            raise ValueError(f"{part!r} runs backwards: write {b}-{a}")
        if a < 1 or b > cards:
            raise ValueError(f"the sheet has {cards} slots ({SLOTS_HELP}): no slot {a if a < 1 else b}")
        out.update(range(a, b + 1))
    if not out:
        raise ValueError(f"no slots given ({SLOTS_HELP})")
    return tuple(sorted(out))


def read_cut_offset(path: Path = CUT_OFFSET_FILE) -> tuple[float, float]:
    """(x_mm, y_mm) from data/cut_offset.json; (0, 0) when absent. Positive shifts cuts right/down."""
    try:
        cfg = json.loads(path.read_text())
    except (OSError, ValueError):
        return 0.0, 0.0
    return float(cfg.get("x_mm", 0)), float(cfg.get("y_mm", 0))


def with_inset(geom: layout.Geometry, inset: float) -> layout.Geometry:
    """The same page with its marks moved to ``inset`` mm from every paper edge."""
    return replace(
        geom,
        reg_inset_mm=inset,
        reg_x_mm=round(geom.page_w_mm - 2 * inset, 3),
        reg_y_mm=round(geom.page_h_mm - 2 * inset, 3),
        reg_inset_y_mm=None,
    )


def svg_geometry(svg: Path) -> layout.Geometry:
    """An --svg sheet's page, the SVG's own size; ``with_inset`` puts its marks where --reg-inset says."""
    from .cameo import geometry

    try:
        w, h = (round(v, 3) for v in geometry.page_mm(svg))
    except ValueError as e:
        raise CutError(str(e), stage="job") from e
    return layout.Geometry(
        cards=0,
        page_w_mm=w,
        page_h_mm=h,
        reg_inset_mm=0.0,
        reg_x_mm=w,
        reg_y_mm=h,
        cut_bbox_mm=(0.0, 0.0, w, h),
    )


def marks_mismatch(printed: dict, geom: layout.Geometry, reg_length: float | None = None) -> str | None:
    """Why this checkout can't cut a sheet whose run.json says it printed ``printed`` marks, or None
    when the layout here puts them where the sheet has them. A sheet and the cut that reads it must
    come from the same layout: on 2026-11-01 a stale checkout printed eight sheets with marks 3.5 mm
    from every edge, and a current one cut them as 9 mm from the top and bottom."""
    here = {"inset": geom.reg_inset_mm, "inset_y": geom.reg_inset_y_mm, "length": geom.reg_length_mm}
    keys = ("inset", "inset_y") if reg_length is not None else ("inset", "inset_y", "length")

    def differs(a, b) -> bool:
        return (a is None) != (b is None) or (a is not None and b is not None and abs(a - b) > 0.05)

    bad = [k for k in keys if k in printed and differs(printed[k], here[k])]
    if not bad:
        return None

    def say(m: dict) -> str:
        y = m.get("inset_y")
        return f"{m['inset']:g} mm from the sides, {m['inset'] if y is None else y:g} from the top and bottom, legs {m['length']:g} mm"

    return (
        f"this sheet was printed with its marks {say(printed)}, and this checkout's layout puts them "
        f"{say(here)}: the machine that built it and this one run different versions. Update the one that "
        "is behind (git pull, and the engine's) and rebuild the sheet, or cut it as printed with "
        "--reg-inset and --reg-length"
    )


def frame_of(
    geom: layout.Geometry,
    reg_length: float | None = None,
    reg_thickness: float = 1.0,
    paper_at: tuple[float, float] = (0.0, 0.0),
    targets: tuple = (),
):
    """The printed marks as the machine is told them (``session.Frame``), from a layout's geometry;
    ``reg_length`` None = the layout's leg length, ``paper_at`` where the paper sits on the mat,
    ``targets`` the proof targets the rounds can take (``sheet_targets``)."""
    from .cameo import session

    return session.Frame(
        page_w=geom.page_w_mm,
        page_h=geom.page_h_mm,
        inset=geom.reg_inset_mm,
        width=geom.reg_x_mm,
        height=geom.reg_y_mm,
        length=geom.reg_length_mm if reg_length is None else reg_length,
        thickness=reg_thickness,
        inset_y=geom.reg_inset_y_mm,
        paper_at=paper_at,
        targets=targets,
    )


def sheet_targets(o: CutOptions, geom: layout.Geometry) -> tuple:
    """The proof targets printed on the sheet, numbered in the order the rounds take them, less the
    first ``proof_from``: ``--proof-target``'s, else the layout's (layouts.json), which an --svg sheet
    doesn't have, since the engine didn't print it."""
    from .cameo import proof

    if o.proof_targets is not None:
        centres, size = o.proof_targets, o.proof_target_size or proof.SIZE
    elif o.svg is None:
        centres, size = geom.proof_targets, o.proof_target_size or geom.proof_target_mm or proof.SIZE
    else:
        centres, size = (), proof.SIZE
    return proof.targets(centres, size, o.proof_cross)[o.proof_from :]


def no_targets(o: CutOptions, geom: layout.Geometry) -> str:
    """Why --proof has no target to cut on this sheet, for the message."""
    printed = len(o.proof_targets if o.proof_targets is not None else () if o.svg else geom.proof_targets)
    if printed:
        return (
            f"all {printed} proof targets on this sheet are cut already (--proof-from {o.proof_from}): "
            "cut it without --proof; the sensor check still reads every mark"
        )
    if o.svg is not None:
        return (
            f"{o.svg.name} has no proof targets: give each one printed on the sheet as --proof-target X,Y "
            "(its centre, page mm from the top-left corner), or cut without --proof"
        )
    return "this checkout's 3x3 layout prints no proof targets: cut without --proof"


def ble_scan() -> int:
    from .cameo.transport import BleTransport

    found = BleTransport.discover()
    print(f"Found {len(found)} Bluetooth LE device(s):")
    for address, name in found:
        print(f"    {address}   {name or '(unnamed)'}")
    return 0


def check(o: CutOptions) -> None:
    """Refuse options that can't describe a printed sheet: an --svg sheet says where its marks are."""
    if o.svg is not None and o.reg_inset is None:
        raise CutError(
            f"--svg {o.svg.name} needs --reg-inset: its marks' distance from the paper edges in mm",
            stage="job",
        )
    if o.register not in ("scan", "sensor"):
        raise CutError(f"--register wants 'scan' or 'sensor', got {o.register!r}", stage="job")
    if o.register == "sensor" and not o.check:
        raise CutError(
            "--register sensor reads the marks with the sensor, so it can't go with --no-check", stage="job"
        )
    if o.slots is not None and o.svg is not None:
        raise CutError(
            f"--slots picks cards on the 3x3 sheet; {o.svg.name}'s paths have no slots", stage="job"
        )


def run_cut(o: CutOptions) -> int:
    from .cameo import driver, protocol, session
    from .cameo.transport import TransportError

    check(o)
    o.out_dir.mkdir(parents=True, exist_ok=True)

    # 1. Cut geometry from the card-maker's own layout engine (same source as the PDF).
    if o.svg is None:
        name, called = f"{o.paper}-3x3", sheet_name(o.paper)
        svg = o.out_dir / f"{name}.svg"
        geom = layout.build_cut_svg(svg, o.slots)
    else:
        if not o.svg.is_file():
            raise CutError(f"SVG not found: {o.svg}", stage="job")
        svg, name = o.svg, o.svg.stem
        called = name
        geom = svg_geometry(svg)
    if o.reg_inset is not None:
        geom = with_inset(geom, o.reg_inset)
    elif o.printed_marks:
        mismatch = marks_mismatch(o.printed_marks, geom, o.reg_length)
        if mismatch:
            raise CutError(mismatch, stage="job")

    # 2. The machine's fixed cut offset, measured with deckbox's calibration sheets (pnpm calib).
    cfg_x, cfg_y = read_cut_offset()
    bias = (cfg_x if o.x_off is None else o.x_off, cfg_y if o.y_off is None else o.y_off)

    targets = sheet_targets(o, geom) if o.proof else ()
    if o.proof and not targets and not (o.probe or o.sense or o.diagnose):
        raise CutError(no_targets(o, geom), stage="job")
    frame = frame_of(geom, o.reg_length, o.reg_thickness, o.paper_at, targets)
    try:
        blade = protocol.Blade(o.force, o.speed, o.depth)
        score = None
        if o.scores:
            speed = o.speed if o.score_speed is None else o.score_speed
            score = protocol.Blade(o.score_force, speed, o.score_depth)
        job = driver.plan(svg, frame, blade, o.passes, bias, score, o.pass_by_pass)
    except (ValueError, session.CutError) as e:
        raise CutError(str(e), getattr(e, "detail", None), stage="job") from e
    starts, origin = scan_starts(o, frame)
    via = "nothing (dry run)" if o.dry_run else o.connection
    top, left = starts[0]
    more = f"; a miss tries {len(starts) - 1} more around it" if len(starts) > 1 else ""
    follows = ", moved to where the sensor finds the square" if o.check and not o.dry_run else ""
    what = f"{geom.cards} cards" if o.svg is None else svg.name
    if o.slots is not None:
        what = f"slot{'s' if len(o.slots) > 1 else ''} {layout.say_slots(o.slots)} of {geom.cards}"
    settings = [
        (f"{what} (3x3)" + (f", run.json of {o.run}" if o.run else ""))
        if o.svg is None
        else f"{name}: {what}",
        "3-mark registration (marks inset "
        + f"{frame.inset:g} mm"
        + ("" if frame.inset_y is None else f", {frame.inset_y:g} mm top and bottom")
        + f", {frame.width:g} x {frame.height:g} mm apart, {frame.length:g} x {frame.thickness:g} mm)",
        f"{cut_at(o.force, o.speed, o.depth)} · {say_passes(o.passes)}"
        + (", pass by pass" if o.pass_by_pass else "")
        + f" · offset x={bias[0]:g}mm y={bias[1]:g}mm · via {via}",
    ]
    if job.scores:
        b = job.score_blade
        settings.append(
            f"{len(job.scores)} scored line(s) first: {cut_at(b.force, b.speed, b.depth)} · one pass"
        )
    settings.append(f"scan starts at ({top:g}, {left:g}) mm, {origin}{follows}{more}")
    # One log per run: a batch of sheets used to overwrite it, losing the runs before a bad one.
    stamp = time.strftime("%Y%m%d-%H%M%S")
    log_path = o.out_dir / f"{name}.{stamp}.session.jsonl"
    for n in range(2, 100):  # two runs in one second: the second gets a name of its own
        if not log_path.exists():
            break
        log_path = o.out_dir / f"{name}.{stamp}-{n}.session.jsonl"
    log = session.SessionLog(log_path, echo=tell.line)
    log("versions", **freshness.versions())  # what cut this sheet, for when a cut goes wrong
    head = headline(o, called, what, bool(job.scores))
    log("job", headline=head, settings=settings, **({"run": o.run} if o.run else {}))
    tell.headline(head, "\n".join(settings))
    if not o.scores:
        from .cameo import geometry

        uncut = len(geometry.load_kinds(svg)[1])
        if uncut:
            tell.line(f"{uncut} fold line(s) left unscored (--no-scores)")
    proof_blade = proof_blade_of(o)
    if o.proof and targets:
        b, first = proof_blade, targets[0]
        tell.line(
            f"A proof cut comes first, on target {first.number}",
            detail=f"proof: {len(targets)} target(s) left on the sheet, {first.size:g} mm, the first at "
            f"{first.x:g}, {first.y:g} mm; each cut one pass at {cut_at(b.force, b.speed, b.depth)}",
        )
    if o.dry_run and not (o.probe or o.sense or o.diagnose):
        tell.line(
            "Dry run: no machine, so nothing reads the marks; the transcript is the Cameo's own scan",
            detail="the mark check and the sensor's registration need the machine's sensor",
        )
    start_from = o.proof_from
    progress = session.Progress()  # how far the job's own cut gets, for a stop part way
    t = None
    try:
        t = driver.open_transport(o.connection, o.ble_name, log, o.dry_run)
        if o.probe:
            report = driver.probe(frame, t, log, starts)
            print(probe_table(report["replies"]))
            tell.done("Probe done", f"log {log_path}")
            return 0
        if o.diagnose:
            seen, flat = driver.diagnose(frame, t, log)
            print(diagnose_report(seen, frame, flat))
            tell.done("Diagnose done", f"log {log_path}")
            return 0
        if o.sense:
            from .cameo import sensing

            report = driver.sense(frame, t, log, starts, sensing.profiles(frame))
            print(sense_table(report["readings"]))
            tell.done("Sensing done", f"log {log_path}")
            return 0
        confirm = None
        if o.proof:
            confirm = dry_confirm if o.dry_run else ask_operator

        def cut_target(target) -> None:  # a retry on this sheet takes the next one
            o.proof_from = target.number

        result = driver.cut(
            job,
            t,
            log,
            starts,
            confirm,
            check=o.check and not o.dry_run,
            register="scan" if o.dry_run else o.register,
            proof_blade=proof_blade,
            on_target=cut_target,
            progress=progress,
        )
    except (session.CutError, TransportError) as e:
        lost = isinstance(e, TransportError)
        # The 3x3's slots the job cuts, and those the machine is known to have finished.
        slots = None if o.svg is not None else (o.slots or tuple(range(1, geom.cards + 1)))
        finished = None
        if slots is not None and geom.slot_centres:
            finished = slots_cut(job.lines, progress.done, geom.slot_centres)
        msg = str(e)
        if lost and t is not None:  # connected, then lost: a Cameo that went off, or out of reach
            msg = lost_message(o.connection, progress.sent, finished, slots)
        elif isinstance(e, session.Interrupted) and progress.sent:
            msg = f"{msg.rstrip('.')}: {say_cut(finished, slots)}.\nLoad the sheet again, then choose what to cut."
        elif isinstance(e, session.Interrupted):  # in the proof cut, before any of the job
            why = "the mat came out" if e.state == "unloaded" else f"it says {e.state}"
            msg = f"The Cameo stopped during the proof cut ({why}): nothing else was cut.\nLoad the sheet again."
        note = "" if o.proof_from == start_from else proof_note(o)
        detail = "; ".join(filter(None, (str(e) if msg != str(e) else None, getattr(e, "detail", None))))
        log("error", msg=msg, **({"detail": detail} if detail else {}), sent=progress.sent, finished=finished)
        left = None
        if progress.sent and finished and slots is not None:
            left = tuple(n for n in slots if n not in finished)
        raise CutError(
            f"{msg}{note}",
            detail or None,
            log_path,
            stage="cut" if progress.sent else "machine",
            lost=lost,
            left=left,
            scored=progress.scored,
            sensor_missing=getattr(e, "sensor_missing", False),
        ) from e
    finally:
        log.close()
    x0, y0, x1, y1 = result.extent
    spans = f"cut spans x {x0:.2f}..{x1:.2f}, y {y0:.2f}..{y1:.2f} mm from the top-left mark"
    if o.dry_run:
        transcript = o.out_dir / f"{name}.cmds"
        transcript.write_bytes(bytes(t.sent))
        tell.done("Dry run OK", f"{spans}\ntranscript {transcript}\nsession log {log_path}")
        return 0
    tell.done(f"Sheet {o.sheet} cut", spans)
    if job.scores:
        tell.line("Its folds are scored: another pass by hand wants --no-scores, or they are scored again")
    return 0


def slots_cut(lines: list, done: int, centres: tuple[tuple[float, float], ...]) -> tuple[int, ...]:
    """The slots whose every line is among the first ``done`` of the job's ``lines`` (the machine
    finished them, ``session.Progress``): each line is the card whose centre is nearest its own."""

    def slot(line) -> int:
        x0, y0, x1, y1 = line.bbox()
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        return 1 + min(
            range(len(centres)), key=lambda i: (centres[i][0] - cx) ** 2 + (centres[i][1] - cy) ** 2
        )

    of = [slot(line) for line in lines]
    return tuple(sorted(n for n in set(of) if all(i < done for i, m in enumerate(of) if m == n)))


def say_cut(finished: tuple[int, ...] | None, slots: tuple[int, ...] | None) -> str:
    """What a stop part way through the cut left cut, from the slots known finished: 'slots 1-4 are
    cut, 5-9 aren't'. ``finished`` None (an --svg sheet's paths have no slots): 'part of the sheet is cut'."""
    if finished is None or slots is None:
        return "part of the sheet is cut"
    if not finished:
        return "no card is cut whole yet"
    left = [n for n in slots if n not in finished]
    cut = f"slot{'s' if len(finished) > 1 else ''} {layout.say_slots(finished)} {'are' if len(finished) > 1 else 'is'} cut"
    if not left:
        return "every card is cut"
    return f"{cut}, {layout.say_slots(left)} {'aren' if len(left) > 1 else 'isn'}'t"


def lost_message(
    connection: str, started: bool, finished: tuple[int, ...] | None, slots: tuple[int, ...] | None
) -> str:
    """The stop when the Cameo stops answering once connected: switched off, or the link gone. What
    was cut, from the cut's own progress, and what to do. After a power-off the mat is out and the
    carriage rehomes, so the sheet is registered again whatever comes next."""
    link = "Bluetooth dropped" if connection == "ble" else "the USB cable came out"
    if not started:
        return (
            f"Lost the connection to the Cameo: it went off, or {link}. Nothing was cut.\n"
            "Switch it on (off and on, if it stayed on) and load the sheet."
        )
    return (
        f"Lost the connection to the Cameo part way through the cut: {say_cut(finished, slots)}.\n"
        f"It went off, or {link}: switch it on (off and on, if it stayed on) and load the sheet again."
    )


def headline(o: CutOptions, name: str, what: str, scored: bool) -> str:
    """The job in a line: 'Cutting a laminated 3x3, sheet 2: 9 cards, laminate blade, 3 passes'."""
    if o.probe or o.sense or o.diagnose:
        mode = "Probing" if o.probe else "Sensing" if o.sense else "Diagnosing"
        return f"{mode} {name}: the marks are read, nothing is cut"
    at = f"force {o.force}, speed {o.speed}, depth {o.depth}"
    preset = next(
        (n for n, p in presets().items() if (p.force, p.speed, p.depth) == (o.force, o.speed, o.depth)), None
    )
    if preset is None:
        blade = f"blade at {at}"
    else:
        b = BUILT_IN[preset]
        built = (b.force, b.speed, b.depth) == (o.force, o.speed, o.depth)
        blade = f"{preset} blade" if built else f"{preset} blade as saved, {at}"
    passes = say_passes(o.passes)
    extra = (", pass by pass" if o.pass_by_pass else "") + (", folds scored first" if scored else "")
    job = f"{name}: {what}" if o.dry_run else f"{name}, sheet {o.sheet}: {what}"
    return f"{'Dry run of' if o.dry_run else 'Cutting'} {job}, {blade}, {passes}{extra}"


def proof_blade_of(o: CutOptions):
    """The proof cut's blade: ``--proof-blade``'s, else cameo.proof.BLADE."""
    from .cameo import proof, protocol

    return proof.BLADE if o.proof_blade is None else protocol.Blade(*o.proof_blade)


def proof_note(o: CutOptions) -> str:
    """How far this sheet's proof targets are cut, for a rerun on it."""
    n = o.proof_from
    which = "proof target 1 on this sheet is" if n == 1 else f"proof targets 1-{n} on this sheet are"
    return f"\nNote: {which} cut, so a rerun on it by hand takes --proof-from {n}."


def wait_for_next_sheet(
    o: CutOptions,
    interrupted: Callable[[float], bool],
    seen: Callable[[str], None] | None = None,
    reconnect: bool = False,
) -> bool:
    """Connect and watch the mat: True once it has been unloaded and loaded again, False when
    ``interrupted`` (called between polls with the wait in seconds) returns True. ``seen`` hears the
    mat's state as it changes (driver.wait_for_reload), and "off" while the Cameo can't be reached.
    With ``reconnect``, a Cameo that can't be reached or goes away is looked for again until it
    answers (switched off and on, it comes back with the mat out, which counts as the unload);
    without it, that is a CutError."""
    from .cameo import driver, session
    from .cameo.transport import TransportError

    log = session.SessionLog(None)
    while True:
        try:
            t = driver.open_transport(o.connection, o.ble_name, log, o.dry_run, quick=reconnect)
        except TransportError as e:
            if not reconnect:
                raise CutError("Can't watch the mat for the next sheet", str(e)) from e
            if seen:
                seen("off")
            if interrupted(1.0):
                return False
            continue
        try:
            return driver.wait_for_reload(t, log, interrupted, seen=seen)
        except TransportError as e:
            if not reconnect:
                raise CutError("Can't watch the mat for the next sheet", str(e)) from e
            if seen:
                seen("off")
        finally:
            t.close()


PROOF_HELP = """\
The proof cut is down: the blade has traced the edge of the small black square named
above, one of the proof targets printed with the marks, and unless --no-proof-cross (the foil
preset's default) crossed it with an X corner to corner. Lift the lid and look at it (tilt it
toward a light: an X shows as light lines across the black). Registered right, the cut runs along
the edge of the black all round and an X's arms end in the square's corners. Registered off, white
shows between the black and the cut on one side and the cut runs inside the black on the other:
the width of the white is how far off, its side which way. A kiss cut's square peels off: look at
its edge and the backing under it.
    y  the cut on the square's edge all round: cut the job
    r  white between the black and the cut: scan the marks again (the next round cuts the next square)
    q  stop: nothing more is cut, the head goes home"""


def ask_operator(round_: int, rescan: bool, tick: Callable[[], None] = lambda: None) -> str:
    """Asked on the terminal between the proof cut and the cut (cameo.driver.prove), or answered on
    stdin by the deck box. ``tick`` polls the machine about once a second while the answer is awaited,
    on this thread, so a Cameo that goes off stops the wait and leaves nothing reading the terminal."""
    if round_ == 0:
        print(PROOF_HELP)
    else:
        print(f"Round {round_ + 1}'s proof cut went on the next square: look at that one.")
    choices = "y/r/q" if rescan else "y/q"
    while True:
        print(f"The cut on the square's edge all round? [{choices}] ", end="", flush=True)
        a = _answer(tick).strip().lower()[:1]
        if a in ("y", "q") or (rescan and a == "r"):
            return a


def _answer(tick: Callable[[], None], every_s: float = 1.0) -> str:
    """The next line on stdin, ``tick()`` every ``every_s`` s until it comes. EOFError once stdin is closed."""
    while True:
        ready, _, _ = select.select([sys.stdin], [], [], every_s)
        if ready:
            line = sys.stdin.readline()
            if not line:
                raise EOFError
            return line
        tick()


def dry_confirm(round_: int, rescan: bool, tick: Callable[[], None] = lambda: None) -> str:
    tell.line("Dry run: the proof cut answered y")
    return "y"


def probe_table(replies: dict[str, list[str | None]]) -> str:
    rows = [f"{'query':6} {'before scan':24} {'after scan':24}"]
    for q, (before, after) in replies.items():
        mark = "  <- changed" if before != after else ""
        rows.append(f"{q:6} {before!s:24} {after!s:24}{mark}")
    return "\n".join(rows)


def sense_table(readings) -> str:
    """Each profile's readings in order: offset (mm from the line it crosses), level, a bar."""
    rows, last = [], None
    for pt, level in readings:
        if pt.profile != last:
            rows.append(f"{pt.profile}:")
            last = pt.profile
        bar = "#" * round((level or 0) / 255 * 40)
        rows.append(f"  {pt.offset:+6.2f} mm  {'?' if level is None else level:>4}  {bar}")
    return "\n".join(rows)


def diagnose_report(seen, frame, flat=None) -> str:
    """Which reading the rows were read with, the verdict (with ``flat``, the blank paper beside the marks
    too), then each row: where the mark is (+ right or down), its peak, the paper beside it, and the
    readings as bars, the ink the longer on either reading."""
    from .cameo import sensing

    at = "" if frame.paper_at == (0, 0) else f", the paper's corner {frame.placed()}"
    how = (
        "read with the sensor's fast reading (a2: ink reads low, paper high), as a cut finds the marks"
        if any(s.scale is sensing.A2_SCALE for s in seen)
        else "read with TB63, the slow reading (ink reads high): this Cameo's fast reading (a2) didn't open"
    )
    rows = [f"Before any scan, in the loaded mat's frame (page mm{at}), {how}:"]
    rows += [f"  {line}" for line in sensing.verdict(seen, frame, flat)]
    for s in seen:
        where = "no clear mark" if s.shift is None else f"{s.shift:+.2f} mm"
        paper = "?" if s.paper_range is None else f"{s.paper_range[0]}-{s.paper_range[1]}"
        rows.append(f"{s.row.mark}, {s.row.what}: {where}, peak {s.peak}, paper {paper}")
        for pt, level in zip(s.row.points, s.levels, strict=True):
            # the bar is the ink: TB63 reads it high (to 255), a2 low (paper to 616)
            ink = (
                (level or 0) / 255
                if s.scale is sensing.TB63
                else (616 - (616 if level is None else level)) / 616
            )
            bar = "#" * round(ink * 40)
            rows.append(f"  {pt.offset - s.row.middle:+5.2f} mm  {'?' if level is None else level:>4}  {bar}")
    return "\n".join(rows)
