"""The build: decklist → ./<deck>/{<deck>.pdf, <deck>-duplex.pdf?, CUT-NOTES.md, run.json}.

Output goes to ``<out_parent>/<name>/`` (default: paths.out_root(), ~/Desktop/proxies;
the repo itself is an implementation detail). Only OUR artifacts from a previous
run are removed, never the folder itself.
"""

from __future__ import annotations

import os
import re
import shutil
import sys
import tempfile
from dataclasses import dataclass, field, replace
from datetime import date
from pathlib import Path
from types import ModuleType

from . import engine, fill, freshness, layout, local, manifest, notes, printing, printings, scans, trim
from .backlog import Backlog, Entry, decklist_text
from .cache import ImageCache
from .decks import FetchedDeck, are_double_sided, fetch_deck, is_deck_url, normalize_boards, say_boards
from .paths import DUPLEX_OFFSET_FILE, NOTES_NAME, SCM, cache_dir, out_root
from .sidecar import RunInfo
from .testcards import write_test_cards

TEST_SHEET_NAME = "test-sheet"


def paper_for(info: RunInfo) -> str:
    """The print queue for a run: what its run.json says; for runs from before it said, plain paper
    for the ink-light test sheet and glossy for real sheets."""
    return info.paper or ("plain" if info.name == TEST_SHEET_NAME else "glossy")


class BuildError(Exception):
    """User-facing build failure."""


@dataclass
class BuildOptions:
    deck: str | None = None
    fmt: str = "mtga"
    out_parent: Path = field(default_factory=out_root)
    boards: list[str] = field(default_factory=lambda: ["main"])  # a deck URL's boards (decks.BOARDS)
    duplex_dfc: bool = True
    fancy_art: bool = False  # --fancy-art: showcase/extra art for lines without a printing
    alt_names: bool = False  # --alt-names: rank printings with another name on the card (printings.py)
    include_basics: bool = False
    token_copies: int = 0
    tokens_only: bool = False
    skip_fetch: bool = False
    test_mode: bool = False
    print_mode: bool = False
    fetch_args: list[str] = field(default_factory=list)
    use_cache: bool = True
    dry_run: bool = False
    trims: list[trim.TrimSpec] = field(default_factory=list)
    defer_partial: bool = False  # partial last page of each sheet → BACKLOG.txt instead of the PDF
    front_only: list[str] = field(default_factory=list)  # DFC names to print as a single-sided front
    images: Path | None = None  # --images: your own card images, printed instead of fetching (local.py)
    real_backs: list[str] = field(default_factory=list)  # --real-back: local cards with the real card behind
    foil: bool = False  # --foil: for holographic sticker paper (the holo queue, the foil cut preset)
    fill: str | None = None  # --fill: deck URL or decklist whose cards fill each PDF's last page (fill.py)
    drawn_from: list[dict] = field(default_factory=list)  # duplex: the runs it combines (combine.py)

    @property
    def paper(self) -> str:
        """The paper this run's sheets are for (a papers.PAPERS key), recorded in run.json."""
        return "plain" if self.test_mode else "holo" if self.foil else "glossy"

    def recorded(self) -> dict:
        """What manifest.rebuild needs to re-derive the sheets of this run later."""
        return {
            "fmt": self.fmt,
            # A deck URL's boards. The decklist saved in the run folder holds every board's lines, so a
            # rebuild reads them from it; this says which they were.
            "boards": list(self.boards),
            "duplex_dfc": self.duplex_dfc,
            "fancy_art": self.fancy_art,
            "alt_names": self.alt_names,
            "include_basics": self.include_basics,
            "token_copies": self.token_copies,
            "tokens_only": self.tokens_only,
            "fetch_args": list(self.fetch_args),
            "images": str(self.images) if self.images else None,
            "real_backs": list(self.real_backs),
            "fill": self.fill,
        }


@dataclass
class BuildResult:
    name: str
    out: Path
    pdf: Path | None
    duplex_pdf: Path | None
    dfc_count: int
    cards: int
    deferred: list[Entry] = field(default_factory=list)
    backlog: Path | None = None
    filled: int = 0  # cards of another deck on the last pages (--fill)
    blurry: list[scans.Blurry] = field(default_factory=list)  # cards whose image measures blurry (scans.py)


def log(msg: str) -> None:
    print(msg, flush=True)


