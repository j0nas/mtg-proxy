import io
import json
import random
import urllib.error
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image, ImageDraw

from conftest import needs_engine
from mtgproxy import build, engine, manifest, scans, trim
from mtgproxy.build import BuildOptions
from mtgproxy.sidecar import RunInfo

TUNDRA = scans.Blurry(
    "Tundra",
    4.4,
    "30a",
    "280",
    face="back",
    sheet=manifest.DUPLEX,
    status="lowres",
    sharp=("SUM 289", "3ED 289"),
)
TYPE_ROWS = [70, *range(620, 920, 26)]  # the name line, then rules text


def card(path: Path, scale: float = 1.0, comic: bool = False, rows=TYPE_ROWS, size=(745, 1040)) -> Path:
    """A card-like image: a frame, an art box and lines of small dark strokes for type. ``scale`` < 1
    draws it that much smaller and enlarges it to ``size``, as Scryfall does with a small image;
    ``comic`` paints the art flat with thick outlines instead of in many small strokes."""
    w, h = round(size[0] * scale), round(size[1] * scale)
    k = w / 745
    im = Image.new("RGB", (w, h), (20, 20, 20))
    d = ImageDraw.Draw(im)
    d.rectangle([30 * k, 30 * k, w - 30 * k, h - 30 * k], fill=(225, 215, 190))
    rnd = random.Random(1)
    if comic:
        line = round(6 * k)
        d.rectangle(
            [60 * k, 110 * k, w - 60 * k, 560 * k], fill=(90, 160, 220), outline=(0, 0, 0), width=line
        )
        d.ellipse([200 * k, 200 * k, 500 * k, 480 * k], fill=(240, 200, 60), outline=(0, 0, 0), width=line)
    else:
        for _ in range(4000):
            x, y, r = rnd.uniform(60, 685) * k, rnd.uniform(110, 560) * k, rnd.uniform(4, 30) * k
            d.ellipse([x - r, y - r, x + r, y + r], fill=tuple(rnd.randrange(256) for _ in range(3)))
    for y in rows:
        x = 70.0
        while x < 650:
            if rnd.random() < 0.15:
                x += 9
                continue
            sw, sh = rnd.choice([(2, 14), (3, 14), (8, 2), (2, 9)])
            d.rectangle([x * k, y * k, (x + sw) * k, (y + sh) * k], fill=(15, 15, 15))
            x += sw + rnd.uniform(2, 5)
    if (w, h) != size:
        im = im.resize(size, Image.Resampling.LANCZOS)
    im.save(path)
    return path


def test_sharpness_tells_an_enlarged_image_from_a_scan_whatever_the_art(tmp_path):
    def score(name, **kw):
        return scans.sharpness(card(tmp_path / f"{name}.png", **kw))

    assert score("scan") > 20
    assert score("from-a-quarter", scale=0.25) < 4  # the 30A duals measured 2.9-4.7
    assert score("from-a-third", scale=0.34) < scans.BLURRY_BELOW
    # Flat comic-style art with only a name and two lines of type: the type is what measures.
    assert score("comic", comic=True, rows=[70, 620, 646]) > 20
    assert score("comic-enlarged", comic=True, rows=[70, 620, 646], scale=0.25) < 4
    # Your own image at another size is measured at Scryfall's 745 x 1040 (300 dpi on the card).
    assert score("big-scan", size=(1490, 2080)) > 20
    assert score("small-image", size=(248, 347)) < scans.BLURRY_BELOW  # a third of 300 dpi
    assert scans.BLURRY_BELOW < score("half-size-image", size=(372, 520)) < 14  # 150 dpi: soft, passes


def test_scryfalls_transparent_corners_dont_count_as_detail(tmp_path):
    p = card(tmp_path / "c.png", scale=0.25)
    with Image.open(p) as im:
        rgba = im.convert("RGBA")
    mask = Image.new("L", rgba.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, rgba.width - 1, rgba.height - 1], radius=35, fill=255)
    rgba.putalpha(mask)
    rgba.save(p)
    assert scans.sharpness(p) < 4


