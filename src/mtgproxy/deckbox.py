"""The paper deck box: a sheet the deck box workbench printed, cut here from the bare print to the box.

The workbench (formeriet, apps/paper-deck-box) designs a box, prints its A4 landscape sheet through
the PC and hands the printed sheet over with ``mtg-proxy deckbox add``: the box's cut file, the
window's when its front has one, where its marks are, the proof targets it printed and the paper it
went through. Everything after that is here (docs/deck-box.md is the runbook): the window cut on
the bare print, the box cut after laminating, proof cuts and one more pass, each through the cut
loop proxy sheets use (cli.cut_flow).

Each ``add`` is one printed sheet, in its own folder under output/deck-boxes named
``<name>.<date>-<time>``: copies of its cut files (box.svg, window.svg), so a later change in the
workbench can't change how a printed sheet cuts, and sheet.json, which says what the sheet is and
how far it has got (``Sheet``). A reprint is a new ``add``, with every proof target uncut.

Blades: the box cuts with the ``box`` preset on the stock it was found on, 220 gsm in an 80 µm
pouch, and with a blade worked out from that preset on any other (``laminated_blade``); the
window cuts with the ``window`` preset on the bare 220 gsm print (``window_blade``). Both are
cutting presets, so a change saved for a dull blade (the Blade settings menu, ``mtg-proxy blade
box --force +1``) moves them as it moves the proxy sheets'.
"""

from __future__ import annotations

import json
import math
import re
import shutil
import xml.etree.ElementTree as ET
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path

from . import cutting
from .paths import deck_boxes

SHEET_FILE = "sheet.json"
BOX_SVG = "box.svg"
WINDOW_SVG = "window.svg"
SVG_NS = "http://www.w3.org/2000/svg"


class DeckBoxError(Exception):
    """A sheet that can't be handed over or cut as asked; the message says why and what to do."""


# --- the sheet's frame ----------------------------------------------------------------------------
# The workbench's sheet: A4 landscape, 3-mark registration (the 5 mm square top-left, L marks
# top-right and bottom-left) with 9.4 mm legs, as mtg-proxy cut takes an --svg sheet, at ``inset``
# mm from the paper's edges (5 on the art sheet). Nothing prints within 4 mm of a mark.
LEG_MM = 9.4
INSET_RANGE = (3.0, 30.0)  # cut --reg-inset's
TARGET_SIZE_RANGE = (1.0, 10.0)  # cut --proof-target-size's
SAFE_NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")

# The papers the workbench prints on (print --paper), and what each weighs: plain copier paper,
# the proxies' glossy photo paper, Epson Premium Glossy (the deck box's own).
PRINT_PAPERS = ("plain", "glossy", "premium")
PAPER_GSM = {"plain": 80, "glossy": 135, "premium": 220}
PAPER_WORDS = {"plain": "plain paper", "glossy": "glossy photo paper", "premium": "Premium Glossy"}

# --- where the sheet lies on the mat ----------------------------------------------------------------
# A laminated sheet goes on the mat with the whole pouch on the tack and the pouch's top-left corner
# on the grid's: a pouch margin left on the mat's untacky border lifts, and a lifted corner misreads
# its mark. The pouch reaches about POUCH_MARGIN past the paper, so the paper's corner lies that far
# right of and below the grid's, and then LAID_SHIFT further: with the margin at 3, the boxes the cut
# logs located from 2026-10-26 to 28 lay 4.5-6.7 mm right and 1.2-3.5 mm down, and their middle puts
# each within 1.6 mm of where the cut reads first (the square's middle reads ink 2.5 mm either way).
# The bare print (the window cut) lies with the paper's own corner on the grid's.
POUCH_MARGIN = 3.0
MARGIN_RANGE = (0.0, 8.0)
LAID_SHIFT = (2.5, -0.25)


def paper_at(margin: float = POUCH_MARGIN) -> tuple[float, float]:
    """Where a laminated sheet's paper corner lies, (right, down) mm from the grid's (cut --paper-at)."""
    return round(margin + LAID_SHIFT[0], 3), round(margin + LAID_SHIFT[1], 3)


# --- the box's blade -------------------------------------------------------------------------------
# The folds are 3.5 mm dashes stroked #00ff00, scored first in one pass of their own: force 15 and
# depth 3 cut the top film and left the sheet whole on Orah's and Rocco's 220 gsm boxes
# (2026-10-26), at speed 10 since Rocco's (the dashes are short, so the blade's ups and downs take
# most of the pass; 134 of them at speed 4 still took minutes). The outline and slits then get the
# full blade, the ``box`` preset (cutting.BUILT_IN).
BOX_SCORE = {"score_force": 15, "score_depth": 3, "score_speed": 10}


