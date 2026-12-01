"""Which card images will print blurry, measured on the image itself, and the loud warning for them.

Every Scryfall PNG is 745 x 1040, whatever it was made from, so its size says nothing. Scryfall's own
rating (``image_status``) doesn't either: on 2026-12-01 it called 12 of one deck's 99 real-card backs
``lowres``, and only the three 30th Anniversary Edition (30A) duals printed blurry.

What does tell is the card's type. A real scan renders the name, type line and rules text sharp
whatever the art style, and an image enlarged from a small source has nothing sharp anywhere.
:func:`sharpness` scales the image to 745 x 1040 (about 300 dpi on the card), takes what halving it
and enlarging it again loses, and returns that loss in the card's sharpest 2% of 48-pixel tiles.
Measured on 2026-12-01 over 218 real backs, 991 cached Scryfall images and 253 of the Batman deck's
own renders: the 30A cards 2.9 to 4.7, a phone photo of a foil Rogue's Passage (SLD) 6.5, everything
else 10.0 and up (a digital Tropical Island render 10.0, the median scan 28, a comic-style Anguished
Unmaking 28.5). Below 8 is blurry. On drawn test cards, an image made at half that size (150 dpi)
measures about 9, soft but past the line; at a third, 4.4.

The build measures every image on its sheets, names the blurry ones in run.json, and ends with the
warning; ``print`` repeats it for the sheet it sends. A script that builds with mtg-proxy's engine
from images it got itself measures them with :func:`sharpness` and records them the same way.
"""

from __future__ import annotations

import os
import sys
import time
import urllib.error
import urllib.parse
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import TextIO

import numpy as np
from PIL import Image

from .decks import fetch_json
from .manifest import DUPLEX, MAIN
from .paths import SIDECAR_NAME
from .sidecar import RunInfo

BLURRY_BELOW = 8.0
MEASURE_SIZE = (745, 1040)  # Scryfall's PNG size: 300 dpi across a 63 mm card
TILE = 48
MARGIN = 0.06  # of each side, left out: the rounded corners and the border
SEARCH_API = "https://api.scryfall.com/cards/search"
FIX = "Pin a sharp printing in the decklist (Name (SET) number), or use a sharper image with --images."