def warn(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


# --- step 0: what are we building -------------------------------------------
@dataclass
class ResolvedDeck:
    name: str
    path: Path | None  # None for the test sheet
    fmt: str
    fetched: FetchedDeck | None = None


def resolve_deck(opts: BuildOptions) -> ResolvedDeck:
    if opts.test_mode:
        return ResolvedDeck(TEST_SHEET_NAME, None, opts.fmt)
    if not opts.deck:
        raise BuildError("no decklist given")
    if is_deck_url(opts.deck):
        fetched = fetch_deck(opts.deck, opts.boards)
        for note in fetched.notes:
            warn(f"warning: {note}")
        name = fetched.file_stem
        if opts.tokens_only:
            name += "-tokens"
        # Written into the output folder by run_build once that folder exists.
        return ResolvedDeck(name, None, "mtga", fetched)
    path = Path(opts.deck)
    if not path.is_file():
        raise BuildError(f"decklist not found: {opts.deck}")
    path = path.resolve()
    boards = normalize_boards(opts.boards)
    if extra := [b for b in boards if b != "main"]:
        # A decklist has no boards: the engine reads every line of it, a Sideboard section included.
        whole = f"a decklist file prints every line in it ({path.name})"
        if "main" not in boards:
            raise BuildError(
                f"--board {','.join(extra)}: only Moxfield and Archidekt deck URLs have boards; {whole}, "
                "so leave --board out"
            )
        adds = "add" if len(extra) > 1 else "adds"
        warn(
            f"warning: only Moxfield and Archidekt deck URLs have boards, "
            f"so {say_boards(extra)} {adds} nothing: {whole}"
        )
    name = path.stem + ("-tokens" if opts.tokens_only else "")
    return ResolvedDeck(name, path, opts.fmt)


def prepare_out(out_parent: Path, name: str) -> Path:
    if not out_parent.is_dir():
        if out_parent != out_root():
            raise BuildError(f"--out dir not found: {out_parent}")
        out_parent.mkdir(parents=True)  # the default proxies folder, first build
    out = out_parent.resolve() / name
    out.mkdir(parents=True, exist_ok=True)
    return out


def clear_stale(out: Path, name: str) -> None:
    """Remove OUR artifacts from a previous run — called only once the new images are ready,
    so a run that fails while fetching leaves the previous PDF in place."""
    for stale in [out / f"{name}.pdf", out / f"{name}-duplex.pdf", out / NOTES_NAME]:
        stale.unlink(missing_ok=True)


# --- step 1-3: images --------------------------------------------------------
def fetch_args_for(opts: BuildOptions) -> list[str]:
    args: list[str] = []
    if not opts.include_basics:
        args.append("--skip_basics")
    if opts.token_copies > 0:
        args += ["--tokens", "--token_copies", str(opts.token_copies)]
    if opts.fancy_art:
        args += ["--prefer_showcase", "--prefer_extra_art"]
    return args + list(opts.fetch_args)


def local_split(opts: BuildOptions, deck: ResolvedDeck) -> local.Split | None:
    """--images: which deck lines print from the folder and which are fetched (None without it)."""
    if opts.images is None or opts.test_mode:
        return None
    if deck.fmt.lower() not in local.FORMATS:
        raise BuildError(f"--images works with the {', '.join(local.FORMATS)} formats, not {deck.fmt!r}")
    try:
        images = local.LocalImages.from_dir(opts.images)
    except local.LocalImageError as e:
        raise BuildError(str(e)) from e
    assert deck.path is not None
    try:
        return local.split_deck(
            deck.path.read_text(),
            deck.fmt,
            images,
            skip_basics="--skip_basics" in fetch_args_for(opts),
            read_lines=engine.read_deck_lines,
            real_backs=opts.real_backs,
        )
    except local.LocalImageError as e:
        raise BuildError(str(e)) from e


def log_split(split: local.Split, fmt: str) -> None:
    log(split.summary())
    if note := split.unread_note(fmt):
        warn(note)


def hook_engine(opts: BuildOptions, cache: ImageCache | None, rec: manifest.Recorder) -> ModuleType:
    """The engine's Scryfall module, its image cache, printing choice and recording ours."""
    scryfall = engine.scryfall_module()
    if cache is not None:
        cache.install(scryfall)
    printings.install(scryfall, alt_names=opts.alt_names, foreign_ok=printings.prefers_lang(opts.fetch_args))
    rec.install(scryfall)
    return scryfall


def stage_images(opts: BuildOptions, deck: ResolvedDeck, cache: ImageCache | None) -> None:
    if opts.test_mode:
        engine.clean_images()
        trim.reset_state()
        write_test_cards(per_page(), engine.FRONT)  # one full sheet
        return
    if opts.skip_fetch:
        log("--skip-fetch: reusing images already in game/front/")
        return
    split = local_split(opts, deck)  # before clearing game/, so a bad --images keeps the last images
    engine.clean_images()
    trim.reset_state()
    rec = manifest.Recorder()
    scryfall = hook_engine(opts, cache, rec)
    local.place_indices(scryfall, split.positions if split else [])
    assert deck.path is not None
    if split is None:
        engine.fetch_cards(deck.path, deck.fmt, fetch_args_for(opts))
    else:
        log_split(split, deck.fmt)
        if split.to_fetch:
            # The engine reads a copy without the local lines, in the deck's own format.
            with tempfile.TemporaryDirectory() as tmp:
                rest = Path(tmp) / deck.path.name
                rest.write_text(split.fetch_text)
                engine.fetch_cards(rest, deck.fmt, fetch_args_for(opts))
        real = put_real_backs(split.real_back, rec)
        for card, _ in local.stage(split.local, engine.FRONT):
            p = real.get(card.pos)
            set_code, cn, scan = (p.set, p.cn, p.scan) if p else ("", "", "")
            rec.record(
                card.pos, local.clean(card.name), card.name, set_code, cn, image=str(card.image), scan=scan
            )
    rec.save()
    if cache is not None and (cache.hits or cache.misses):
        log(f"image cache: {cache.hits} hit(s), {cache.misses} download(s) → {cache.dir}")


def put_real_backs(cards: list[local.Line], rec: manifest.Recorder) -> dict[int, manifest.Printing]:
    """--real-back: the engine fetched these cards like any other line. Move each copy of the real
    card from game/front to game/double_sided under the name its local image is staged by, so the
    image prints on the duplex sheet with the real card behind it. Returns each card's real printing
    by deck line, which the manifest keeps beside the image."""
    found: dict[int, manifest.Printing] = {}
    for c in cards:
        hits = [
            (key.split(":", 1)[1], p)
            for key, p in rec.seen.items()
            if key.split(":", 1)[0] == str(c.pos) and not p.token
        ]
        if not hits:
            raise BuildError(f"--real-back {c.name!r}: the real card was not fetched (errors above)")
        clean, printing = hits[0]
        for n in range(1, c.qty + 1):
            stem = f"{c.pos}{clean}{n}"
            real = next((f for f in engine.images_in(engine.FRONT) if f.stem == stem), None)
            if real is None:
                raise BuildError(f"--real-back {c.name!r}: the real card's image {stem} is missing")
            if (engine.DOUBLE_SIDED / real.name).exists():
                raise BuildError(
                    f"--real-back {c.name!r} is a double-faced card with a back of its own; "
                    "--real-back takes single-faced cards"
                )
            real.rename(engine.DOUBLE_SIDED / local.staged_name(c, n))
        found[c.pos] = printing
    return found


TOKEN_FILE = re.compile(r"^(\d+)(.+)(_token\d+\.\w+)$")
TOKEN_INDEX_BASE = 10000  # above any deck index, so tokens land after every card in the PDF


def move_tokens_last() -> int:
    """Re-index token images so they sort after the deck cards, ordered by token name.

    The engine names a token after the card that produces it (``<index><Token>_token<n>``),
    which scatters tokens through the PDF. Files are renamed in game/front and, for
    double-faced tokens, game/double_sided alike. Idempotent.
    """
    names = sorted(
        {m.group(2) for f in engine.images_in(engine.FRONT) if (m := TOKEN_FILE.match(f.name))}, key=str.lower
    )
    rank = {name: TOKEN_INDEX_BASE + i for i, name in enumerate(names)}
    moved = 0
    for d in (engine.FRONT, engine.DOUBLE_SIDED):
        for f in engine.images_in(d):
            m = TOKEN_FILE.match(f.name)
            if not m or m.group(2) not in rank:
                continue
            new = f.with_name(f"{rank[m.group(2)]}{m.group(2)}{m.group(3)}")
            if new != f:
                f.rename(new)
                moved += 1
    return moved


def prune_to_tokens() -> int:
    """--tokens-only: drop every non-token image (names are <index><Name>_token<n>.png)."""
    pruned = 0
    for d in (engine.FRONT, engine.DOUBLE_SIDED):
        for f in engine.images_in(d):
            if "_token" not in f.name:
                f.unlink()
                pruned += 1
    return pruned


def drop_backs(names: list[str]) -> list[str]:
    """Print these double-faced cards as ordinary single-sided cards: remove their back
    images so the engine lays them out with the fronts. Returns the names that matched."""
    keys = {trim.clean_name(n): n for n in names}
    hit: set[str] = set()
    for f in engine.images_in(engine.DOUBLE_SIDED):
        m = trim.CARD_FILE.match(f.name)
        if m and (name := keys.get(m.group(1).lower())):
            f.unlink()
            hit.add(name)
    return [n for n in names if n in hit]


def fill_images() -> list[Path]:
    return [f for f in engine.images_in(engine.FRONT) if fill.is_fill_image(f)]


def _unstage(f: Path) -> None:
    f.unlink()
    (engine.DOUBLE_SIDED / f.name).unlink(missing_ok=True)


def read_fill(opts: BuildOptions) -> fill.FillDeck | None:
    """--fill's deck (None without it), read before anything is fetched or cleared."""
    if not opts.fill:
        return None
    try:
        return fill.read_deck(opts.fill, opts.fmt, "main", engine.read_deck_lines)
    except fill.FillError as e:
        raise BuildError(str(e)) from e


def stage_fill(opts: BuildOptions, deck: fill.FillDeck, cache: ImageCache | None) -> int:
    """Fetch the cards of ``deck`` that fill the last pages, after the deck's own images are in
    place; returns how many. Each is numbered from fill.INDEX_BASE, so it lands last on its sheet."""
    for f in fill_images():  # --skip-fetch after an earlier --fill
        _unstage(f)
    rec = manifest.Recorder.load()
    have = {fill.card_key(rec.lookup(f).name) for f in engine.images_in(engine.FRONT)}

    def counts() -> dict[str, int]:
        main, duplex = manifest.partition(opts.duplex_dfc)
        return (
            {manifest.MAIN: len(main), manifest.DUPLEX: len(duplex)}
            if opts.duplex_dfc
            else {manifest.MAIN: len(main)}
        )

    before = counts()
    free = fill.free_slots(before, per_page())
    if not any(free.values()):
        log("fill: every sheet is full already")
        return 0
    picks = fill.pick(
        deck,
        free,
        have,
        lambda cards: are_double_sided([(c.name, c.set, c.cn) for c in cards]),
        duplex_dfc=opts.duplex_dfc,
        basics=opts.include_basics,
    )
    for line in fill.report(picks, deck):
        log(line)
    if not picks.cards:
        return 0

    scryfall = hook_engine(opts, cache, rec)
    local.place_indices(scryfall, [fill.INDEX_BASE + i for i in range(1, len(picks.cards) + 1)])
    args = fetch_args_for(replace(opts, token_copies=0))  # a filler card brings no tokens
    with tempfile.TemporaryDirectory() as tmp:
        lines = Path(tmp) / "fill.txt"
        lines.write_text("".join(f"{c.line}\n" for c, _ in picks.cards))
        engine.fetch_cards(lines, "mtga", args)
    rec.save()

    # A card Scryfall's lookup and the engine disagree on must not start a page of its own.
    for sheet, had in before.items():
        if (extra := counts()[sheet] - had - free[sheet]) > 0:
            raise BuildError(
                f"--fill put {extra} card(s) too many on the {fill.SHEET_NAMES[sheet]}; nothing was built. "
                "Leave out the fill deck's last cards, or build without --fill"
            )
    if (missing := len(picks.cards) - len(fill_images())) > 0:
        warn(f"warning: {missing} fill card(s) could not be fetched (errors above); their slots stay empty")
    return len(fill_images())


def stage_and_index(opts: BuildOptions) -> manifest.Recorder:
    """Fetch (or reuse) the images of ``opts.deck`` and put them in sheet order;
    returns the printings recorder for the manifest. Shared by the build and by
    ``manifest.rebuild`` for runs made before manifests existed."""
    deck = resolve_deck(opts)
    cache = ImageCache(cache_dir()) if opts.use_cache else None
    stage_images(opts, deck, cache)
    if move_tokens_last():
        log("tokens moved to the end of the sheet order")
    if opts.tokens_only:
        prune_to_tokens()
    return manifest.Recorder.load()


# --- step 4: PDFs ------------------------------------------------------------
def per_page() -> int:
    """Cards on one sheet."""
    try:
        return manifest.cards_per_page()
    except layout.LayoutError as e:
        raise BuildError(str(e)) from e


# --extend_corners 3.5mm: Scryfall scans have rounded corners; this fills the corner bleed so cut
# cards don't get white corner slivers. Every sheet is 3-mark (cutting.py).
PDF_BASE_ARGS = [*layout.ENGINE_FLAGS, "--registration", "3", "--extend_corners", "3.5mm"]


# Back pages carry no registration marks: the cut always scans the front, and turned over the long
# edge a back's square lands right behind the front's top-right L. On double-sided glossy it showed
# through enough that TB123 misread that L on every scan of a sheet (2026-10-26).
BACK_PAGES = ["--no_back_marks"]


def duplex_offset_args() -> list[str]:
    """Saved duplex offset (data/offset_data.json) → --load_offset.

    create_pdf.py only reads its own data/, so the tracked file is copied there
    first — the printer's offset travels with this repo, not the engine clone.
    """
    if not DUPLEX_OFFSET_FILE.is_file():
        return []
    (SCM / "data").mkdir(exist_ok=True)
    shutil.copyfile(DUPLEX_OFFSET_FILE, SCM / "data" / "offset_data.json")
    return ["--load_offset"]


@dataclass
class PdfOutputs:
    pdf: Path | None
    duplex_pdf: Path | None
    dfc_count: int
    main: list[Path] = field(default_factory=list)  # files on the main sheet, in page order
    duplex: list[Path] = field(default_factory=list)  # files on the duplex sheet, in page order
    deferred: list[Path] = field(default_factory=list)  # partial-page files kept out (--defer-partial)


def _defer(files: list[Path], per_page: int) -> tuple[list[Path], list[Path]]:
    keep = len(files) // per_page * per_page
    return files[:keep], files[keep:]


def _view(parent: Path, name: str, files: list[Path]) -> Path:
    """A directory of symlinks: the engine reads a directory, and game/* must stay untouched."""
    d = parent / name
    d.mkdir()
    for f in files:
        (d / f.name).symlink_to(manifest.view_target(f))
    return d


def build_pdfs(opts: BuildOptions, out: Path, name: str) -> PdfOutputs:
    base = PDF_BASE_ARGS
    offset = duplex_offset_args()
    game_pdf = engine.OUTPUT / "game.pdf"
    main, duplex = manifest.partition(opts.duplex_dfc)
    deferred: list[Path] = []
    if opts.defer_partial:
        n = per_page()
        main, d1 = _defer(main, n)
        duplex, d2 = _defer(duplex, n)
        deferred = d1 + d2
        if deferred:
            log(f"--defer-partial: {len(deferred)} card(s) of a partial page go to the backlog instead")
    dfc_count = 0

    # Symlink views leave game/* untouched (safe for --skip-fetch).
    with tempfile.TemporaryDirectory() as tmp:
        view = Path(tmp)
        main_front, dfc_front, no_backs = (
            _view(view, "main_front", main),
            _view(view, "dfc_front", duplex),
            _view(view, "no_backs", []),
        )
        if opts.duplex_dfc:
            dfc_count = len(duplex)
        else:
            # Each face of a double-faced card is its own single-sided card in the
            # main PDF (the back slots in next to its front, see manifest.partition).
            dfc_count = sum(1 for f in main if f.stem.endswith("-back"))
            if dfc_count:
                log(
                    f"double-faced cards: {dfc_count} — printing both faces as separate cards (--split-faces)"
                )

        pdf: Path | None = None
        if main:
            engine.create_pdf(
                [
                    *base,
                    "--only_fronts",
                    "--front_dir_path",
                    str(main_front),
                    "--double_sided_dir_path",
                    str(no_backs),
                ]
            )
            pdf = out / f"{name}.pdf"
            shutil.copyfile(game_pdf, pdf)
        elif deferred and not duplex:
            log("NOTE: nothing left to print on this sheet.")
        else:
            log("NOTE: every card in this deck is double-sided — no fronts-only PDF to build.")

        duplex_pdf: Path | None = None
        if opts.duplex_dfc and duplex:
            log(f"double-sided cards: {dfc_count} — building {name}-duplex.pdf")
            if not offset:
                log(
                    "NOTE: no saved duplex offset — run the calibration once for clean front/back alignment (see README)."
                )
            duplex_out = engine.OUTPUT / "duplex.pdf"
            engine.create_pdf(
                [
                    *base,
                    *offset,
                    *BACK_PAGES,
                    "--front_dir_path",
                    str(dfc_front),
                    "--output_path",
                    str(duplex_out),
                ]
            )
            duplex_pdf = out / f"{name}-duplex.pdf"
            shutil.copyfile(duplex_out, duplex_pdf)
    return PdfOutputs(pdf, duplex_pdf, dfc_count, main, duplex, deferred)


# --- the whole thing ---------------------------------------------------------
def run_build(opts: BuildOptions) -> BuildResult:
    if opts.tokens_only and opts.test_mode:
        raise BuildError("--tokens-only cannot be combined with --test")
    if opts.images and opts.test_mode:
        raise BuildError("--images cannot be combined with --test")
    if opts.real_backs and not opts.images:
        raise BuildError("--real-back names a card printed from --images: give --images too")
    if opts.foil and opts.test_mode:
        raise BuildError("--foil cannot be combined with --test")
    # The backlog prints on glossy, and holographic sticker paper takes one side: a foil card belongs
    # on a foil sheet, both faces of a double-faced one as their own stickers.
    if opts.foil and opts.defer_partial:
        raise BuildError("--foil cannot be combined with --defer-partial: the backlog prints on glossy")
    if opts.foil and opts.duplex_dfc:
        raise BuildError("a foil sheet is single-sided: give --split-faces with --foil")
    if opts.fill and opts.test_mode:
        raise BuildError("--fill cannot be combined with --test")
    if opts.fill and opts.defer_partial:
        raise BuildError(
            "--fill fills the partial last page that --defer-partial leaves out: give one of them"
        )
    engine.ensure_engine()

    deck = resolve_deck(opts)
    filler = read_fill(opts)
    name = deck.name
    out = prepare_out(opts.out_parent, name)
    if deck.fetched is not None:
        deck.path = out / f"{name}.txt"
        deck.path.write_text(deck.fetched.text)
        boards = ", ".join(f"{b} {len(lines)}" for b, lines in deck.fetched.sections.items())
        log(
            f"{deck.fetched.source}: {deck.fetched.name!r} [{boards}] — {len(deck.fetched.lines)} entries → {deck.path}"
        )

    if opts.dry_run:
        split = local_split(opts, deck)
        log(
            f"dry run: {name} → {out} (3x3 layout of {per_page()} cards, "
            f"format {deck.fmt}, fetch args {fetch_args_for(opts)}"
            f"{', alternate names allowed' if opts.alt_names else ''})"
        )
        if split:
            log_split(split, deck.fmt)
        if filler:
            log(f"fill: each PDF's last page from {filler.name} ({len(filler.cards)} card(s))")
        return BuildResult(name, out, None, None, None, 0, 0)

    cache = ImageCache(cache_dir()) if opts.use_cache and not opts.test_mode else None
    stage_images(opts, deck, cache)
    if move_tokens_last():
        log("tokens moved to the end of the sheet order")
    if opts.front_only:
        dropped = drop_backs(opts.front_only)
        missing = [n for n in opts.front_only if n not in dropped]
        if missing:
            raise BuildError(f"front-only: no double-faced card named {', '.join(repr(n) for n in missing)}")
        log(f"front face only (single-sided): {', '.join(dropped)}")

    if opts.tokens_only:
        pruned = prune_to_tokens()
        log(f"--tokens-only: dropped {pruned} non-token image(s)")
        if not engine.images_in(engine.FRONT):
            raise BuildError("this deck produces no tokens")

    filled = stage_fill(opts, filler, cache) if filler else 0

    rec = manifest.Recorder.load()
    local_files = {f.name for f in engine.images_in(engine.FRONT) if rec.lookup(f).image}
    if opts.trims:
        trimmed, unmatched = trim.apply_trims(opts.trims, local_files)
        if unmatched:
            raise BuildError(f"--trim: no card named {', '.join(repr(n) for n in unmatched)} in this deck")
        log(
            f"edge trim: {len(trimmed)} image(s) — " + ", ".join(f"{s.name} ({s.mm:g}mm)" for s in opts.trims)
        )

    fronts = engine.images_in(engine.FRONT)
    cards = len(fronts)
    if cards == 0:
        raise BuildError("no card images in game/front/")
    if own := sum(f.name in local_files for f in fronts):
        log(f"cards: {cards} ({cards - own} fetched, {own} from local images)")
    else:
        log(f"cards fetched: {cards}")

    clear_stale(out, name)
    pdfs = build_pdfs(opts, out, name)

    # Per-slot manifest: what is on which page, and the exact printing, so
    # `mtg-proxy redo` can queue a miscut or a skipped page later.
    sheets: dict[str, manifest.Sheet] = {}
    deferred: list[Entry] = []
    if not opts.test_mode:
        rec = manifest.Recorder.load()
        n = per_page()
        sheets[manifest.MAIN] = manifest.make_sheet(
            manifest.MAIN, pdfs.main, pdfs.pdf.name if pdfs.pdf else None, n, rec
        )
        if pdfs.duplex:
            sheets[manifest.DUPLEX] = manifest.make_sheet(
                manifest.DUPLEX, pdfs.duplex, pdfs.duplex_pdf.name if pdfs.duplex_pdf else None, n, rec
            )
        trims = {s.name: s.mm for s in opts.trims}
        for f in pdfs.deferred:
            c = rec.lookup(f)
            c.dfc = (engine.DOUBLE_SIDED / f.name).is_file()
            deferred.append(Entry.from_slot(c, name, "deferred", _trim_for(c, trims)))
    files = {manifest.MAIN: pdfs.main, manifest.DUPLEX: pdfs.duplex}
    blurry = scans.with_sharp(blurry_cards(files, sheets, rec)) if sheets else []
    printed = len(pdfs.main) + len(pdfs.duplex)

    (out / NOTES_NAME).write_text(
        notes.render(
            notes.NotesContext(
                name=name,
                cards=printed,
                duplex_dfc=opts.duplex_dfc,
                dfc_count=pdfs.dfc_count,
                foil=opts.foil,
                drawn_from=[f"{d['run']} ({d['pdf']})" for d in opts.drawn_from],
            )
        )
    )
    RunInfo(
        name=name,
        cards=printed,
        generated=date.today().isoformat(),
        proof_targets=bool(layout.proof_targets_mm()[0]),
        pdf=pdfs.pdf.name if pdfs.pdf else None,
        duplex_pdf=pdfs.duplex_pdf.name if pdfs.duplex_pdf else None,
        dfc_count=pdfs.dfc_count,
        trims={s.name: s.mm for s in opts.trims},
        decklist=deck.path.name
        if deck.path and deck.path.parent == out
        else (str(deck.path) if deck.path else None),
        source=deck.fetched.source if deck.fetched else None,
        deferred=len(deferred),
        options=opts.recorded(),
        sheets={k: v.as_dict() for k, v in sheets.items()},
        code=freshness.versions(),
        marks=layout.printed_marks(),
        paper=opts.paper,
        blurry=[b.as_dict() for b in blurry],
        drawn_from=list(opts.drawn_from),
    ).write(out)

    result = BuildResult(
        name, out, pdfs.pdf, pdfs.duplex_pdf, pdfs.dfc_count, printed, filled=filled, blurry=blurry
    )
    if deferred:
        backlog = Backlog.at(out.parent)
        backlog.add(deferred)
        backlog.save()
        result.deferred, result.backlog = deferred, backlog.path

    # Optional: print through the PC's Epson driver. The duplex PDF is deliberately NOT
    # sent — manual duplex on photo paper is a hands-on job.
    if opts.print_mode and pdfs.pdf:
        if main_blurry := scans.on_sheet(blurry, manifest.MAIN):
            scans.shout(scans.warning(main_blurry))
        try:
            printing.print_pdf(pdfs.pdf, opts.paper, say=log)
        except printing.PrintError as e:
            warn(f"warning: print failed: {e}. Print {pdfs.pdf} with: mtg-proxy print {pdfs.pdf}")
        if pdfs.duplex_pdf:
            log(
                f"NOTE: {pdfs.duplex_pdf.name} not sent — print it by hand with manual duplex (long-edge flip)."
            )
    return result


def entries_options(
    out: Path, run_name: str, cards: list[Entry], images_gone: tuple[str, str] | None = None, **kw
) -> BuildOptions:
    """Ready the run folder ``out/run_name`` for backlog entries, as `backlog build` and `duplex` build
    them, and return its build options (``kw`` adds to them): the cards' decklist in the folder, each
    card's trim, and the local images they were printed from copied into its images/, so the run (and
    a later rebuild of its manifest) reads them with --images like any deck; an alter gets its real
    card behind it again. ``images_gone`` is local.gather's way out of a moved image and of two."""
    run_dir = out / run_name
    images: Path | None = None
    if own := [(c.name, Path(c.image)) for c in cards if c.image]:
        images = run_dir / "images"
        try:
            local.gather(own, images, *(images_gone or ()))
        except local.LocalImageError as e:
            raise BuildError(str(e)) from e
    run_dir.mkdir(parents=True, exist_ok=True)
    deck = run_dir / f"{run_name}.txt"
    deck.write_text(decklist_text(cards))
    trims = {c.name: c.trim for c in cards if c.trim is not None}
    return BuildOptions(
        deck=str(deck),
        out_parent=out,
        front_only=[c.name for c in cards if c.front],
        include_basics=True,  # every line here is explicit
        trims=[trim.TrimSpec(n, mm) for n, mm in trims.items()],
        images=images,
        real_backs=[c.name for c in cards if c.image and c.dfc],  # alters: the real card behind
        **kw,
    )


def _trim_for(c: manifest.SlotCard, trims: dict[str, float]) -> float | None:
    """The --trim width that applied to this card in the run (run.json keys trims by the name as typed).
    ``all`` skips tokens and local images, as trim.apply_trims does."""
    if c.token:
        return None
    by_key = {trim.clean_name(n): mm for n, mm in trims.items()}
    return by_key.get(trim.clean_name(c.name), None if c.image else by_key.get("all"))


def blurry_cards(
    files: dict[str, list[Path]], sheets: dict[str, manifest.Sheet], rec: manifest.Recorder
) -> list[scans.Blurry]:
    """The cards on the sheets whose image measures blurry (scans.sharpness): the front, and on the
    duplex sheet the back too, which for an alter is the real card. Each printing and face once per
    sheet, in sheet order."""
    seen: set[tuple[str, ...]] = set()
    found: list[scans.Blurry] = []
    for key, sheet in sheets.items():
        for f, c in zip(files.get(key, []), sheet.cards, strict=True):
            split_back = f.stem.endswith("-back") and not f.exists()  # --split-faces: a back as a card
            faces = [("back" if split_back else "front", manifest.view_target(f))]
            if key == manifest.DUPLEX:
                faces.append(("back", engine.DOUBLE_SIDED / f.name))
            for face, path in faces:
                own = c.image if face == "front" and c.image else ""  # a back is never the local image
                ident = (key, face, c.set, c.cn, own or c.name)
                if ident in seen or not path.is_file():
                    continue
                seen.add(ident)
                try:
                    score = scans.sharpness(path)
                except (OSError, ValueError):  # not an image PIL reads; the PDF step would have said so
                    continue
                if score < scans.BLURRY_BELOW:
                    status = rec.scan_of(c.set, c.cn) if c.set and not own else ""
                    found.append(scans.Blurry(c.name, score, c.set, c.cn, own, face, key, status))
    return found


def print_summary(r: BuildResult, opts: BuildOptions) -> None:
    log("")
    log("=== DONE ===")
    if not r.pdf and not r.duplex_pdf:
        log(f"  (no sheet to print: all {len(r.deferred)} card(s) went to the backlog)")
    if r.pdf:
        log(f"  PDF:      {r.pdf}")
    if r.duplex_pdf:
        log(f"  Duplex:   {r.duplex_pdf} ({r.dfc_count} double-sided cards — manual duplex, long-edge flip)")
    if r.filled:
        log(f"  Filled:   {r.filled} card(s) from {opts.fill} on the last pages")
    log(f"  Notes:    mtg-proxy notes {r.name}")
    if r.out.parent == out_root().resolve():
        log("  Next:     mtg-proxy   (print and cut this run from the menu)")
    else:
        log(f"  Cut:      cd {os.path.relpath(r.out)} && mtg-proxy cut   (reads run.json)")
    if r.deferred:
        log(f"  Backlog:  {len(r.deferred)} card(s) deferred → {r.backlog}   (mtg-proxy backlog)")
    if r.blurry:  # last, so it is the thing on screen when the build ends
        scans.shout(scans.warning(r.blurry))