@dataclass(frozen=True)
class Laminated:
    """A laminated sheet's stock: the paper's weight and the thickness of each of the pouch's films."""

    paper_gsm: int
    laminate_um: int


BOX_STOCK = Laminated(paper_gsm=220, laminate_um=80)  # what the box preset was found on
GSM_RANGE = (60, 400)
UM_RANGE = (25, 250)
# Glossy photo paper's thickness per g/m²: Epson gives Premium Glossy as 0.27 mm at 255 g/m².
PAPER_UM_PER_GSM = 270 / 255
# The thickest sandwich the AutoBlade has cut through, mm, and the thinnest it hasn't: 220 gsm in
# 80 µm went through; 220 gsm in 125 µm (0.48 mm) didn't, in 6 passes at force 33 and depths 7
# and 9 (Gisa, 2026-11-01). Depth wasn't short (the AutoBlade reaches 0.1 mm a step); force was:
# tool holder 1 is rated at 300 gf, force 33 is its top, and force 38 made the carriage skip.
THROUGH_MM = 0.39
SHORT_MM = 0.48


def sandwich_mm(s: Laminated) -> float:
    """The laminated sheet's thickness, mm: the paper and both films."""
    return (s.paper_gsm * PAPER_UM_PER_GSM + 2 * s.laminate_um) / 1000


@dataclass(frozen=True)
class Blade:
    force: int
    speed: int
    depth: int
    passes: int
    sandwich: float  # mm
    measured: bool  # the stock the box preset was found on
    beyond: bool  # past what the AutoBlade cuts through

    def line(self) -> str:
        return cutting.blade_line(cutting.Preset(self.force, self.speed, self.depth, self.passes))


def laminated_blade(stock: Laminated, base: cutting.Preset | None = None) -> Blade:
    """The box's blade on ``stock``, from ``base`` (the box preset as it cuts now, saved changes
    included) on BOX_STOCK. Force limits the cut (at force 20, depths 7-9 all stopped short), so
    another stock keeps the force and speed; a thicker one gets the passes the base's rate per pass
    needs, and a depth step for each 0.1 mm more so the blade reaches the bottom film; a thinner one
    keeps the passes at a shallower depth. Only BOX_STOCK is measured: anything else is this
    extrapolation, and its first cut wants a corner lifted before the mat comes out."""
    base = base or cutting.presets()["box"]
    t, t0 = sandwich_mm(stock), sandwich_mm(BOX_STOCK)
    pass_mm = t0 / base.passes
    passes = min(8, max(base.passes, math.ceil(t / pass_mm - 1e-9)))
    depth = min(10, max(1, base.depth + math.floor((t - t0) / 0.1 + 0.5)))
    return Blade(
        force=base.force,
        speed=base.speed,
        depth=depth,
        passes=passes,
        sandwich=t,
        measured=stock == BOX_STOCK,
        beyond=t >= SHORT_MM - 0.01,
    )


def blade_notes(b: Blade) -> list[str]:
    """What the operator should know about a box blade before the cut: nothing on the measured stock."""
    if b.beyond:
        return [
            f"A {b.sandwich:.2f} mm sandwich is past what the AutoBlade cuts through: 220 gsm in 125 µm "
            "stopped in its bottom film after 6 passes at force 33 (2026-11-01). Use thinner pouches, "
            "or finish it with a knife."
        ]
    if not b.measured:
        return [
            f"{b.line()} for a {b.sandwich:.2f} mm sandwich is worked out from 220 gsm in 80 µm and "
            "has never cut: lift a corner before you unload, and one more pass if it holds on."
        ]
    return []


# --- the window's blade ------------------------------------------------------------------------------
# The window is cut from the bare print before laminating, so the two films seal to each other
# across the hole. The stock it is cut on: the ``window`` preset for 220 gsm Premium Glossy (cut
# Tatyova's window out clean, 2026-11-11); the ``paper`` preset for plain paper (made for 80 gsm, it
# probably won't cut 220 gsm through); cardstock (and glossy photo paper) deeper and firmer than the
# paper preset, two passes, a guess that hasn't cut a window.
WINDOW_STOCKS = ("220", "cardstock", "paper")
WINDOW_STOCK_FOR = {"premium": "220", "glossy": "cardstock", "plain": "paper"}
STOCK_WORDS = {
    "220": "220 gsm Premium Glossy",
    "cardstock": "cardstock or glossy photo paper",
    "paper": "plain paper",
}
CARDSTOCK = {"force": 20, "depth": 3, "passes": 2}  # on the paper preset


