"""``mtg-proxy duplex``: one manual-duplex run from the double-faced cards of several runs.

Every run with double-faced cards has its own ``<deck>-duplex.pdf``, printed by hand with manual
duplex, and its last page is often one or two cards. This puts the duplex sheets of a few runs into
one new run folder instead, the way ``backlog build`` turns BACKLOG.txt into a run: each card becomes
a backlog Entry with the printing, trim and (for an alter) local image its run printed it with, and
``build.entries_options`` builds those like any deck. The new run's PDF, run.json and manifest are a
deck's, so print, cut and redo work on it unchanged; the image cache makes the refetch cheap.

Its run.json names the runs it drew from (``drawn_from``). That keeps a combined run out of the next
one's choices, and lets the listing and the wizard's print step say which duplex PDFs it covers.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from . import build
from .backlog import Entry
from .manifest import DUPLEX, Sheet, sheets_from_dict
from .paths import SIDECAR_NAME
from .sidecar import RunInfo, find_sidecar


class CombineError(Exception):
    """A user-facing reason a run can't go into a combined duplex run."""


@dataclass
class Source:
    """A run whose duplex sheet goes into the combined run."""

    sidecar: Path
    info: RunInfo
    sheet: Sheet  # its duplex sheet, from run.json's manifest

    @property
    def name(self) -> str:
        return self.info.name

    @property
    def pdf(self) -> Path:
        return self.sidecar.parent / (self.info.duplex_pdf or "")

    @property
    def built(self) -> tuple[str, float]:
        """When it was built, for newest first: run.json's date, then its duplex PDF's time."""
        return self.info.generated, self.pdf.stat().st_mtime

    def entries(self) -> list[Entry]:
        """Its duplex sheet's cards as backlog entries, with the printing, trim and local image the run
        printed each with (an alter is the image with the real card behind it)."""
        cards = []
        for i, c in enumerate(self.sheet.cards):
            page, slot = self.sheet.position(i)
            cards.append(
                Entry.from_slot(c, self.name, f"d{page}.{slot}", build._trim_for(c, self.info.trims))
            )
        return cards

    def record(self) -> dict:
        """What the combined run's run.json says about this run (RunInfo.drawn_from)."""
        return {"run": self.name, "pdf": self.info.duplex_pdf, "cards": len(self.sheet.cards)}


def read(sidecar: Path) -> Source:
    """The run at ``sidecar`` as a source, or CombineError saying why it can't be one."""
    try:
        info = RunInfo.read(sidecar)
    except (OSError, ValueError, TypeError) as e:
        raise CombineError(f"can't read {sidecar}: {e}") from e
    if info.drawn_from:
        raise CombineError(f"{info.name} is a combined duplex run itself")
    if info.name == build.TEST_SHEET_NAME:
        raise CombineError(f"{info.name} is the test sheet")
    if not info.duplex_pdf:
        raise CombineError(f"{info.name} has no duplex sheet (no double-faced cards)")
    pdf = sidecar.parent / info.duplex_pdf
    if not pdf.is_file():
        raise CombineError(f"{info.name}'s duplex PDF is gone ({pdf})")
    sheet = sheets_from_dict(info.sheets).get(DUPLEX)
    if sheet is None or not sheet.cards:
        raise CombineError(
            f"{info.name}'s run.json lists no cards for its duplex sheet (a run from before it kept a "
            "manifest): build it again with make first"
        )
    return Source(sidecar, info, sheet)


def candidates(parent: Path) -> list[Source]:
    """The runs one folder below ``parent`` that can go into a combined run, newest first."""
    found = []
    for sidecar in parent.glob(f"*/{SIDECAR_NAME}"):
        try:
            found.append(read(sidecar))
        except CombineError:
            continue
    return sorted(found, key=lambda s: s.built, reverse=True)


def covered(parent: Path) -> dict[str, str]:
    """Each run whose duplex sheet a combined run below ``parent`` prints again: its name → the newest
    such combined run's name."""
    combined = []
    for sidecar in parent.glob(f"*/{SIDECAR_NAME}"):
        try:
            info = RunInfo.read(sidecar)
        except (OSError, ValueError, TypeError):
            continue
        if info.drawn_from:
            combined.append((info.generated, sidecar.stat().st_mtime, info))
    by: dict[str, str] = {}
    for *_, info in sorted(combined, key=lambda t: t[:2]):  # the newest last, so it wins
        for src in info.drawn_from:
            by[src.get("run", "")] = info.name
    return by


def describe(s: Source, covered_by: dict[str, str]) -> str:
    """One line for the listing and the wizard."""
    n = len(s.sheet.cards)
    line = f"{s.name}: {n} double-faced card{'s' * (n != 1)}, built {s.info.generated}"
    if by := covered_by.get(s.name):
        line += f" (already in {by})"
    return line


def select(parent: Path, names: list[str], last: int | None) -> list[Source]:
    """The runs ``names`` (run folder names below ``parent``, or paths) and the ``last`` newest
    candidates, each once, oldest first, the order their cards go on the sheet."""
    picked: dict[Path, Source] = {}
    for name in names:
        sidecar = parent / name / SIDECAR_NAME
        if not sidecar.is_file():
            sidecar = find_sidecar(Path(name).expanduser())
        if sidecar is None:
            raise CombineError(f"no run {name!r} in {parent}")
        s = read(sidecar)
        picked.setdefault(sidecar.resolve(), s)
    if last:
        newest = candidates(parent)
        if not newest:
            raise CombineError(f"no run in {parent} has a duplex sheet")
        for s in newest[:last]:
            picked.setdefault(s.sidecar.resolve(), s)
    if len(picked) < 2:
        raise CombineError(
            "give two runs or more: one run's duplex PDF is a sheet of its own already"
            + (f" ({len(candidates(parent))} run(s) in {parent} have a duplex sheet)" if last else "")
        )
    return sorted(picked.values(), key=lambda s: s.built)


def options(sources: list[Source]) -> tuple[dict, list[str]]:
    """The build options the sources' cards were fetched with, where they still matter: as
    BuildOptions fields, and a note for each the sources disagree on.

    Every card in a manifest names its printing, which a deck line's set and number pin whatever the
    options, so fancy art and alternate names matter only for a card recorded without one (a run
    whose recording was lost); runs from before run.json said were built with fancy art on, as
    manifest.rebuild assumes. Extra fetch arguments (``-- --prefer_lang ja``) are passed on when every
    source used the same ones: the printing's set and number don't say its language."""
    bare = [s for s in sources if any(not (c.set and c.cn) for c in s.sheet.cards)]
    picked = {
        "fancy_art": any(s.info.options.get("fancy_art", True) for s in bare),
        "alt_names": any(s.info.options.get("alt_names", False) for s in bare),
    }
    notes = []
    for key, label in (("fancy_art", "fancy art"), ("alt_names", "alternate names")):
        if len({bool(s.info.options.get(key, key == "fancy_art")) for s in bare}) > 1:
            notes.append(
                f"the runs that name no printing for some of their cards differ on {label}: "
                f"those cards are built {'with' if picked[key] else 'without'} it"
            )
    args = {tuple(s.info.options.get("fetch_args", [])) for s in sources}
    picked["fetch_args"] = list(next(iter(args))) if len(args) == 1 else []
    if len(args) > 1:
        notes.append(
            "the runs were fetched with different extra fetch arguments ("
            + "; ".join(" ".join(a) or "none" for a in sorted(args))
            + "): this run is fetched with none"
        )
    return picked, notes