def test_the_warning_names_each_card_and_what_to_use_instead():
    own = scans.Blurry("Athreos", 2.0, image="/cards/athreos.jpg", sheet=manifest.MAIN)
    nothing = scans.Blurry("Some Card", 5.0, "abc", "1", sheet=manifest.MAIN)
    lines = scans.warning([TUNDRA, own, nothing])
    assert lines[0].startswith("WARNING: 3 cards will print BLURRY")
    assert lines[2].split() == [
        "Tundra", "(30A)", "280,", "back", "4.4", "Scryfall:", "lowres", "sharp", "printings:", "SUM", "289,", "3ED", "289",
    ]  # fmt: skip
    assert lines[3].split() == ["Athreos", "(your", "image", "athreos.jpg)", "2.0"]
    assert lines[4].endswith("no high-res paper printing on Scryfall")
    assert lines[-1] == scans.FIX
    out = io.StringIO()  # not a terminal: no colour codes
    scans.shout(lines, out)
    framed = out.getvalue().splitlines()
    assert framed[1] == framed[-2] == "!" * (max(map(len, lines)) + 6)
    assert framed[2] == "!!  " + lines[0] and "\033" not in out.getvalue()


def test_the_recorder_keeps_scryfalls_image_status_for_the_note():
    seen = []

    def fetch_card_art(
        index, quantity, clean_card_name, card_set, card_collector_number, layout,
        all_parts=None, card_name=None, prefer_langs=None, front_img_dir=None, double_sided_dir=None,
        card_json=None,
    ):  # fmt: skip
        seen.append(clean_card_name)

    scry = SimpleNamespace(fetch_card_art=fetch_card_art)
    rec = manifest.Recorder()
    rec.install(scry)
    scry.fetch_card_art(
        4, 1, "Tundra", "30a", "280", "normal", card_name="Tundra", card_json={"image_status": "lowres"}
    )
    scry.fetch_card_art(5, 1, "SolRing", "cmm", "464", "normal", card_name="Sol Ring")  # no JSON: no status
    assert seen and rec.seen["4:Tundra"].scan == "lowres" and rec.seen["5:SolRing"].scan == ""
    assert rec.scan_of("30a", "280") == "lowres" and rec.scan_of("cmm", "464") == ""


def test_sharp_printings_asks_for_high_res_paper_printings(monkeypatch):
    urls = []

    def fetch_json(url, timeout=30, body=None):
        urls.append(url)
        sets = [("sum", "289"), ("3ed", "289"), ("2ed", "285"), ("leb", "285")]
        return {"data": [{"set": s, "collector_number": cn} for s, cn in sets]}

    monkeypatch.setattr(scans, "fetch_json", fetch_json)
    assert scans.sharp_printings("Tundra") == ("SUM 289", "3ED 289", "2ED 285")
    assert "is%3Ahires" in urls[0] and "game%3Apaper" in urls[0] and "%21%22Tundra%22" in urls[0]
    monkeypatch.setattr(scans, "time", SimpleNamespace(sleep=lambda s: None))
    own = scans.Blurry("Athreos", 2.0, image="/cards/athreos.jpg")
    assert scans.with_sharp([own, TUNDRA]) == [own, replace(TUNDRA, sharp=("SUM 289", "3ED 289", "2ED 285"))]
    assert len(urls) == 2  # your own image gets no search

    def no_match(*a, **kw):
        raise urllib.error.HTTPError(urls[0], 404, "not found", None, None)

    monkeypatch.setattr(scans, "fetch_json", no_match)
    assert scans.sharp_printings("Tundra") == ()


def test_print_warns_for_the_cards_on_the_pdf_it_sends(tmp_path):
    other = scans.Blurry("Some Card", 5.0, "abc", "1", sheet=manifest.MAIN)
    RunInfo(
        name="d", cards=2, generated="2026-12-01", pdf="d.pdf", duplex_pdf="d-duplex.pdf",
        blurry=[TUNDRA.as_dict(), other.as_dict()],
    ).write(tmp_path)  # fmt: skip
    assert scans.for_pdf(tmp_path / "d-duplex.pdf") == [TUNDRA]
    assert scans.for_pdf(tmp_path / "d.pdf") == [other]
    assert scans.for_pdf(tmp_path / "elsewhere" / "d.pdf") == []  # no run.json beside it
    raw = json.loads((tmp_path / "run.json").read_text())
    del raw["blurry"]
    (tmp_path / "run.json").write_text(json.dumps(raw))
    assert scans.for_pdf(tmp_path / "d.pdf") == []  # a run.json from before 2026-12-01