def window_blade(stock: str) -> tuple[str, dict]:
    """The window cut's preset on ``stock`` and the flags given over it."""
    if stock not in WINDOW_STOCKS:
        raise DeckBoxError(f"the window's stock is one of {', '.join(WINDOW_STOCKS)}, got {stock!r}")
    return {"220": ("window", {}), "cardstock": ("paper", CARDSTOCK), "paper": ("paper", {})}[stock]


def window_line(stock: str) -> str:
    """'force 33 · speed 4 · depth 3 · 2 passes, the window blade': how the window cuts on ``stock`` now."""
    preset, over = window_blade(stock)
    line = cutting.blade_line(replace(cutting.presets()[preset], **over))
    return line if over else f"{line}, the {preset} blade"


# --- times ---------------------------------------------------------------------------------------------
def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _parse_time(text: str) -> datetime | None:
    try:
        return datetime.fromisoformat(text)
    except (TypeError, ValueError):
        return None


def say_time(value) -> str:
    """'2026-12-13 21:04' in this Mac's time, from an ISO date-time; the date alone when that is all."""
    if not isinstance(value, str):
        return "?"
    t = _parse_time(value)
    if t is None:
        return value
    if t.tzinfo is not None:
        t = t.astimezone()
    return t.strftime("%Y-%m-%d") if len(value) <= 10 else t.strftime("%Y-%m-%d %H:%M")


def _stamp(value) -> float:
    t = _parse_time(value) if isinstance(value, str) else None
    return t.timestamp() if t is not None else 0.0


def is_done(value) -> bool:
    """A stage is done when its field holds a date-time (or true); null, false or missing: not yet."""
    return value not in (None, False, "", 0)


