from __future__ import annotations

import json
from pathlib import Path

import pytest

from mtgproxy.paths import SCM

FIXTURES = Path(__file__).parent / "fixtures"

needs_engine = pytest.mark.skipif(not (SCM / "create_pdf.py").is_file(), reason="vendored engine not cloned")


@pytest.fixture(autouse=True)
def no_github(monkeypatch) -> None:
    """Builds and cuts compare the checkouts with GitHub first (freshness.py); tests never do."""
    monkeypatch.setenv("MTG_PROXY_NO_FRESHNESS", "1")


@pytest.fixture(autouse=True)
def proxies_root(tmp_path_factory, monkeypatch) -> Path:
    """Builds without -o go to $MTG_PROXY_OUT: point it at a fresh, not yet created folder, never ~/Desktop."""
    root = tmp_path_factory.mktemp("home") / "proxies"
    monkeypatch.setenv("MTG_PROXY_OUT", str(root))
    return root


@pytest.fixture(autouse=True)
def deck_boxes(tmp_path_factory, monkeypatch) -> Path:
    """Deck box sheets handed over go to $MTG_PROXY_DECK_BOXES: a fresh folder, never output/deck-boxes."""
    root = tmp_path_factory.mktemp("deck-boxes")
    monkeypatch.setenv("MTG_PROXY_DECK_BOXES", str(root))
    return root


@pytest.fixture(autouse=True)
def blade_file(tmp_path_factory, monkeypatch) -> Path:
    """Cuts take the built-in presets: the operator's saved blade settings (data/blade.json) stay out
    of tests, which save their own to a fresh file."""
    from mtgproxy import cutting

    path = tmp_path_factory.mktemp("blade") / "blade.json"
    monkeypatch.setattr(cutting, "BLADE_FILE", path)
    return path


@pytest.fixture
def archidekt_json() -> dict:
    return json.loads((FIXTURES / "archidekt_deck.json").read_text())


@pytest.fixture
def moxfield_json() -> dict:
    return json.loads((FIXTURES / "moxfield_deck.json").read_text())


@pytest.fixture
def decklist(tmp_path: Path) -> Path:
    p = tmp_path / "mydeck.txt"
    p.write_text("1 Sol Ring (CMM) 464\n1 Lightning Bolt\n")
    return p


@pytest.fixture
def game(tmp_path, monkeypatch):
    """The engine's game/ dirs in tmp_path, its PDF step a stand-in that records its arguments."""
    from mtgproxy import build, engine, manifest, trim

    game = tmp_path / "game"
    for name in ("FRONT", "BACK", "DOUBLE_SIDED", "OUTPUT"):
        (game / name.lower()).mkdir(parents=True)
        monkeypatch.setattr(engine, name, game / name.lower())
    monkeypatch.setattr(manifest, "STATE_FILE", game / ".manifest.json")
    monkeypatch.setattr(trim, "STATE_FILE", game / ".trimmed.json")
    monkeypatch.setattr(engine, "clean_images", lambda: [f.unlink() for f in (game / "front").iterdir()])
    monkeypatch.setattr(build, "duplex_offset_args", lambda: [])
    calls: list[list[str]] = []

    def create_pdf(args):
        calls.append(args)
        out = (
            args[args.index("--output_path") + 1] if "--output_path" in args else game / "output" / "game.pdf"
        )
        Path(out).write_bytes(b"%PDF-1.4\n")

    monkeypatch.setattr(engine, "create_pdf", create_pdf)
    return calls
