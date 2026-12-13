"""Fetch a deck from Moxfield, Archidekt or an edh.land share link as an MTGA-format
decklist.

Moxfield and Archidekt expose the JSON their own front-ends load (unofficial but
stable). Every line from them carries the exact printing chosen on the site
(set + collector number) — the Scryfall fetch honors those over its
--prefer_* art flags. Private decks are not reachable.

An edh.land share link (edh.land/s/<id>) is read from edh.land's own API. Its lines
carry names only: edh.land has no printing picker, so the fetch picks printings by
its --prefer_* flags.

Boards are unified across sources:

  main         the deck proper (Moxfield: commanders + companions + mainboard;
               Archidekt: every card whose primary category is "included in deck";
               edh.land: the commander(s), the cards and the basics, its only board)
  side         Moxfield sideboard / Archidekt "Sideboard" category
  considering  Moxfield maybeboard ("Considering", which the site can't export) /
               Archidekt "Maybeboard" category

A fetch takes one board or several (``make --board main,side``): the decklist it saves keeps them
apart under MTGA's section headers (Deck, Sideboard, Maybeboard), which every reader here skips,
so a card on two boards is two lines and prints once for each.

The JSON→lines conversion is pure (``moxfield_entries`` / ``archidekt_entries`` /
``edhland_entries``) so it can be tested against recorded fixtures without network.
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/128.0 Safari/537.36"
)
BOARDS = ("main", "side", "considering")
BOARD_ALIASES = {
    "mainboard": "main",
    "sideboard": "side",
    "maybe": "considering",
    "maybeboard": "considering",
}
# What the operator calls each board, in messages.
BOARD_WORDS = {"main": "main deck", "side": "sideboard", "considering": "considering cards"}
# The MTGA section header each board's lines go under in a decklist of several boards.
SECTION_HEADERS = {"main": "Deck", "side": "Sideboard", "considering": "Maybeboard"}


class DeckError(Exception):
    """A user-facing deck fetch problem (bad URL, private deck, empty board)."""


def normalize_board(board: str) -> str:
    b = BOARD_ALIASES.get(board.lower(), board.lower())
    if b not in BOARDS:
        raise DeckError(f"unknown board {board!r} (use: {', '.join(BOARDS)})")
    return b


def normalize_boards(boards: str | Iterable[str]) -> list[str]:
    """The boards asked for, repeated or comma-separated (``main,side``), aliases allowed, as a list
    in BOARDS order with each board once."""
    asked = [boards] if isinstance(boards, str) else list(boards)
    names = {normalize_board(b.strip()) for part in asked for b in part.split(",") if b.strip()}
    if not names:
        raise DeckError(f"no board given (use: {', '.join(BOARDS)})")
    return [b for b in BOARDS if b in names]


def say_boards(boards: Iterable[str]) -> str:
    """``the sideboard and the considering cards``"""
    return " and ".join(f"the {BOARD_WORDS[b]}" for b in boards)


def slugify(name: str, fallback: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or fallback


def format_line(qty: int, name: str, set_code: str, cn: str) -> str:
    return f"{qty} {name} ({set_code.upper()}) {cn}" if set_code and cn else f"{qty} {name}"


@dataclass
class Entries:
    """Lines for the requested board plus which boards were non-empty (for the error message)."""

    lines: list[str]
    nonempty_boards: list[str] = field(default_factory=list)


# --- Moxfield ---------------------------------------------------------------
MOXFIELD_API = "https://api2.moxfield.com/v3/decks/all/{}"
# Moxfield board keys per unified board. "main" folds in the commander/companion
# boards so a Commander deck comes out whole.
MOXFIELD_BOARDS = {
    "main": ["commanders", "companions", "mainboard"],
    "side": ["sideboard"],
    "considering": ["maybeboard"],
}


def moxfield_entries(deck: dict, board: str) -> Entries:
    boards = deck.get("boards", {})
    lines = []
    for key in MOXFIELD_BOARDS[board]:
        for v in boards.get(key, {}).get("cards", {}).values():
            c = v.get("card", {})
            name = c.get("name", "")
            if not name:
                continue
            lines.append(format_line(v.get("quantity", 1), name, c.get("set", ""), c.get("cn", "")))
    nonempty = [b for b, keys in MOXFIELD_BOARDS.items() if any(boards.get(k, {}).get("count") for k in keys)]
    return Entries(sorted(lines, key=str.lower), nonempty)


# --- Archidekt --------------------------------------------------------------
ARCHIDEKT_API = "https://archidekt.com/api/decks/{}/"
# Archidekt's built-in non-deck categories, by lower-cased name.
ARCHIDEKT_CATEGORY_BOARD = {"sideboard": "side", "maybeboard": "considering"}


def archidekt_board_of(entry: dict, in_deck: dict[str, bool]) -> str:
    """Which unified board an Archidekt card sits on (primary-category rule)."""
    cats = entry.get("categories") or []
    if not cats:
        return "main"
    primary = cats[0]
    if in_deck.get(primary, True):
        return "main"
    return ARCHIDEKT_CATEGORY_BOARD.get(primary.lower(), "other")


def archidekt_entries(deck: dict, board: str) -> Entries:
    in_deck = {c.get("name", ""): bool(c.get("includedInDeck", True)) for c in deck.get("categories", [])}
    lines, seen = [], set()
    for v in deck.get("cards", []):
        b = archidekt_board_of(v, in_deck)
        seen.add(b)
        if b != board:
            continue
        c = v.get("card") or {}
        name = (c.get("oracleCard") or {}).get("name") or c.get("displayName") or ""
        if not name:
            continue
        set_code = (c.get("edition") or {}).get("editioncode") or ""
        lines.append(format_line(v.get("quantity", 1), name, set_code, c.get("collectorNumber") or ""))
    return Entries(sorted(lines, key=str.lower), sorted(seen - {"other"}))


# --- edh.land ---------------------------------------------------------------
# edh.land's Share link stores the deck on edh.land's server and copies edh.land/s/<id>; the
# API answers the stored deck as JSON (worker/shares.ts in edh.land, in the formeriet
# workspace). The fields read here: name; commander and partner as {name, id, slug}; cards as
# [{name, ...}], one each, by front-face name, which Scryfall's exact-name lookup takes; basics
# as {name: count}.
EDHLAND_API = "https://edh.land/api/shares/{}"


def edhland_entries(deck: dict, board: str) -> Entries:
    counts: dict[str, int] = {}
    for card in [deck.get("commander"), deck.get("partner"), *deck.get("cards", [])]:
        name = (card or {}).get("name")
        if name:
            counts[name] = counts.get(name, 0) + 1
    for name, n in (deck.get("basics") or {}).items():
        if n > 0:
            counts[name] = counts.get(name, 0) + n
    lines = [format_line(n, name, "", "") for name, n in counts.items()] if board == "main" else []
    return Entries(sorted(lines, key=str.lower), ["main"] if counts else [])


# --- Sources ----------------------------------------------------------------
@dataclass(frozen=True)
class Source:
    name: str
    url_pattern: re.Pattern[str]
    # The deck's JSON from its id, from the site's API.
    load: Callable[[str], dict]
    entries: Callable[[dict, str], Entries]
    id_pattern: re.Pattern[str]
    # What a 403 or 404 means, for the error message.
    missing: str = "{source} deck {id!r} not found — private decks are not visible"
    # The boards a deck of this site has.
    boards: tuple[str, ...] = BOARDS


SOURCES = (
    Source(
        "moxfield",
        re.compile(r"moxfield\.com/decks/([A-Za-z0-9_-]+)"),
        lambda deck_id: fetch_json(MOXFIELD_API.format(deck_id)),
        moxfield_entries,
        re.compile(r"[A-Za-z0-9_-]+"),
    ),
    Source(
        "archidekt",
        re.compile(r"archidekt\.com/(?:api/)?decks/(\d+)"),
        lambda deck_id: fetch_json(ARCHIDEKT_API.format(deck_id)),
        archidekt_entries,
        re.compile(r"\d+"),
    ),
    Source(
        "edh.land",
        re.compile(r"edh\.land/s/([0-9A-Za-z]{10})"),
        lambda deck_id: fetch_json(EDHLAND_API.format(deck_id)),
        edhland_entries,
        re.compile(r"[0-9A-Za-z]{10}"),
        "no deck is shared at edh.land/s/{id}; copy the link again with Share link",
        ("main",),
    ),
)


def match_source(ref: str) -> tuple[Source, str] | None:
    """(source, deck id) when ``ref`` is a deck URL of a known site, else None."""
    for src in SOURCES:
        m = src.url_pattern.search(ref)
        if m:
            return src, m.group(1)
    return None


def is_deck_url(ref: str) -> bool:
    return match_source(ref) is not None


@dataclass
class FetchedDeck:
    source: str
    name: str
    # Each board's lines, in BOARDS order: the boards asked for that have cards.
    sections: dict[str, list[str]]
    # Boards asked for that print nothing (empty, or the site has none), said as a warning.
    notes: list[str] = field(default_factory=list)

    @property
    def boards(self) -> list[str]:
        return list(self.sections)

    @property
    def lines(self) -> list[str]:
        return [line for lines in self.sections.values() for line in lines]

    @property
    def slug(self) -> str:
        return slugify(self.name, "deck")

    @property
    def file_stem(self) -> str:
        """The run's name: the deck's slug, then the other boards it prints. ``<deck>`` for the main
        deck, ``<deck>-side`` for the sideboard alone, ``<deck>-with-side-and-considering`` for the
        main deck and both."""
        extra = "-and-".join(b for b in self.boards if b != "main")
        if not extra:
            return self.slug
        return f"{self.slug}-with-{extra}" if "main" in self.sections else f"{self.slug}-{extra}"

    @property
    def text(self) -> str:
        if len(self.sections) == 1:
            return "\n".join(self.lines) + "\n"
        return (
            "\n\n".join("\n".join([SECTION_HEADERS[b], *lines]) for b, lines in self.sections.items()) + "\n"
        )


def fetch_json(url: str, timeout: int = 30, body: dict | None = None) -> dict:
    # Plain urllib with a browser User-Agent; both sites answer that fine (2026-08).
    headers = {"User-Agent": UA, "Accept": "application/json"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as r:  # fixed https hosts
        return json.load(r)


def fetch_deck(ref: str, boards: str | Iterable[str] = "main", source_name: str | None = None) -> FetchedDeck:
    """Fetch ``ref`` (deck URL, or bare id with ``source_name``) as a decklist of ``boards``.

    A board asked for that is empty, or that the site doesn't have (edh.land has only the main
    deck), becomes a note on the deck while another board has cards, and an error when none has."""
    asked = normalize_boards(boards)
    matched = match_source(ref)
    if matched:
        src, deck_id = matched
    else:
        src = next((s for s in SOURCES if s.name == source_name), None)
        if src is None or not src.id_pattern.fullmatch(ref):
            raise DeckError(f"can't find a Moxfield or Archidekt deck, or an edh.land share link, in {ref!r}")
        deck_id = ref
    try:
        deck = src.load(deck_id)
    except urllib.error.HTTPError as e:
        if e.code in (403, 404):
            raise DeckError(src.missing.format(source=src.name, id=deck_id)) from e
        raise DeckError(f"{src.name} API returned HTTP {e.code}") from e
    except urllib.error.URLError as e:
        raise DeckError(f"{src.name} unreachable: {e.reason}") from e
    name = deck.get("name") or deck_id
    unknown = [b for b in asked if b not in src.boards]
    if unknown == asked:
        raise DeckError(f"{_only_main(src.name, unknown)}: only Moxfield and Archidekt decks have boards")
    notes = [f"{_only_main(src.name, unknown)}, so that is all this prints"] if unknown else []
    sections: dict[str, list[str]] = {}
    nonempty: list[str] = []
    for b in asked:
        if b in src.boards:
            entries = src.entries(deck, b)
            nonempty = entries.nonempty_boards
            if entries.lines:
                sections[b] = entries.lines
    empty = [b for b in asked if b in src.boards and b not in sections]
    have = f"non-empty boards: {', '.join(nonempty) or 'none'}"
    if not sections:
        says = " and ".join(repr(b) for b in empty)
        board, are = ("boards", "are") if len(empty) > 1 else ("board", "is")
        raise DeckError(f"{board} {says} of {name!r} {are} empty ({have})")
    if empty:
        notes.append(f"{name!r} has {_no(empty)}, so this prints {say_boards(sections)} ({have})")
    return FetchedDeck(src.name, name, sections, notes)


def _only_main(source: str, unknown: list[str]) -> str:
    return f"an {source} deck has only a main deck, {_no(unknown)}"


def _no(boards: list[str]) -> str:
    return "no " + " or ".join(BOARD_WORDS[b] for b in boards)


# Scryfall layouts the engine prints as double-sided (plugins/mtg/scryfall.py double_sided_layouts).
DOUBLE_SIDED_LAYOUTS = {"transform", "modal_dfc", "double_faced_token", "reversible_card", "meld"}


def is_double_sided(name: str, set_code: str = "", cn: str = "") -> bool | None:
    """Ask Scryfall whether this printing (or, without set/cn, this card) has a back face.
    None when Scryfall can't be reached or doesn't know the card."""
    if set_code and cn:
        url = f"https://api.scryfall.com/cards/{set_code.lower()}/{urllib.parse.quote(cn)}"
    else:
        url = "https://api.scryfall.com/cards/named?" + urllib.parse.urlencode({"exact": name})
    try:
        card = fetch_json(url, timeout=15)
    except (urllib.error.URLError, ValueError, OSError):
        return None
    return card.get("layout") in DOUBLE_SIDED_LAYOUTS


COLLECTION_API = "https://api.scryfall.com/cards/collection"
COLLECTION_MAX = 75  # identifiers Scryfall takes per request


def are_double_sided(cards: list[tuple[str, str, str]]) -> list[bool | None]:
    """``is_double_sided`` for many (name, set, cn) at once, 75 a request. None for a card Scryfall
    doesn't know, and for every card of a request that fails."""
    out: list[bool | None] = []
    for start in range(0, len(cards), COLLECTION_MAX):
        # Looked up by name, /cards/collection knows a double-faced card by its front face only.
        chunk = [
            (re.split(r"\s+//?\s+", name)[0], s.lower(), cn)
            for name, s, cn in cards[start : start + COLLECTION_MAX]
        ]
        ids = [{"set": s, "collector_number": cn} if s and cn else {"name": name} for name, s, cn in chunk]
        try:
            found = fetch_json(COLLECTION_API, body={"identifiers": ids}).get("data", [])
        except (urllib.error.URLError, ValueError, OSError):
            found = []
        two: dict[object, bool] = {}
        for card in found:
            double = card.get("layout") in DOUBLE_SIDED_LAYOUTS
            two[(card["set"], card["collector_number"])] = double
            two[re.split(r"\s+//\s+", card["name"])[0].lower()] = double
        out += [two.get((s, cn) if s and cn else name.lower()) for name, s, cn in chunk]
    return out