# --- a handed-over sheet -------------------------------------------------------------------------------
@dataclass
class Sheet:
    """One printed sheet, as sheet.json in its folder holds it. What it is: ``name`` (the deck's id),
    ``title``, ``printed`` (ISO date-time), ``paper`` (plain, glossy or premium), ``inset`` (its
    marks' corners, mm from the paper's edges), ``targets`` (the proof targets' centres, page mm from
    the top-left corner, in the order proof cuts take them) and ``target_size`` (their side, mm). How
    far it has got: ``laminated``, ``window_cut`` and ``box_cut``, each a date-time once done (true
    counts too), and ``proof_targets_used``, how many of the targets proof cuts have traced. Its
    window is window.svg in the folder, when there is one."""

    dir: Path
    name: str
    title: str
    printed: str
    paper: str
    inset: float
    targets: list[tuple[float, float]]
    target_size: float = 3.0
    handed_over: str | None = None
    laminated: str | bool | None = None
    window_cut: str | bool | None = None
    window_open: bool = False  # the window was cut through the laminate with the box
    box_cut: str | bool | None = None
    proof_targets_used: int = 0
    # The box cut's stock, as last cut: the next cut on this sheet asks with it.
    paper_gsm: int | None = None
    laminate_um: int | None = None
    extra: dict = field(default_factory=dict)  # fields this version doesn't know, kept as they were

    @property
    def id(self) -> str:
        return self.dir.name

    @property
    def box_svg(self) -> Path:
        return self.dir / BOX_SVG

    @property
    def window_svg(self) -> Path:
        return self.dir / WINDOW_SVG

    @property
    def window(self) -> bool:
        return self.window_svg.is_file()

    def next(self) -> str:
        """What's next on the sheet: "window" (its window, from the bare print), "box" or "cut" (done)."""
        if is_done(self.box_cut):
            return "cut"
        if self.window and not is_done(self.window_cut) and not is_done(self.laminated):
            return "window"
        return "box"

    def window_uncut(self) -> bool:
        return self.window and not is_done(self.window_cut)

    def targets_left(self) -> int:
        return max(0, len(self.targets) - self.proof_targets_used)

    def stock(self) -> Laminated:
        """The box's stock: as last cut, else the print paper's weight in the usual 80 µm pouch."""
        return Laminated(
            self.paper_gsm or PAPER_GSM.get(self.paper, BOX_STOCK.paper_gsm),
            self.laminate_um or BOX_STOCK.laminate_um,
        )

    def describe(self) -> str:
        """One line for the lists: 'Anti-Venom · printed 2026-12-13 21:04 · window next'."""
        status = {
            "window": "window next",
            "box": "box next" + (", its window open with it" if self.window_uncut() else ""),
            "cut": f"cut {say_time(self.box_cut) if isinstance(self.box_cut, str) else ''}".rstrip(),
        }[self.next()]
        return f"{self.title} · printed {say_time(self.printed)} · {status}"

    def as_json(self) -> dict:
        own = {
            "name": self.name,
            "title": self.title,
            "printed": self.printed,
            "paper": self.paper,
            "inset": self.inset,
            "targets": [list(t) for t in self.targets],
            "target_size": self.target_size,
            "window": self.window,
            "handed_over": self.handed_over,
            "laminated": self.laminated,
            "window_cut": self.window_cut,
            "window_open": self.window_open,
            "box_cut": self.box_cut,
            "proof_targets_used": self.proof_targets_used,
            "paper_gsm": self.paper_gsm,
            "laminate_um": self.laminate_um,
        }
        return {**self.extra, **own}

    def save(self) -> None:
        """sheet.json, written whole: a reader never sees half of it."""
        tmp = self.dir / f".{SHEET_FILE}.tmp"
        tmp.write_text(json.dumps(self.as_json(), indent=2, ensure_ascii=False) + "\n")
        tmp.replace(self.dir / SHEET_FILE)

    @classmethod
    def read(cls, folder: Path) -> Sheet:
        path = folder / SHEET_FILE
        try:
            raw = json.loads(path.read_text())
        except (OSError, ValueError) as e:
            raise DeckBoxError(f"{path} can't be read: {e}") from e
        if not isinstance(raw, dict):
            raise DeckBoxError(f"{path} isn't a JSON object")
        try:
            targets = [(float(x), float(y)) for x, y in raw.get("targets") or []]
            sheet = cls(
                dir=folder,
                name=str(raw["name"]),
                title=str(raw.get("title") or raw["name"]),
                printed=str(raw.get("printed") or raw.get("handed_over") or ""),
                paper=str(raw.get("paper") or "premium"),
                inset=float(raw["inset"]),
                targets=targets,
                target_size=float(raw.get("target_size") or 3.0),
                handed_over=raw.get("handed_over"),
                laminated=raw.get("laminated"),
                window_cut=raw.get("window_cut"),
                window_open=bool(raw.get("window_open")),
                box_cut=raw.get("box_cut"),
                proof_targets_used=max(0, int(raw.get("proof_targets_used") or 0)),
                paper_gsm=int(raw["paper_gsm"]) if raw.get("paper_gsm") else None,
                laminate_um=int(raw["laminate_um"]) if raw.get("laminate_um") else None,
            )
        except (KeyError, TypeError, ValueError) as e:
            raise DeckBoxError(f"{path} doesn't describe a sheet ({type(e).__name__}: {e})") from e
        known = set(sheet.as_json())
        sheet.extra = {k: v for k, v in raw.items() if k not in known}
        if not sheet.box_svg.is_file():
            raise DeckBoxError(f"{folder} has no {BOX_SVG}")
        return sheet


def sheets(problems: list[str] | None = None) -> list[Sheet]:
    """Every handed-over sheet: those with work left first, each group newest printed first. A
    folder that can't be read is left out, with why in ``problems``."""
    found = []
    for folder in sorted(deck_boxes().glob(f"*/{SHEET_FILE}")):
        try:
            found.append(Sheet.read(folder.parent))
        except DeckBoxError as e:
            if problems is not None:
                problems.append(str(e))
    return sorted(found, key=lambda s: (s.next() == "cut", -_stamp(s.printed), s.id))


def find(ref: str) -> Sheet:
    """A sheet by its folder's name, or the newest printed sheet of a deck by the deck's id."""
    every = sheets()
    for s in every:
        if s.id == ref:
            return s
    named = sorted((s for s in every if s.name == ref), key=lambda s: _stamp(s.printed), reverse=True)
    if named:
        return named[0]
    raise DeckBoxError(f"no deck box sheet {ref!r} has been handed over: `mtg-proxy deckbox list` shows them")


