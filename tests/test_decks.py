from __future__ import annotations

import json
import urllib.error
from pathlib import Path

import pytest

from mtgproxy import decks
from mtgproxy.decks import (
    DeckError,
    archidekt_entries,
    fetch_deck,
    match_source,
    moxfield_entries,
    normalize_board,
    normalize_boards,
)


def test_archidekt_main_board_follows_primary_category(archidekt_json):
    e = archidekt_entries(archidekt_json, "main")
    assert len(e.lines) == 4
    names = [line.split(" ", 1)[1] for line in e.lines]
    assert names == sorted(names, key=str.lower)
    assert any(
        line.startswith("1 Xyris, the Writhing Storm (") for line in e.lines
    )  # commander counts as main
    assert any(
        "Mischievous Catgeist // Catlike Curiosity (VOW) 69" in line for line in e.lines
    )  # DFC full name
    assert "1 Uncategorized Card (LEA) 1" in e.lines  # no category → in deck
    assert not any("Maybe" in line or "No Printing" in line for line in e.lines)
    assert e.nonempty_boards == ["considering", "main", "side"]


def test_archidekt_side_and_considering(archidekt_json):
    assert archidekt_entries(archidekt_json, "considering").lines == ["1 Zzz Maybe Card (M21) 12"]
    # No set/collector number → bare "qty name" line, quantity preserved.
    assert archidekt_entries(archidekt_json, "side").lines == ["2 No Printing Card"]


def test_moxfield_boards(moxfield_json):
    main = moxfield_entries(moxfield_json, "main").lines
    assert main == [
        "1 Agadeem's Awakening // Agadeem, the Undercrypt (ZNR) 90",
        "1 Orah, Skyclave Hierophant (ZNR) 237",
        "1 Sol Ring (CMM) 464",
    ]
    assert moxfield_entries(moxfield_json, "considering").lines == ["1 Smothering Tithe"]
    e = moxfield_entries(moxfield_json, "side")
    assert e.lines == [] and e.nonempty_boards == ["main", "considering"]


@pytest.mark.parametrize(
    ("ref", "expected"),
    [
        ("https://moxfield.com/decks/AbC-12_x", ("moxfield", "AbC-12_x")),
        ("https://www.moxfield.com/decks/AbC/primer", ("moxfield", "AbC")),
        ("https://archidekt.com/decks/1585124/baby_lasagna", ("archidekt", "1585124")),
        ("https://archidekt.com/api/decks/42/", ("archidekt", "42")),
        ("decks/mydeck.txt", None),
        ("https://example.com/decks/1", None),
    ],
)
def test_match_source(ref, expected):
    got = match_source(ref)
    assert (got and (got[0].name, got[1])) == expected


def test_normalize_board_aliases_and_errors():
    assert normalize_board("Maybeboard") == "considering"
    assert normalize_board("SIDEBOARD") == "side"
    with pytest.raises(DeckError, match="unknown board"):
        normalize_board("commander")


def test_boards_repeat_or_come_as_a_list_in_board_order():
    assert normalize_boards("side") == ["side"]
    assert normalize_boards(["considering", "main"]) == ["main", "considering"]
    assert normalize_boards(["main,Sideboard", "maybe", "main"]) == ["main", "side", "considering"]
    with pytest.raises(DeckError, match="unknown board 'commander'"):
        normalize_boards("main,commander")
    with pytest.raises(DeckError, match="no board given"):
        normalize_boards([" , "])


def test_several_boards_print_together_each_card_once_per_board(monkeypatch, moxfield_json):
    """The considering board's Sol Ring is a second physical card: two lines, one under the Maybeboard
    header, which every decklist reader skips."""
    tithe = moxfield_json["boards"]["maybeboard"]["cards"]
    tithe["x"] = {"quantity": 1, "card": {"name": "Sol Ring", "set": "cmm", "cn": "464"}}
    monkeypatch.setattr(decks, "fetch_json", lambda url, timeout=30: moxfield_json)
    d = fetch_deck("https://moxfield.com/decks/x", ["main", "considering"])
    assert d.boards == ["main", "considering"] and d.notes == []
    assert d.file_stem == "orah-test-deck-with-considering"
    assert d.text == (
        "Deck\n"
        "1 Agadeem's Awakening // Agadeem, the Undercrypt (ZNR) 90\n1 Orah, Skyclave Hierophant (ZNR) 237\n"
        "1 Sol Ring (CMM) 464\n\n"
        "Maybeboard\n1 Smothering Tithe\n1 Sol Ring (CMM) 464\n"
    )
    assert d.lines.count("1 Sol Ring (CMM) 464") == 2
    alone = fetch_deck("https://moxfield.com/decks/x", "considering")
    assert alone.file_stem == "orah-test-deck-considering" and not alone.text.startswith("Maybeboard")


@pytest.mark.parametrize(
    ("boards", "stem"),
    [
        (["main"], "deck"),
        (["side"], "deck-side"),
        (["considering"], "deck-considering"),
        (["main", "side"], "deck-with-side"),
        (["main", "side", "considering"], "deck-with-side-and-considering"),
        (["side", "considering"], "deck-side-and-considering"),
    ],
)
def test_a_run_is_named_after_the_boards_it_prints(boards, stem):
    assert decks.FetchedDeck("moxfield", "Deck", {b: ["1 Sol Ring"] for b in boards}).file_stem == stem


