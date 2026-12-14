"""Where things live. The repo root is derived from this file, never from cwd."""

from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCM = ROOT / "silhouette-card-maker"  # vendored PDF engine (fork j0nas/silhouette-card-maker, local-patches)
DATA = ROOT / "data"
DECKS = ROOT / "decks"
CUT_OFFSET_FILE = DATA / "cut_offset.json"
BLADE_FILE = DATA / "blade.json"  # the operator's saved changes to the cut presets (gitignored)
DUPLEX_OFFSET_FILE = DATA / "offset_data.json"
GAME = SCM / "game"
SIDECAR_NAME = "run.json"
NOTES_NAME = "CUT-NOTES.md"


def out_root() -> Path:
    """Where builds land, one folder per deck: $MTG_PROXY_OUT, else ~/Desktop/proxies."""
    env = os.environ.get("MTG_PROXY_OUT")
    return Path(env).expanduser() if env else Path.home() / "Desktop" / "proxies"


def cache_dir() -> Path:
    """Persistent Scryfall image cache: $MTG_PROXY_CACHE, else ~/.cache/mtg-proxy."""
    env = os.environ.get("MTG_PROXY_CACHE")
    if env:
        return Path(env).expanduser()
    xdg = os.environ.get("XDG_CACHE_HOME")
    base = Path(xdg).expanduser() if xdg else Path.home() / ".cache"
    return base / "mtg-proxy"


def deck_boxes() -> Path:
    """Where the deck box sheets handed over live, one folder each (deckbox.py): $MTG_PROXY_DECK_BOXES,
    else output/deck-boxes in this checkout, beside the cut logs."""
    env = os.environ.get("MTG_PROXY_DECK_BOXES")
    return Path(env).expanduser() if env else ROOT / "output" / "deck-boxes"