# --- handing a sheet over ------------------------------------------------------------------------------
def parse_target(text: str) -> tuple[float, float]:
    try:
        x, y = (float(v) for v in text.split(","))
    except ValueError:
        x = y = math.nan
    if not (math.isfinite(x) and math.isfinite(y)):
        raise DeckBoxError(f"--target wants X,Y in mm from the page's top-left corner, got {text!r}")
    return x, y


def _svg_page(path: Path, flag: str) -> tuple[float, float]:
    """The page of a cut file handed over, after checking it has something to cut, all on the page."""
    from .cameo import geometry

    if not path.is_file():
        raise DeckBoxError(f"{flag} {path}: no such file")
    try:
        w, h = geometry.page_mm(path)
        cuts, scores = geometry.load_kinds(path)
    except Exception as e:  # svgelements and the XML parser below it raise their own errors
        raise DeckBoxError(f"{flag} {path} can't be read as an SVG with its page in mm: {e}") from e
    if not cuts:
        raise DeckBoxError(f"{flag} {path} has no paths to cut")
    pts = [pt for line in (*cuts, *scores) for pt in line.points]
    x0, y0 = min(x for x, _ in pts), min(y for _, y in pts)
    x1, y1 = max(x for x, _ in pts), max(y for _, y in pts)
    if x0 < -0.01 or y0 < -0.01 or x1 > w + 0.01 or y1 > h + 0.01:
        raise DeckBoxError(
            f"{flag} {path}: its cut runs off the {w:g} x {h:g} mm page "
            f"(x {x0:.2f}..{x1:.2f}, y {y0:.2f}..{y1:.2f} mm)"
        )
    return w, h


def add(
    name: str,
    title: str,
    box: Path,
    inset: float,
    paper: str,
    window: Path | None = None,
    targets: list[tuple[float, float]] | None = None,
    target_size: float = 3.0,
    printed: str | None = None,
) -> Sheet:
    """Take a printed sheet over: check what it says, copy its cut files into a folder of its own
    under paths.deck_boxes(), and write its sheet.json. Raises DeckBoxError, and leaves nothing behind, on input
    that can't describe a printed sheet."""
    if not SAFE_NAME.fullmatch(name):
        raise DeckBoxError(
            f"--name wants the deck's id: lowercase letters, digits and dashes, at most 64, got {name!r}"
        )
    title = title.strip()
    if not title or "\n" in title or len(title) > 200:
        raise DeckBoxError("--title wants the box's title on one line")
    if paper not in PRINT_PAPERS:
        raise DeckBoxError(f"--paper is one of {', '.join(PRINT_PAPERS)}, got {paper!r}")
    lo, hi = INSET_RANGE
    if not (math.isfinite(inset) and lo <= inset <= hi):
        raise DeckBoxError(
            f"--inset wants the marks' distance from the paper's edges, {lo:g}-{hi:g} mm, got {inset:g}"
        )
    lo, hi = TARGET_SIZE_RANGE
    if not (math.isfinite(target_size) and lo <= target_size <= hi):
        raise DeckBoxError(
            f"--target-size wants the proof targets' side, {lo:g}-{hi:g} mm, got {target_size:g}"
        )
    when = printed.strip() if printed else now_iso()
    if _parse_time(when) is None:
        raise DeckBoxError(f"--printed wants an ISO date-time like 2026-12-13T21:04:00, got {printed!r}")
    w, h = _svg_page(box, "--box")
    if window is not None:
        ww, wh = _svg_page(window, "--window")
        if abs(ww - w) > 0.05 or abs(wh - h) > 0.05:
            raise DeckBoxError(
                f"--window's page is {ww:g} x {wh:g} mm, the box's {w:g} x {h:g}: they are one sheet"
            )
    if min(w, h) - 2 * inset < 2 * LEG_MM:
        raise DeckBoxError(f"marks {inset:g} mm in leave no room between them on a {w:g} x {h:g} mm page")
    half = target_size / 2
    for x, y in targets or []:
        if not (inset < x - half and x + half < w - inset and inset < y - half and y + half < h - inset):
            raise DeckBoxError(
                f"the proof target at {x:g},{y:g} mm falls outside the mark frame ({inset:g} mm in from the "
                f"{w:g} x {h:g} mm page's edges)"
            )
    handed = now_iso()
    folder = _new_folder(name)
    try:
        shutil.copyfile(box, folder / BOX_SVG)
        if window is not None:
            shutil.copyfile(window, folder / WINDOW_SVG)
        sheet = Sheet(
            dir=folder,
            name=name,
            title=title,
            printed=when,
            paper=paper,
            inset=inset,
            targets=list(targets or []),
            target_size=target_size,
            handed_over=handed,
        )
        sheet.save()
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    return sheet


