"""``make --fill DECK``: cards from another deck on the empty slots of each PDF's last page.

A sheet is nine cards whether or not the deck has nine left, so the last page of the main PDF and
of the duplex PDF usually wastes paper and laminate. :func:`pick` goes down the filler deck in its
order and gives each card to the sheet it prints on: single-sided cards to the main PDF, double-faced
ones to the duplex PDF. A sheet with no cards of the deck's own gets none, and no page is ever added.

The filler cards are fetched after the deck, numbered from :data:`INDEX_BASE`, so they come last on
their sheet and the deck's own cards keep the pages and slots they have without ``--fill``.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from . import local
from .decks import fetch_deck, format_line, is_deck_url
from .manifest import DUPLEX, MAIN

INDEX_BASE = 20000  # above any deck index and the tokens (build.TOKEN_INDEX_BASE)
INDEX_MAX = INDEX_BASE + 99  # two last pages hold far fewer; "1996 World Champion" on line 2 reads as 21996
SHEET_NAMES = {MAIN: "main sheet", DUPLEX: "duplex sheet"}
KINDS = {MAIN: "single-sided", DUPLEX: "double-faced"}


class FillError(Exception):
    """A user-facing problem with --fill (no such file, a format it can't read, an empty deck)."""


@dataclass(frozen=True)
class Card:
    """One physical card of the filler deck."""

    name: str
    set: str = ""
    cn: str = ""

    @property
    def key(self) -> str:
        return card_key(self.name)

    @property
    def line(self) -> str:
        return format_line(1, self.name, self.set, self.cn)


@dataclass
class FillDeck:
    name: str
    cards: list[Card]


@dataclass
class Picks:
    cards: list[tuple[Card, str]] = field(default_factory=list)  # (card, MAIN | DUPLEX)
    free: dict[str, int] = field(default_factory=dict)  # slots still empty
    unknown: list[Card] = field(default_factory=list)  # Scryfall couldn't say how many faces

    def on(self, sheet: str) -> list[Card]:
        return [c for c, s in self.cards if s == sheet]


def card_key(name: str) -> str:
    """Same card, however the line spells it: ``Fell the Profane``, ``… // Fell Mire``, ``… / Fell Mire``."""
    return local.slug(re.split(r"\s+//?\s+", name)[0])


def is_fill_image(file: Path) -> bool:
    """A filler card's image in game/front, whichever run left it there."""
    m = re.match(r"\d+", file.name)
    return m is not None and INDEX_BASE < int(m[0]) <= INDEX_MAX


def read_deck(ref: str, fmt: str, board: str, read_lines: local.ReadLines) -> FillDeck:
    """The filler deck, one Card per copy: a deck URL (Moxfield, Archidekt, an edh.land share link)
    or a decklist file in ``fmt``."""
    if is_deck_url(ref):
        fetched = fetch_deck(ref, board)
        name, text, fmt = fetched.slug, fetched.text, "mtga"
    else:
        path = Path(ref)
        if not path.is_file():
            raise FillError(f"--fill decklist not found: {ref}")
        if fmt.lower() not in local.FORMATS:
            raise FillError(f"--fill works with the {', '.join(local.FORMATS)} formats, not {fmt!r}")
        name, text = path.stem, path.read_text()
    cards = [
        Card(n, set_code.lower(), cn)
        for n, set_code, cn, qty in filter(None, read_lines(text.splitlines(), fmt))
        for _ in range(qty)
    ]
    if not cards:
        raise FillError(f"--fill {ref}: no cards in it (format {fmt})")
    return FillDeck(name, cards)


def free_slots(counts: dict[str, int], per_page: int) -> dict[str, int]:
    """Empty slots on each sheet's last page; a sheet with no cards is not printed and has none."""
    return {sheet: -n % per_page for sheet, n in counts.items()}


def pick(
    deck: FillDeck,
    free: dict[str, int],
    have: set[str],
    faces: Callable[[list[Card]], list[bool | None]],
    *,
    duplex_dfc: bool,
    basics: bool,
) -> Picks:
    """Which filler cards go on which sheet, in the filler deck's order.

    Cards the deck already prints (``have``, by card_key) are left out, as are basic lands unless the
    build includes them. ``faces`` says whether each card is double-faced (None: unknown, left out).
    Without ``duplex_dfc`` (--split-faces, --foil) a double-faced card takes two main-sheet slots.
    """
    picks = Picks(free=dict(free))
    wanted = [c for c in deck.cards if c.key not in have and (basics or not local.is_basic(c.name))]
    if not any(picks.free.values()) or not wanted:
        return picks
    for card, two in zip(wanted, faces(wanted), strict=True):
        if two is None:
            picks.unknown.append(card)
            continue
        sheet = DUPLEX if two and duplex_dfc else MAIN
        slots = 2 if two and not duplex_dfc else 1
        if picks.free.get(sheet, 0) >= slots:
            picks.free[sheet] -= slots
            picks.cards.append((card, sheet))
    return picks


def report(picks: Picks, deck: FillDeck) -> list[str]:
    """What the operator is told before the sheets are built."""
    lines = []
    for sheet, label in SHEET_NAMES.items():
        if cards := picks.on(sheet):
            lines.append(
                f"fill: {len(cards)} card(s) of {deck.name} on the {label}: " + ", ".join(map(_front, cards))
            )
        if left := picks.free.get(sheet, 0):
            kind = "" if sheet == MAIN and DUPLEX not in picks.free else f"{KINDS[sheet]} "
            lines.append(
                f"NOTE: {left} slot(s) stay empty on the {label}: {deck.name} has no more {kind}cards for it"
            )
    if picks.unknown:
        lines.append(
            "NOTE: not used as fill, Scryfall couldn't look them up: " + ", ".join(map(_front, picks.unknown))
        )
    return lines


def _front(card: Card) -> str:
    return re.split(r"\s+//?\s+", card.name)[0]