def test_the_print_command_warns_before_it_sends_the_sheet(tmp_path, monkeypatch):
    from typer.testing import CliRunner

    from mtgproxy import cli, printing

    RunInfo(
        name="d", cards=1, generated="2026-12-01", duplex_pdf="d-duplex.pdf", blurry=[TUNDRA.as_dict()]
    ).write(tmp_path)  # fmt: skip
    pdf = tmp_path / "d-duplex.pdf"
    pdf.write_bytes(b"%PDF-1.4\n")
    sent = []
    monkeypatch.setattr(printing, "print_pdf", lambda pdf, paper, dry_run=False, say=print: sent.append(pdf))
    r = CliRunner().invoke(cli.app, ["print", str(pdf)])
    assert r.exit_code == 0 and sent == [pdf]
    assert "WARNING: 1 card will print BLURRY" in r.stderr and "Tundra (30A) 280, back" in r.stderr


@pytest.fixture
def game(tmp_path, monkeypatch):
    game = tmp_path / "game"
    for name in ("FRONT", "BACK", "DOUBLE_SIDED", "OUTPUT"):
        (game / name.lower()).mkdir(parents=True)
        monkeypatch.setattr(engine, name, game / name.lower())
    monkeypatch.setattr(manifest, "STATE_FILE", game / ".manifest.json")
    monkeypatch.setattr(trim, "STATE_FILE", game / ".trimmed.json")
    monkeypatch.setattr(build, "duplex_offset_args", lambda: [])

    def create_pdf(args):
        out = (
            args[args.index("--output_path") + 1] if "--output_path" in args else game / "output" / "game.pdf"
        )
        Path(out).write_bytes(b"%PDF-1.4\n")

    monkeypatch.setattr(engine, "create_pdf", create_pdf)
    monkeypatch.setattr(
        scans, "sharp_printings", lambda name, limit=3: ("SUM 289",) if name == "Tundra" else ()
    )
    monkeypatch.setattr(scans, "time", SimpleNamespace(sleep=lambda s: None))
    return game


@needs_engine
def test_a_build_measures_every_face_and_ends_with_the_warning(tmp_path, game, capsys):
    front, ds = engine.FRONT, engine.DOUBLE_SIDED
    card(front / "1SolRing1.png")  # Scryfall calls it lowres, and it is sharp: no warning
    card(front / "2Tundra1.png", scale=0.25)
    card(front / "2Tundra2.png", scale=0.25)  # a second copy: one line
    card(front / "3Delver1.png")
    card(ds / "3Delver1.png", scale=0.3)  # a sharp front with a blurry back
    card(front / "4Athreos1.png", scale=0.3)  # your own image, blurry, with the real card behind
    card(ds / "4Athreos1.png")
    rec = manifest.Recorder()
    rec.record(1, "SolRing", "Sol Ring", "cmm", "464", scan="lowres")
    rec.record(2, "Tundra", "Tundra", "30a", "280", scan="lowres")
    rec.record(3, "Delver", "Delver of Secrets", "sld", "1", scan="highres_scan")
    rec.record(4, "Athreos", "Athreos", "jou", "146", image="/cards/athreos.jpg", scan="highres_scan")
    rec.save()
    deck = tmp_path / "deck.txt"
    deck.write_text("1 Sol Ring\n")
    opts = BuildOptions(deck=str(deck), skip_fetch=True, out_parent=tmp_path)
    result = build.run_build(opts)
    got = [(b.line, b.face, b.sheet, b.status, b.sharp, b.score < 6) for b in result.blurry]
    assert got == [
        ("Tundra (30A) 280", "front", manifest.MAIN, "lowres", ("SUM 289",), True),
        ("Delver of Secrets (SLD) 1, back", "back", manifest.DUPLEX, "highres_scan", (), True),
        ("Athreos (your image athreos.jpg)", "front", manifest.DUPLEX, "", (), True),
    ]
    info = RunInfo.read(result.out / "run.json")
    assert [b.line for b in scans.from_run(info.blurry)] == [b.line for b in result.blurry]
    capsys.readouterr()
    build.print_summary(result, opts)
    err = capsys.readouterr().err.rstrip().splitlines()
    assert "WARNING: 3 cards will print BLURRY" in err[-7] and err[-1].startswith("!!!")