def _new_folder(name: str) -> Path:
    root = deck_boxes()
    root.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    for n in range(1, 100):
        folder = root / (f"{name}.{stamp}" if n == 1 else f"{name}.{stamp}-{n}")
        try:
            folder.mkdir()
        except FileExistsError:
            continue
        return folder
    raise DeckBoxError(f"too many sheets of {name} handed over this second")


def handed_over_line(s: Sheet) -> str:
    """The one line `deckbox add` prints: how to cut the sheet."""
    if s.window:
        return (
            f'{s.title} is handed over: cut its window before laminating, with "Cut a deck box" in '
            f"mtg-proxy (or mtg-proxy deckbox cut {s.name} --window)."
        )
    return (
        f'{s.title} is handed over: laminate it, then cut it with "Cut a deck box" in mtg-proxy '
        f"(or mtg-proxy deckbox cut {s.name})."
    )


# --- cutting it ----------------------------------------------------------------------------------------
@dataclass
class Plan:
    """One cut on a sheet: cli.cut_flow's arguments, and what to tell the operator first."""

    stage: str  # "window" or "box"
    flow: dict
    notes: list[str] = field(default_factory=list)
    open_window: bool = False
    stock: Laminated | None = None
    blade: Blade | None = None  # the box's, whose notes (blade_notes) come before the notes

    def all_notes(self) -> list[str]:
        return [*(blade_notes(self.blade) if self.blade else []), *self.notes]


def _modes(dry_run: bool, probe: bool, diagnose: bool) -> dict:
    return {"dry_run": dry_run, "probe": probe, "diagnose": diagnose}


def plan_window(
    s: Sheet,
    stock: str | None = None,
    passes: int | None = None,
    dry_run: bool = False,
    probe: bool = False,
    diagnose: bool = False,
) -> Plan:
    """The window cut, on the bare print: the paper's own corner on the grid's, no proof cut (the
    sheet's targets are for the box, after laminating), the blade for the paper it is printed on."""
    if not s.window:
        raise DeckBoxError(f"{s.title} has no window to cut")
    if is_done(s.laminated) and not is_done(s.window_cut):
        raise DeckBoxError(
            f"{s.title} is laminated already: its window is cut open with the box (--open-window), "
            "through the laminate, with no film across it"
        )
    stock = stock or WINDOW_STOCK_FOR.get(s.paper, "220")
    preset, over = window_blade(stock)
    flow = {
        "svg": _stage_svg(s, "window"),
        "no_run": True,
        "reg_inset": s.inset,
        "preset": preset,
        "paper_at": "0,0",
        **over,
        **_modes(dry_run, probe, diagnose),
    }
    if passes:
        flow["passes"] = passes
    notes = []
    if stock == "cardstock":
        notes.append(
            f"The window on cardstock or glossy photo paper ({window_line(stock)}) is a guess that hasn't "
            "cut a window: lift a corner of the window piece before you unload."
        )
    return Plan("window", flow, notes)