def sharpness(path: Path) -> float:
    """How much fine detail the sharpest part of the card holds (see the module docstring)."""
    with Image.open(path) as im:
        if im.mode in ("RGBA", "LA", "P"):  # Scryfall's transparent corners: flatten them
            rgba = im.convert("RGBA")
            im = Image.new("RGB", rgba.size, (128, 128, 128))
            im.paste(rgba, mask=rgba.getchannel("A"))
        g = im.convert("L")
    if g.size != MEASURE_SIZE:
        g = g.resize(MEASURE_SIZE, Image.Resampling.LANCZOS)
    w, h = MEASURE_SIZE
    mx, my = int(w * MARGIN), int(h * MARGIN)
    g = g.crop((mx, my, w - mx, h - my))
    half = g.resize((g.width // 2, g.height // 2), Image.Resampling.LANCZOS)
    lost = np.asarray(g, float) - np.asarray(half.resize(g.size, Image.Resampling.LANCZOS), float)
    rows, cols = lost.shape[0] // TILE, lost.shape[1] // TILE
    tiles = lost[: rows * TILE, : cols * TILE].reshape(rows, TILE, cols, TILE)
    return float(np.percentile(np.sqrt((tiles**2).mean(axis=(1, 3))), 98))


@dataclass(frozen=True)
class Blurry:
    name: str
    score: float = 0.0  # sharpness(); below BLURRY_BELOW
    set: str = ""
    cn: str = ""
    image: str = ""  # your own image (--images) when that is the blurry one
    face: str = "front"  # front | back (a duplex card's back, an alter's real card)
    sheet: str = ""  # manifest.MAIN | manifest.DUPLEX, "" when not known
    status: str = ""  # Scryfall's image_status, for the record; it doesn't decide
    sharp: tuple[str, ...] = ()  # high-res paper printings of the card, newest first ("SUM 289")

    @property
    def line(self) -> str:
        what = f"{self.name} ({self.set.upper()}) {self.cn}" if self.set and not self.image else self.name
        if self.image:
            what += f" (your image {Path(self.image).name})"
        return what + (", back" if self.face == "back" else "")

    def as_dict(self) -> dict:
        return {**asdict(self), "score": round(self.score, 1), "sharp": list(self.sharp)}

    @classmethod
    def from_dict(cls, d: dict) -> Blurry:
        known = {k: v for k, v in d.items() if k in cls.__dataclass_fields__}
        return cls(**{**known, "sharp": tuple(known.get("sharp", ()))})


def sharp_printings(name: str, limit: int = 3) -> tuple[str, ...]:
    """Up to ``limit`` paper printings of the card Scryfall has a high-res scan of, newest first.
    Every one measured sharp on 2026-12-01. Empty when there are none or Scryfall can't be reached."""
    q = f'!"{name}" is:hires game:paper'
    url = f"{SEARCH_API}?{urllib.parse.urlencode({'q': q, 'unique': 'prints', 'order': 'released'})}"
    try:
        cards = fetch_json(url, timeout=15).get("data", [])  # a search with no match is a 404
    except (urllib.error.URLError, ValueError, OSError):
        return ()
    return tuple(f"{c['set'].upper()} {c['collector_number']}" for c in cards[:limit])


def with_sharp(blurry: Sequence[Blurry]) -> list[Blurry]:
    """Each Scryfall printing with the sharp printings it could be pinned to instead (a search each)."""
    out = []
    for b in blurry:
        if b.set and not b.image:
            time.sleep(0.1)  # Scryfall asks for at most 10 requests a second
            b = replace(b, sharp=sharp_printings(b.name))
        out.append(b)
    return out


def warning(blurry: Sequence[Blurry], fix: str = FIX) -> list[str]:
    """The lines of the warning: every blurry card, how it measured and what to use instead."""
    n = len(blurry)
    lines = [
        f"WARNING: {n} card{'s' if n != 1 else ''} will print BLURRY: "
        f"{'its image has' if n == 1 else 'their images have'} no sharp detail, not even in the type",
        f"(sharpness under {BLURRY_BELOW:g}; a scan scores 10 or more)",
    ]
    width = max(len(b.line) for b in blurry)
    for b in blurry:
        notes = [f"Scryfall: {b.status}"] if b.status else []
        if b.sharp:
            notes.append(f"sharp printings: {', '.join(b.sharp)}")
        elif b.set and not b.image:
            notes.append("no high-res paper printing on Scryfall")
        lines.append(f"  {b.line:<{width}}  {b.score:4.1f}  {'   '.join(notes)}".rstrip())
    lines.append(fix)
    return lines


def shout(lines: Sequence[str], file: TextIO | None = None) -> None:
    """``lines`` in a frame of !, bold red on a terminal, on stderr."""
    out = file or sys.stderr
    bar = "!" * (max(map(len, lines)) + 6)
    framed = ["", bar, *(f"!!  {line}" for line in lines), bar, ""]
    color = out.isatty() and not os.environ.get("NO_COLOR")
    for line in framed:
        print(f"\033[1;31m{line}\033[0m" if color and line else line, file=out, flush=True)


def on_sheet(blurry: Iterable[Blurry], sheet: str) -> list[Blurry]:
    """The cards of ``blurry`` printed on ``sheet``; a card whose sheet isn't known counts on every one."""
    return [b for b in blurry if b.sheet in ("", sheet)]


def from_run(raw: Iterable[dict]) -> list[Blurry]:
    """RunInfo.blurry back as Blurry."""
    return [Blurry.from_dict(d) for d in raw]


def for_pdf(pdf: Path) -> list[Blurry]:
    """The blurry cards on ``pdf``, from the run.json beside it; none without one."""
    try:
        info = RunInfo.read(pdf.parent / SIDECAR_NAME)
    except (OSError, ValueError, TypeError):
        return []
    blurry = from_run(info.blurry)
    if pdf.name == info.duplex_pdf:
        return on_sheet(blurry, DUPLEX)
    if pdf.name == info.pdf:
        return on_sheet(blurry, MAIN)
    return blurry
