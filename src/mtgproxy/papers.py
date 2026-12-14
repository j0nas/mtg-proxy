"""The papers sheets are printed on, in one table that printing, the 3x3 cut and the deck box read.

Each paper has the name ``print --paper``, run.json's ``paper`` and ``deckbox add --paper`` give
it, what the operator calls it, its weight, the PC's print queue for it (each queue carries the
paper's preset as its defaults, docs/printer-presets/), and the preset a 3x3 printed on it cuts
with when nothing says otherwise (cutting.preset_for).
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Paper:
    name: str
    words: str  # what the operator calls it
    gsm: int | None  # g/m²; None: not known
    queue: str
    # A 3x3 on it cuts with this preset: glossy sheets and the plain test sheet are both laminated.
    preset: str = "laminate"


PAPERS = {
    p.name: p
    for p in (
        Paper("plain", "plain paper", 80, "ET-8550 Series(Network)"),
        Paper("glossy", "glossy photo paper", 135, "Glossy photo paper proxies"),
        # Epson Premium Glossy, the deck box's own.
        Paper("premium", "Premium Glossy", 220, "Premium glossy paper"),
        # Holographic sticker paper (make --foil), kiss-cut so each card peels off.
        Paper("holo", "foil", None, "Holographic sticker proxies", preset="foil"),
    )
}


def say(names=None) -> str:
    """'plain (plain paper, 80 gsm) | glossy (…)': the papers by name, for a --paper option's help."""
    return " | ".join(
        f"{p.name} ({p.words}{f', {p.gsm} gsm' if p.gsm else ''})"
        for p in PAPERS.values()
        if names is None or p.name in names
    )