def plan_box(
    s: Sheet,
    stock: Laminated | None = None,
    proof: bool = False,
    open_window: bool = False,
    margin: float = POUCH_MARGIN,
    passes: int | None = None,
    dry_run: bool = False,
    probe: bool = False,
    diagnose: bool = False,
) -> Plan:
    """The box cut, laminated: the whole pouch on the tack with its corner on the grid's (``margin``
    the pouch's reach past the paper), the folds scored first, then the box blade for its stock.
    ``open_window``: the window, not cut before laminating, is cut through the laminate with the box.
    ``proof``: a proof cut on the first target no earlier cut on this sheet traced. ``passes``: one
    more pass on a box cut already, the scored folds left as they are."""
    if open_window and not s.window:
        raise DeckBoxError(f"{s.title} has no window to cut open")
    if open_window and is_done(s.window_cut) and not s.window_open:
        raise DeckBoxError(f"{s.title}'s window is cut already: cut the box without --open-window")
    if s.window_uncut() and not open_window:
        raise DeckBoxError(
            f"{s.title}'s window isn't cut. Cut it first, from the bare print (--window), or, laminated "
            "already, cut it open with the box (--open-window)"
        )
    open_window = open_window or s.window_open  # a recut of a box cut so goes round its window again
    stock = stock or s.stock()
    if not (
        GSM_RANGE[0] <= stock.paper_gsm <= GSM_RANGE[1] and UM_RANGE[0] <= stock.laminate_um <= UM_RANGE[1]
    ):
        raise DeckBoxError(
            f"the box's stock: paper {GSM_RANGE[0]}-{GSM_RANGE[1]} g/m², laminate {UM_RANGE[0]}-{UM_RANGE[1]} "
            f"µm a film, got {stock.paper_gsm} g/m² and {stock.laminate_um} µm"
        )
    if not (math.isfinite(margin) and MARGIN_RANGE[0] <= margin <= MARGIN_RANGE[1]):
        raise DeckBoxError(f"--margin wants the pouch's reach past the paper, 0-8 mm, got {margin:g}")
    blade = laminated_blade(stock)
    right, down = paper_at(margin)
    flow = {
        "svg": _stage_svg(s, "box", open_window),
        "no_run": True,
        "reg_inset": s.inset,
        "preset": "box",
        "paper_at": f"{right:g},{down:g}",
        **BOX_SCORE,
        **_modes(dry_run, probe, diagnose),
    }
    if not blade.measured:  # the preset's own blade otherwise, so a change saved mid-batch applies
        flow.update(force=blade.force, speed=blade.speed, depth=blade.depth, passes=blade.passes)
    if passes:
        flow.update(passes=passes, no_scores=True)
    notes = []
    if open_window:
        notes.append(
            "The window is cut through the laminate with the box: an open window, no film across it."
        )
    if is_done(s.box_cut) and not passes and not (probe or diagnose):
        notes.append(
            f"{s.title}'s box is cut already: this cuts all of it again and scores the folds again. One more "
            "pass, the folds left alone, is --passes 1."
        )
    if proof:
        if not s.targets:
            raise DeckBoxError(
                f"{s.title} was printed without proof targets: cut it without a proof cut; the sensor check "
                "still reads every mark"
            )
        if not s.targets_left():
            raise DeckBoxError(
                f"all {len(s.targets)} proof targets on this sheet are cut: cut it without a proof cut; the "
                "sensor check still reads every mark"
            )
        flow.update(
            proof=True,
            proof_target=[f"{x:g},{y:g}" for x, y in s.targets],
            proof_target_size=s.target_size,
            proof_from=s.proof_targets_used,
        )
    return Plan("box", flow, notes, open_window, stock, blade)


def _stage_svg(s: Sheet, stage: str, open_window: bool = False) -> Path:
    """The cut file a stage cuts, ``<name>-<stage>.svg`` in the sheet's folder (the cut names its
    session log after it): the box or window as handed over, the box with the window's paths in it
    for an open window."""
    out = s.dir / f"{s.name}-{stage}.svg"
    if not open_window:
        shutil.copyfile(s.window_svg if stage == "window" else s.box_svg, out)
        return out
    ET.register_namespace("", SVG_NS)
    box = ET.parse(s.box_svg)
    for element in list(ET.parse(s.window_svg).getroot()):
        box.getroot().append(element)
    box.write(out, encoding="utf-8", xml_declaration=True)
    return out


def recorder(s: Sheet, plan: Plan) -> Callable[[cutting.CutOptions, bool], None]:
    """cli.cut_flow's ``after_run`` for a plan: after each run on the machine, keeps in sheet.json
    how many proof targets are cut and, once a stage's cut is through, that it is done. A box on the
    mat is laminated. Dry runs change nothing."""

    def record(o: cutting.CutOptions, cut: bool) -> None:
        if o.dry_run:
            return
        on = Sheet.read(s.dir)  # as it is now: another run may have written it since
        if plan.stage == "box" and not is_done(on.laminated):
            on.laminated = now_iso()
        if not (o.probe or o.sense or o.diagnose):
            on.proof_targets_used = max(on.proof_targets_used, o.proof_from)
            if cut and plan.stage == "window":
                on.window_cut = on.window_cut or now_iso()
            elif cut:
                on.box_cut = on.box_cut or now_iso()
                if plan.open_window:
                    on.window_cut, on.window_open = on.window_cut or now_iso(), True
                if plan.stock is not None:
                    on.paper_gsm, on.laminate_um = plan.stock.paper_gsm, plan.stock.laminate_um
        on.save()

    return record
