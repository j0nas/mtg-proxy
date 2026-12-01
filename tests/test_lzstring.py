"""The decoder against strings JavaScript's lz-string made (tests/fixtures/lzstring.json).

The inputs, as compressToEncodedURIComponent got them:
  plain  "hello hello hello, å 😀 world" (a repeat, a Latin-1 letter, an emoji's surrogate pair)
  small  an edh.land payload with accents, Æ and an emoji in the deck's name
  big    a 120-card payload, long enough for the code width to grow many times
  empty  ""
  v2     {"v":2,"c":["X","",""],"k":[]}, a payload from a share format this reader doesn't know
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from mtgproxy.lzstring import LZStringError
from mtgproxy.lzstring import decompress_from_encoded_uri_component as decode

LZ = json.loads((Path(__file__).parent / "fixtures" / "lzstring.json").read_text())


def test_plain_text_with_a_surrogate_pair():
    assert decode(LZ["plain"]) == LZ["plainText"] == "hello hello hello, å 😀 world"


def test_small_payload():
    assert json.loads(decode(LZ["small"])) == {
        "v": 1,
        "n": "Lim-Dûl 🧟 test",
        "c": ["Lim-Dûl the Necromancer", "id1", "lim-dul-the-necromancer"],
        "ci": ["B"],
        "k": [["Æther Vial", "id2", "aether-vial", -1], ["Delver of Secrets", "id3", "delver-of-secrets", 0]],
        "b": {"Swamp": 3, "Island": 0},
    }


def test_big_payload():
    names = [f"Card number {i} {'xyz' * (i % 7)}" for i in range(120)]
    assert json.loads(decode(LZ["big"])) == {
        "v": 1,
        "c": ["Krenko, Mob Boss", "k", "krenko-mob-boss"],
        "p": ["Tymna the Weaver", "t", "tymna-the-weaver"],
        "ci": ["R"],
        "k": [[n, f"id{i}", n.lower().replace(" ", "-"), -2] for i, n in enumerate(names)],
        "b": {"Mountain": 25},
    }


def test_empty_string_and_a_plus_turned_space():
    assert decode(LZ["empty"]) == ""
    with_plus = next(s for s in (LZ["small"], LZ["big"]) if "+" in s)
    assert decode(with_plus.replace("+", " ")) == decode(with_plus)


@pytest.mark.parametrize("bad", ["", "abc!", LZ["big"][:200]])
def test_not_lz_string(bad):
    with pytest.raises(LZStringError):
        decode(bad)