def test_an_empty_board_is_a_note_while_another_has_cards(monkeypatch, moxfield_json, archidekt_json):
    monkeypatch.setattr(decks, "fetch_json", lambda url, timeout=30: moxfield_json)
    d = fetch_deck("https://moxfield.com/decks/x", "main,side")
    assert d.boards == ["main"] and d.file_stem == "orah-test-deck"  # the run it is: the main deck
    assert d.notes == [
        "'Orah Test Deck' has no sideboard, so this prints the main deck (non-empty boards: main, considering)"
    ]
    with pytest.raises(DeckError, match="board 'side' of 'Orah Test Deck' is empty"):
        fetch_deck("https://moxfield.com/decks/x", "side")
    monkeypatch.setattr(decks, "fetch_json", lambda url, timeout=30: archidekt_json)
    d = fetch_deck("https://archidekt.com/decks/1/x", ["main", "side", "considering"])
    assert d.boards == ["main", "side", "considering"] and d.notes == []
    assert "Sideboard\n2 No Printing Card\n" in d.text


def test_an_edhland_link_says_it_has_only_a_main_deck(monkeypatch):
    monkeypatch.setattr(decks, "fetch_json", lambda url, timeout=30: SHARE)
    d = fetch_deck("https://edh.land/s/2uZa835SGF", ["main", "side", "considering"])
    assert d.boards == ["main"] and d.file_stem == "lim-d-l-test"
    assert d.notes == [
        "an edh.land deck has only a main deck, no sideboard or considering cards, so that is all this prints"
    ]


def test_fetch_deck_end_to_end_with_stubbed_http(monkeypatch, archidekt_json):
    seen = {}

    def fake(url, timeout=30):
        seen["url"] = url
        return archidekt_json

    monkeypatch.setattr(decks, "fetch_json", fake)
    d = fetch_deck("https://archidekt.com/decks/1585124/baby_lasagna", "maybe")
    assert seen["url"] == "https://archidekt.com/api/decks/1585124/"
    assert d.source == "archidekt" and d.boards == ["considering"]
    assert d.slug == "buffs-by-hans" and d.file_stem == "buffs-by-hans-considering"
    assert d.text.endswith("\n")


def test_fetch_deck_accepts_bare_id_with_source(monkeypatch, archidekt_json):
    urls = []
    monkeypatch.setattr(decks, "fetch_json", lambda url, timeout=30: urls.append(url) or archidekt_json)
    assert fetch_deck("12345", source_name="archidekt").source == "archidekt"
    assert urls == ["https://archidekt.com/api/decks/12345/"]
    with pytest.raises(DeckError, match="can't find"):
        fetch_deck("not-numeric", source_name="archidekt")


def test_fetch_deck_errors(monkeypatch, moxfield_json):
    monkeypatch.setattr(decks, "fetch_json", lambda url, timeout=30: moxfield_json)
    with pytest.raises(
        DeckError, match="board 'side' of 'Orah Test Deck' is empty \\(non-empty boards: main, considering\\)"
    ):
        fetch_deck("https://moxfield.com/decks/x", "side")
    with pytest.raises(DeckError, match="can't find"):
        fetch_deck("not a url")

    def gone(url, timeout=30):
        raise urllib.error.HTTPError(url, 404, "nf", {}, None)

    monkeypatch.setattr(decks, "fetch_json", gone)
    with pytest.raises(DeckError, match="private decks"):
        fetch_deck("https://moxfield.com/decks/nope")


# --- edh.land share links (tests/fixtures/edhland_share.json, in the shape the API answers) ---
SHARE = json.loads((Path(__file__).parent / "fixtures" / "edhland_share.json").read_text())


@pytest.mark.parametrize(
    ("ref", "expected"),
    [
        ("https://edh.land/s/2uZa835SGF", ("edh.land", "2uZa835SGF")),
        ("edh.land/s/2uZa835SGF", ("edh.land", "2uZa835SGF")),
        ("https://edh.land/#d=N4IgbiBcCMA0IDso", None),
        ("http://localhost:5173/s/2uZa835SGF", None),
    ],
)
def test_match_edhland_link(ref, expected):
    got = match_source(ref)
    assert (got and (got[0].name, got[1])) == expected


def test_edhland_link_reads_the_shared_deck(monkeypatch):
    asked = []
    monkeypatch.setattr(decks, "fetch_json", lambda url, timeout=30: asked.append(url) or SHARE)
    d = fetch_deck("https://edh.land/s/2uZa835SGF")
    assert asked == ["https://edh.land/api/shares/2uZa835SGF"]
    assert (d.source, d.name, d.boards) == ("edh.land", "Lim-Dûl 🧟 test", ["main"])
    # The commander and partner, the cards by front-face name, basics counted, one at 0 left out.
    assert d.lines == [
        "1 Krenko, Mob Boss",
        "1 Sol Ring",
        "1 Tymna the Weaver",
        "1 Valakut Awakening",
        "1 Æther Vial",
        "3 Mountain",
    ]


def test_edhland_bare_id_with_source(monkeypatch):
    monkeypatch.setattr(decks, "fetch_json", lambda url, timeout=30: SHARE)
    assert fetch_deck("2uZa835SGF", source_name="edh.land").source == "edh.land"


def test_edhland_errors(monkeypatch):
    monkeypatch.setattr(decks, "fetch_json", lambda url, timeout=30: SHARE)
    with pytest.raises(
        DeckError,
        match=r"an edh\.land deck has only a main deck, no sideboard: only Moxfield and Archidekt decks have boards",
    ):
        fetch_deck("https://edh.land/s/2uZa835SGF", "side")

    def gone(url, timeout=30):
        raise urllib.error.HTTPError(url, 404, "nf", {}, None)

    monkeypatch.setattr(decks, "fetch_json", gone)
    with pytest.raises(DeckError, match=r"no deck is shared at edh\.land/s/2uZa835SGF"):
        fetch_deck("https://edh.land/s/2uZa835SGF")
