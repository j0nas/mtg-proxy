# mtg-proxy

Decklist in, print-ready PDF out, cut on the Cameo by our own driver. A small Python CLI (`mtg-proxy`,
managed with `uv`) that drives [silhouette-card-maker](https://github.com/Alan-Cha/silhouette-card-maker)
in-process, from my fork `j0nas/silhouette-card-maker` (branch `local-patches`: batched and
parallel Scryfall fetching, `--token_copies`, MTGA parser fixes).

Built for one setup: Epson ET-8550, 135 gsm glossy photo paper, 80 µm laminate, Silhouette
Cameo 5 Alpha with the AutoBlade. Finished card is ~0.32 mm; a real one is 0.305 mm. What the
cards cost and why the stack looks like this is written up at
[jona.no/docs/mtg-proxying](https://jona.no/docs/mtg-proxying).

Run `mtg-proxy` bare at a terminal and it walks through the whole flow: make sheets from a deck URL
or decklist, print them on the PC, cut them on the Cameo. Each step hands the run to the next (after
a build it asks about printing, after a print about cutting), and the menu also cuts the paper deck
boxes the deck box workbench handed over, requeues miscuts, builds the backlog sheet, puts several
runs' double-faced cards on one duplex sheet and shows cut notes. Ctrl-C leaves. The subcommands below do the same
jobs one at a time, for scripts and power use; piped, a bare `mtg-proxy` prints the help.

```
mtg-proxy make      decklist -> ~/Desktop/proxies/<deck>/{<deck>.pdf, <deck>-duplex.pdf?, CUT-NOTES.md, run.json}
mtg-proxy cut       cut a printed sheet on the Cameo; asks the paper (scripts: run.json or flags)
mtg-proxy deckbox   the paper deck box: take a printed sheet over (add), cut it (cut), list them
mtg-proxy redo      queue miscuts / a skipped page of a run for reprinting (BACKLOG.txt)
mtg-proxy backlog   show the queue, `backlog build` prints it as one sheet, `backlog drop` edits it
mtg-proxy duplex    the double-faced cards of several runs as one run with one duplex sheet
mtg-proxy offset    store the printer's duplex offset once
mtg-proxy notes     show the newest CUT-NOTES.md in ~/Desktop/proxies
mtg-proxy cache     Scryfall image cache stats / --clear (~/.cache/mtg-proxy)
mtg-proxy print     print a PDF on the PC's Epson queues (--paper plain|glossy|premium|holo, --dry-run)
mtg-proxy doctor    check engine and data files
```

`make-proxies.sh`, `cut-proxies.sh`, `print-sheet.sh` and `save-offset.sh` are shims onto those commands, and
`mtg-proxy.sh` onto the whole CLI. Output lands in `~/Desktop/proxies`, one folder per deck, wherever the command
runs from; `-o` or `MTG_PROXY_OUT` puts it elsewhere. `mtg-proxy cut`, `redo`, `backlog`, `notes` and `simulate` look there
too, unless you are standing in an older output folder (a deck folder, or the folder above one), which
they use instead. `--run` takes a run's folder name: `mtg-proxy cut --run mydeck`.

```
src/mtgproxy/          engine.py (in-process engine), build.py (pipeline), decks.py (Moxfield/Archidekt/edh.land),
                       local.py (--images), fill.py (--fill),
                       layout.py (the sheet layout, cut SVG), cutting.py (mtg-proxy cut), cameo/ (the Cameo driver),
                       deckbox.py (the paper deck box's sheets and cuts, docs/deck-box.md),
                       papers.py (the print papers: words, weight, print queue)
data/cut_offset.json   the machine's cut offset in mm, applied to every cut
data/blade.json        the presets' blade settings as saved (mtg-proxy blade), gitignored
data/offset_data.json  printer duplex offset, applied to the duplex PDF
silhouette-card-maker/ the vendored engine clone, gitignored, made by setup.sh
```

## Setup

```sh
./setup.sh              # clones the engine fork, builds the venv, installs git hooks
mtg-proxy doctor        # what's missing and how to fix it
```

Needs `uv` and `git`. USB cutting on a Mac also needs `libusb` from Homebrew. Rerun `setup.sh`
after pulling; it's idempotent.

Every `mtg-proxy make` and `mtg-proxy cut` first compares this checkout with GitHub's `main`, and the
engine clone with its `local-patches` (`freshness.py`, about a second): behind either, it stops and
prints the `git pull` to run; offline, it says it couldn't check and carries on. `--allow-stale`
runs a stale checkout anyway. A sheet's `run.json` records both versions and the marks it printed,
and `mtg-proxy cut` refuses a sheet whose marks differ from its own layout's. On 2026-11-01 the PC
printed eight sheets from a checkout weeks behind, with marks where the Mac's layout didn't expect
them (docs/lessons.md).

## Test sheet first

```sh
mtg-proxy make --test                # ./test-sheet/test-sheet.pdf
mtg-proxy make --test --print        # and print it on the PC's plain-paper queue
```

One portrait A4 of nine gauge cards: exact 63x88 mm geometry, hairline art, almost no ink. The
frame sits 1.0 mm inside the cut line, so after cutting the white margin must be 1.0 mm on all four
sides.
Gray ticks at 0.5 and 1.5 mm read any offset. A crosshair on front and back checks duplex
alignment against a light. A TOP marker catches flips.

Print at actual size, borderless off. Scaling moves the registration marks and the scan fails.
Duplex is manual, long-edge flip. If the gauges read clean, print real cards.

Nothing is printed from the Mac. `--print` (and `mtg-proxy print`) copies the PDF to the Windows PC
over SSH and prints it there with SumatraPDF at 100 %, through one of the PC's Epson queues: real
sheets go to `Glossy photo paper proxies`, `--test` sheets to `ET-8550 Series(Network)` (plain
paper). Landscape pages are turned upright first, because the driver ignores a landscape setting
and clips the page.

```sh
mtg-proxy print deck/deck.pdf                       # glossy queue
mtg-proxy print deck/deck.pdf --paper premium       # Premium glossy paper (220 gsm)
mtg-proxy print deck/deck.pdf --paper holo          # holographic sticker paper, for foils
mtg-proxy print deck/deck.pdf --paper plain --dry-run   # copy to the PC, show the command, stop
```

The queues carry the paper presets as their defaults; `docs/printer-presets/README.md` lists them.
The command needs the key `~/.ssh/pomelomadness_ed25519` and the PC on the same LAN. It sends the
job once and never retries, since a resend prints a second sheet.

## Real decks

```sh
mtg-proxy make decks/mydeck.txt                    # MTGA format, A4, nine to a sheet
mtg-proxy make decks/mydeck.txt -f moxfield        # also mtgo, archidekt, deckstats, simple
mtg-proxy make https://moxfield.com/decks/<id>     # straight from Moxfield
mtg-proxy make https://archidekt.com/decks/<id>    # or Archidekt
mtg-proxy make https://edh.land/s/<id>             # or an edh.land share link
mtg-proxy make <deck-url> --board considering      # main | side | considering
mtg-proxy make <deck-url> --board main,side        # the deck and its sideboard in one run
mtg-proxy make decks/mydeck.txt --basics           # include basic lands; skipped by default
mtg-proxy make decks/mydeck.txt --images cards/    # your own card images where you have them
mtg-proxy make decks/mydeck.txt -t 2               # 2 of each distinct token at the end
mtg-proxy make decks/mydeck.txt --skip-fetch       # reuse fetched images
mtg-proxy make decks/mydeck.txt --dry-run
mtg-proxy make decks/mydeck.txt -- --prefer_set sld   # extra fetch.py args after --
mtg-proxy make decks/mydeck.txt --fancy-art       # showcase/borderless art where the list names no printing
mtg-proxy make decks/mydeck.txt --alt-names        # also rank printings with another name on the card
mtg-proxy make decks/mydeck.txt --trim "Temple Garden" --trim "Battle Angels of Tyr:0.5"
mtg-proxy make <deck-url> --fill <deck-url or decklist>   # no empty slots on the last sheets
```

Moxfield and Archidekt URLs are read from the sites' JSON, saved as `<deck>/<deck>.txt`, and
the run continues from that file. Each line carries the printing chosen on the site, which the
fetch honors. `--board considering` exists because Moxfield can't export its Considering board.
Private decks are not reachable.

`--board` takes more than one board, repeated or as a list: `--board main,side,considering` prints
the deck, its sideboard and its considering cards in the same run. The wizard has a box for each
board, with "the main deck" ticked to start: untick it to print only the sideboard or the
considering cards (`--board side`, `--board side,considering`). The run is named after the
boards it prints: `<deck>-with-side`, `<deck>-with-side-and-considering`, and a board on its own is
`<deck>-side` or `<deck>-considering` as before. The saved decklist keeps each board under its MTGA
header (Deck, Sideboard, Maybeboard), which the engine skips, so a card on two boards prints once
for each, and `run.json` records the boards. A board that turns out empty gets a warning and the
others are built; when every board asked for is empty the build stops. An edh.land link has only
the main deck, and a decklist file prints every line in it, so asking either for another board
warns that only Moxfield and Archidekt deck URLs have boards (and stops when main isn't asked for).

An edh.land link (`edh.land/s/<id>`, from the deck panel's Share link) is read from edh.land's
API. Its lines carry names only, since edh.land has no printing picker, so each card gets the
art a list without printings gets: Scryfall's default printing, or fancy art with `--fancy-art` (below).

Double-faced cards go to a separate `<deck>-duplex.pdf` with their real backs. Print it with
manual duplex and cut it like any other sheet, or put several runs' double-faced cards on one
duplex sheet with `mtg-proxy duplex` (below).

`--fill` (the wizard's "fill the last page" box) puts cards of another deck on the empty slots of
each PDF's last page: its single-sided cards on the main PDF, its double-faced ones on the duplex
PDF. It goes down the filler deck in order (alphabetical from a URL), skips cards the deck already
prints, and basics unless `--basics`, and says how many slots stay empty when the filler runs out.
It adds no page, and the deck's own cards keep the slots they have without it, so a deck whose main
sheets are printed can be rebuilt with a filler of double-faced cards to fill only its duplex sheet.
A filler file is read in the run's `-f` format. With `--split-faces` or `--foil` a double-faced
card takes two slots of the main sheet. Not with `--test` or `--defer-partial`.

Images are cached in `~/.cache/mtg-proxy`, keyed by Scryfall image URL. A 100-card deck builds in
~15 s the first time and a couple of seconds after. Lookups always hit Scryfall, so a list without
printings resolves to current art. `MTG_FETCH_WORKERS=1` forces serial fetching if Scryfall
complains.

By default the build prints the deck as it is: a line with a set and collector number gets that
printing, and a line without one gets Scryfall's default printing. Moxfield and Archidekt imports
name a printing on every line, so `--fancy-art` changes nothing for them; it is for edh.land links
and hand-typed lists.

`--fancy-art` (the wizard's "fancy art" box) ranks a card's printings newest first and prefers
showcase, then borderless, extended or full art. Printings that show another name on the card stay out of that
ranking: Universes Beyond versions such as "Rathalos, King of the Skies" for Drakuseth, Maw of
Flames, and Japanese-only Mystical Archive cards. `--alt-names` lets them back in. A set and
collector number on the deck line always wins, so `1 Drakuseth, Maw of Flames (SLD) 2237` prints
the Rathalos art without the flag. Prize printings such as the Legacy Championship duals carry the
real name and stay in. With `--prefer_lang`, translated printings count as the card's own name.

Blurry images: a few Scryfall images are small pictures enlarged to the 745 × 1040 every PNG has,
and they print visibly blurry; on 2026-12-01 that was every 30th Anniversary Edition (30A) card.
Neither the file size nor Scryfall's own `image_status` tells them apart (it calls many sharp images
`lowres`), so the build measures each image on its sheets, fronts and backs, Scryfall's and your
own: how much detail the sharpest part of the card loses when halved and enlarged again. Printed
type is sharp in any real scan, whatever the art style, so a scan scores 10 or more and the 30A
cards 3 to 5 (`scans.py` has the measurements). Below 8, the build ends with a red warning box naming
the card, with up to three paper printings Scryfall has a high-res scan of to pin instead
(`1 Tundra (SUM) 289`). `run.json` keeps the list under `blurry`, and `mtg-proxy print` and the
wizard's print step show the box again for the sheet about to go in. A script that builds with
mtg-proxy's engine from images it got itself measures them with `scans.sharpness` and records them
the same way, as the Batman deck's `tools/make_duplex.py` does.

`--trim`: the engine builds the 1.25 mm bleed by smearing each image's outer pixel row outward.
On borderless printings that row is a dark rim, so the bleed shows as a band. `--trim "Card"`
replaces the outer 0.3 mm with the ring just inside first; `:0.5` sets the width, `all` does
every card.

Every output folder gets a `CUT-NOTES.md` for that run and a `run.json`, which records the paper and
the marks the sheet printed (a scripted `mtg-proxy cut --run` checks them) and the manifest: which
printing sits on which page and slot of each PDF, which is what `redo` uses.

### Your own card images

`--images DIR` prints your own card images in the same run as the fetched cards. Name each image
after the card's front face, lower case, with dashes for anything that isn't a letter or digit:
`fell-the-profane.jpg` for `Fell the Profane // Fell Mire`, `norn-s-annex.png` for `Norn's
Annex`. Case, punctuation and the line's set and number don't matter; .jpg and .png both work.

```sh
mtg-proxy make decks/aminatou.txt -f moxfield --basics --images cards/
mtg-proxy make decks/aminatou.txt -f moxfield --images cards/ --dry-run   # how many from cards/, how many fetched
mtg-proxy make <deck-url> --images alters/ --real-back "Athreos, God of Passage"   # the alter, real card behind
```

- Every deck line with an image prints from it, as many copies as the line asks for, and is never
  looked up. The rest is fetched as usual. The sheet keeps the decklist's order.
- An image is one face: a double-faced name prints as a single-sided card, never on the duplex
  sheet.
- `--real-back CARD` makes the image an alter: that card goes on the duplex sheet with the real
  card behind it, the printing the deck line names (or the engine's pick), so the card is known
  turned over. Repeat it for each alter; it takes single-faced cards only, since a double-faced one
  has a back of its own. The line is fetched for the back, so it needs a set and number in the
  moxfield and archidekt formats, and it brings its tokens with `-t`. Both faces are staged as PNG,
  because the engine pairs a front with its back by file name. `redo` and `backlog build` print an
  alter as one again.
- Basics follow `--basics` like fetched ones: skipped unless you ask for them.
- Images should be the whole card at 63 × 88 mm, full bleed, at any resolution. The engine scales
  them to the card and builds the bleed from their edge, as it does for scans. `--trim all` leaves
  them alone; naming one in `--trim` still trims it.
- An image that matches no deck line is ignored; `--dry-run` counts them.
- Line-by-line formats only (mtga, moxfield, archidekt, mtgo, deckstats, simple) and deck URLs.
  The moxfield and archidekt formats skip a line without `(SET) number` unless it has an image;
  `-f mtga` reads both kinds.
- A card from an image brings no tokens with `-t`, since it is never looked up (an alter does).

### Sheet layout

Every sheet is nine standard cards on portrait A4, the 3x3 layout. It is the card-maker's tighter
layout, with its marks set by the engine fork: 3.5 mm from the
paper's sides, 9 mm from the top and bottom (`inset_y`), legs 6 mm, and no page label. The
firmware reads each L half a leg in from its corner and starts the bottom-left search 10 mm above
it. With the card-maker's 3.5 mm all round and 10.5 mm legs, the bottom-left L read 1–2 mm left on
a laminated sheet, three scans out of three; at 7 mm its search began on the bottom-left card's
corner and once read that (2026-10-24). Now every pass stays 1.2–2.6 mm clear of the card print
(simulated on a real sheet), and four laminated sheets registered and cut in a row (2026-10-25).

The sheet also prints four proof targets, the 3 mm black squares `mtg-proxy cut --proof` traces
(see Cutting), in the strip between the top marks' row and the cards: 11.75 mm down at x 120, 142,
164 and 186 mm (layouts.json `proof_targets`, which the engine prints from and `mtg-proxy cut` cuts
from). That strip runs from the marks' line 9 mm down to the cards' print at 14.5 mm (the print
bleeds 0.7 mm past the cards' cut), and the bottom one, from 282.4 mm to 288, is the same height;
the side strips are 5 mm wide and the gaps between cards 1.3 mm, filled with the cards' bleed. The
top strip keeps the targets inside the mark frame and between the two marks the scan reads
first, where the registration is best. They leave 1.25 mm of paper above and below, keep 6 mm and
more from every mark, and stay out of the square's search area, the readings of the sensor check
and the place a third of the way along where the firmware reads its light for a retry.

Check a new mark layout offline before printing it. `mtg-proxy simulate sheet.pdf` (inside a run
folder, just `mtg-proxy simulate`) walks the scan's passes over the page's print: the area search,
the two passes that measure the square, and two across each L. It takes `--reg-inset`,
`--reg-length` and `--scan-start` like `mtg-proxy cut`, and `--page` for a later page. Each line gives
the dark runs the pass crosses and the nearest print that is not a mark. The firmware's detector is
relative, so a pass fails when its first dark run is not a mark or print comes within 1 mm of it,
the width of the sensor's spot; the command then exits 1. It needs no machine. Vector PDFs work as
well as the engine's raster ones. It does not model the firmware's retry after a failed search, nor
the paper's edge.

The marks have their outer edges 3.0 mm from the paper's sides, and the ET-8550 prints to 2.96 mm
from every edge, so the sheet must print at 100 %. The engine saves the PDF page landscape: print it
upright (rotated a quarter turn, then portrait at 100 %) and put it on the mat
portrait with the square at the top-left. The square sits 0.6 mm from the top-left card's print,
beside its corner.

Every sheet is fronts only. Double-faced cards go to `<deck>-duplex.pdf` (`--split-faces` puts both
faces on the main sheet instead), which prints manual duplex with a long-edge flip; the saved duplex
offset moves its back pages. There is no generic card back: a back behind every card printed twelve
sheets of nothing but backs on 2026-11-15 (`docs/lessons.md`). On the engine's output each back sits
behind its front, upright when the card is turned
over side to side (checked at 300 ppi, and by the tests at 50 ppi). The back pages carry no
registration marks (the engine fork's `--no_back_marks`): nothing scans them, and turned over the
long edge a back's square lands right behind the front's top-right L, where on double-sided glossy
it showed through enough to make every TB123 misread that L (2026-10-26). The first 3x3 sheet
printed double-sided (2026-10-26) had its backs slightly off with the offset measured on the
landscape calibration sheet; check against a light before laminating a batch, and remeasure the
offset if it is off.

### Foils

`mtg-proxy make <deck> --foil` (or the wizard's "foil" box) builds a sheet for holographic sticker
paper. Each card is printed on the holo film, kiss-cut, peeled off and stuck on a bulk common.
The run's `run.json` records `"paper": "holo"`, and the steps after the build follow it: printing
goes to the PC's `Holographic sticker proxies` queue (Epson Ultra Glossy, High;
`docs/printer-presets/`), and the cut menu puts "Cut a foil 3x3" first, with the `foil` preset. Set the printer's own Thick
Paper setting and its longer drying time on its panel before printing. A double-faced card's faces
print as two stickers, one for each side of the common. `--foil` refuses `--defer-partial` and
`redo` refuses a foil run, because the backlog prints on glossy: put foil reprints in a decklist of
their own.

The foil preset started from Silhouette Studio's "Sticker Paper, Holographic" for the Cameo 5 Alpha
with the AutoBlade, from the user materials Studio saved on the PC: force 14, speed 13, blade depth
0.2 mm (depth 2 here), one pass. The first foil sheet (2026-11-15) cut cleanly at that, but a little
ink flaked along the cards' edges. Proof squares on its margin still cut through the film at force
10 and 7, with the cleanest edge at 7, though that square needed a slight tug to come free, so 7 is
near the least that cuts: if a full sheet's cards don't release, give `--force 8`. Its proof cuts use the job's own blade, so on the first sheet
"proof cut first" tests it: the proof traces the target's edge without the X, so the square peels
off whole, and its edge and the backing under it show what the cards will get.
The debug sensor registers on the bare holo film as it does on laminate: on the first sheet every
load found all three marks in about 13 s and every check passed. It read the marks 203.1-203.5 mm
apart across against 203 printed, where the laminated test sheet reads 203.01-203.02; the cuts came
out right, and the cause isn't known.

Lay a foil sheet with its top edge on the grid's top line and its corner about 2.5 mm right of the
grid's corner, where the run expects it (`cutting.PAPER_AT`). On the corner itself the 3x3's left
marks put the blank paper read beside them at the edge of the sensor's reach, and depending on how
the mat goes in, the run stops before cutting ("The sheet lies too far left for the sensor to reach
its left marks"). The pouch keeps laminated sheets clear of this. A mat unloaded while a proof cut waits
(to peel the square) stops the run there: the sheet no longer lies where its marks were read, and a
rerun registers it again.

## Reprints and leftovers

A deck rarely ends clean: a miscut or two, a card that laminated badly, and a last page that
was only half full and not worth a sheet. All of that goes into one queue, `BACKLOG.txt`, in
the directory the deck folders live in (`~/Desktop/proxies`), and gets printed as one well-filled sheet later.

```sh
mtg-proxy make decks/mydeck.txt --defer-partial   # partial last page → BACKLOG.txt, not the PDF
mtg-proxy redo "Sol Ring" p3.5 last             # after cutting the newest run: by name, page.slot, or a whole page
mtg-proxy redo dlast --run mydeck               # d = the duplex PDF (d1, d1.2, dlast); --run names another run
mtg-proxy backlog                               # 11 fronts = 1 full sheet + 2 waiting, 2 duplex
mtg-proxy backlog build                         # backlog-<date>/ next to the decks, a run folder like any deck
mtg-proxy backlog build --full-only             # full sheets now, the rest stays queued
mtg-proxy backlog drop "Sol Ring"               # or by the number the listing shows
```

`redo` takes the exact printing, trim and front/duplex placement from the run's manifest, so
the reprint matches what you cut. Repeat a name for more copies; a name must match one card
(`temple` is fine, `l` is not). The backlog is MTGA lines with the source deck in a comment,
so it can be edited by hand. `backlog build` writes the built cards into the run folder's
decklist and removes them from the queue; a miscut from a backlog sheet goes back in with
`redo` like any other. Runs made before manifests existed are re-derived from their decklist
through the image cache on the first `redo`; pass the `-t N` / `--basics` they were built with.

A card printed from `--images` is queued with its image path (`image=…` in the comment), and
`backlog build` copies those images into the run folder's `images/` and prints them again. If an
image has moved since, the build stops and names it.

The dotfiles' `mtg-proxy` function finds the clone (`$MTG_PROXY_DIR`, then
`~/Desktop/projects/code/mtg-proxy`) and runs it from any shell.

### One duplex sheet from several runs

Every run with double-faced cards has its own `<deck>-duplex.pdf`, a manual-duplex job of its own,
and its last page often holds one or two cards. `mtg-proxy duplex` puts the double-faced cards of
several runs on one duplex sheet: a new run folder `duplex-<date>/` next to the decks, built the way
`backlog build` builds the queue, so `print`, `cut` and `redo` take it like any run. In the wizard
it is "Put several runs' double-faced cards on one duplex sheet": tick the runs (the 15 newest with
a duplex sheet, newest first) and it offers print and cut as after a build.

```sh
mtg-proxy duplex                          # the runs with a duplex sheet, newest first
mtg-proxy duplex --last 3                 # the three newest runs' double-faced cards on one sheet
mtg-proxy duplex thomil bun-ball          # or name the runs
mtg-proxy duplex --last 3 -n              # which cards would go on it
mtg-proxy duplex --last 3 --name dfcs -o elsewhere/   # the folder's name, and where it goes
```

Each card keeps what its run printed it with: the printing its manifest recorded, so a fancy-art or
alternate-name pick stays; its `--trim`; and for an alter (`--real-back`) its image, copied into
the new run's `images/`, with the real card behind it. Extra fetch arguments (`-- --prefer_lang
ja`) carry over when every run used the same ones. The cards go on the sheet run by run, oldest
first, so the runs' partial last pages fill each other's, and the image cache makes the refetch
quick. The test sheet, runs whose duplex PDF is gone and earlier combined runs are never offered,
and it takes two runs or more.

The command ends with the duplex PDFs the new run replaces: print it instead of them. Its `run.json`
names those runs (`drawn_from`) and its CUT-NOTES.md says the same. The listing marks a run whose
cards a combined run already holds ("already in duplex-2026-12-13"), and the wizard's print step
says so before it prints that run's duplex PDF. Runs don't record whether they were printed, so
choosing the runs still to print is up to you; `--last N` goes by build date.

## Cut offset

With `mtg-proxy cut`'s scan, the Cameo 5 Alpha cuts 0.5 mm high relative to the printed marks, and
true in x. `data/cut_offset.json` holds the correction (`y_mm: 0.5`; positive shifts cuts
right/down). It was measured with the deck-box project's calibration sheet (`pnpm calib` in
`~/Desktop/projects/silhouette/deckbox`): printed vernier scales at five stations, cut vernier
ticks scored against them. To re-measure, score one with the offset off (`--x-off 0 --y-off 0`)
and read where each cut tick 0 lands against its printed 0 line.

## Duplex offset

Once, for duplex sheets:

1. Print `silhouette-card-maker/calibration/a4-calibration.pdf` like a card sheet.
2. Against a light, find the front/back square pair that lines up and read its `(x, y)`.
   Units are 300 PPI pixels, ~0.085 mm.
3. `mtg-proxy offset -x <x> -y <y>` (`-a <deg>` for rotation).

Stored in `data/offset_data.json`, tracked, applied to the duplex PDF: the engine shifts
the back pages in the landscape page's own pixels.

## Cutting

`mtg-proxy cut` drives the Cameo over Bluetooth LE (`--usb` for the cable) with its own driver,
`src/mtgproxy/cameo/`, and reads the 3-mark registration every sheet is printed with (see
Registration). Every proxy sheet is the same 3x3 (see Sheet layout), so a cut depends on the paper
the sheet is printed on and on nothing about the deck.

Run bare at a terminal, `mtg-proxy cut` asks first, as "Cut a sheet" in the `mtg-proxy` menu does:

```
Cut:
❯ Cut a laminated 3x3 · Bluetooth
  Cut a foil 3x3 · Bluetooth
  Options: slots, proof, dry run…
  Blade settings: more force for a dull blade
  Quit
```

Enter cuts a laminated 3x3 with the `laminate` preset. When the newest run in `~/Desktop/proxies`
is a foil run, the foil line comes first and Enter cuts it with `foil`; the wizard's "Cut it now?"
after a print puts that run's paper first. "Options…" asks what to do (cut every card, only some
slots, a proof cut first, a dry run, a probe or a diagnose), then the paper: laminated, foil, or
plain paper for calibration sheets (`paper`). The deck box's menus offer the same list
(`cutmenu.mode_choices`), less the slots. The menu reads no `run.json`: the session log and the job's line are
named by the paper and the time (`output/cut/laminate-3x3.<date>-<time>.session.jsonl`, "Cutting a
laminated 3x3, sheet 2"). `--usb` and `--ble-name` keep the menu; any other flag, or a pipe, skips it
and cuts as told. Cut that way, `cut` reads a `run.json` when there is one (this folder's, or
`--run`'s): its paper picks the preset, and the marks it printed are compared with this checkout's
layout before anything moves.

```sh
mtg-proxy cut                # menu; Enter cuts a laminated 3x3 (a foil one after a foil run)
mtg-proxy cut --run mydeck   # a named run in ~/Desktop/proxies, no menu
mtg-proxy cut --preset paper # plain paper instead of laminate
mtg-proxy cut --passes 4     # also --force/--speed/--depth, --x-off/--y-off
mtg-proxy cut --pass-by-pass # every path once, then every path again, --passes times
mtg-proxy cut --slots 5-9    # only these cards of the 3x3 (1-3 the top row, left to right; see below)
mtg-proxy cut --score-force 12 --score-depth 2   # the blade for an SVG's scored lines (see below)
mtg-proxy cut --no-scores    # leaves an SVG's scored lines uncut: another pass on a scored sheet
mtg-proxy cut --usb          # over the cable instead of Bluetooth LE
mtg-proxy cut --scan         # list the Bluetooth devices in range
mtg-proxy cut --dry-run      # no machine: runs the whole job against a stand-in, checks the bounds
mtg-proxy cut --probe        # scans the marks, logs what the machine reports, cuts nothing
mtg-proxy cut --sense        # scans, then reads each mark back with the sensor (TB63), cuts nothing
mtg-proxy cut --no-check     # skips the sensor check of the marks before and after the scan
mtg-proxy cut --diagnose     # before any scan: where each mark sits and how it reads; cuts nothing
mtg-proxy cut --proof        # traces a printed proof target after the scan; y cuts, r rescans, q stops
mtg-proxy cut --paper-at 3   # expect the paper's corner 3 mm right of and below the grid's (see Placement)
mtg-proxy cut --svg job.svg --reg-inset 5   # any SVG with its page size in mm, its marks 5 mm in
mtg-proxy cut --verbose      # also the readings, positions and settings behind each line
```

The terminal shows a line naming the job (paper, sheet number, preset, passes), a line per step,
warnings marked `!`, and when a sheet stops, what happened, whether anything was cut, what to do,
and the session log's path. The numbers behind each line (mark positions, sensor levels, blade
settings, offsets) go to the session log with it; `--verbose` prints them too, dimmed under the
line they belong to. A stop's message is plain words; its readings are the `detail` beside it, in
the log's `error` event.

Settings, AutoBlade only (the Kraft blade can't turn the 3 mm corners):

| `--preset` | Force | Speed | Depth | Passes |
|---|---|---|---|---|
| `laminate` (default): 130–135 gsm glossy in 80 µm pouches | 20 | 25 | 5 | 3 |
| `paper`: plain copier paper, cut through | 10 | 5 | 1 | 1 |
| `foil`: holographic sticker paper, kiss-cut (see Foils) | 7 | 13 | 2 | 1 |
| `box`: the paper deck box, 220 gsm in an 80 µm pouch (docs/deck-box.md); its folds scored at force 15, speed 10, depth 3 | 33 | 4 | 6 | 4 |
| `window`: a deck box's window, on the bare 220 gsm print | 33 | 4 | 3 | 2 |
| `window-cardstock`: a deck box's window on bare cardstock or glossy photo paper, untested | 20 | 5 | 3 | 2 |

Cut from a script, a run's `run.json` picks the preset when `--preset` isn't given: `foil` for a
`--foil` run, `laminate` for everything else (`src/mtgproxy/papers.py` says which per paper). Explicit
flags override the preset. The deck box's presets cut no 3x3, so the cut menu's paper question
leaves them out: `mtg-proxy deckbox cut` and the wizard's "Cut a deck box" pick them, and work out
the box's blade for another paper or pouch from `box` as it cuts now, at each run.

A blade dulls, and a dull one wants more force. "Blade settings" in the `mtg-proxy` menu, also in
the cut menu and in the menu Enter brings up after each sheet, changes a preset's force, speed, depth or passes: type a number
or a change (`+1`, `-1`). From the shell, `mtg-proxy blade laminate --force +1` does the same, and a
bare `mtg-proxy blade` lists the presets as they cut now. The change is saved at once in
`data/blade.json` (this Mac's, gitignored) and every cut after takes it, the rest of the batch
included, until `mtg-proxy blade laminate --reset` or "back to the built-in" in the menu, for a new
blade. While one applies, the job line says `laminate blade as saved` with its numbers. A flag
given to `cut` still wins over it. The deck box's presets are in the same menu
(`mtg-proxy blade box --depth +1`), so a dull blade is handled the same way for both kinds of sheet.
A preset that scores folds (`box`) has a score blade too, shown and changed there the same way as
score force, speed and depth (`mtg-proxy blade box --score-depth -1`).

An `--svg` can mark lines to score: a path stroked `#00ff00` (its own stroke or its group's, in
any spelling of the colour, `#0f0` or `lime` too) is cut in one pass with a light blade, meant to
mark a laminated sheet's top film along a fold and leave the sheet whole. Every other stroke is cut
through. After the scan and any proof cuts, every scored line is cut once with the preset's score
blade, `box`'s force 15, speed 10, depth 3 (on Orah's and Rocco's 220 gsm boxes in 80 µm pouches,
2026-10-26, that cut the fold dashes through the top film and left the sheet whole); then the
blade is set back to the job's, in the same cutting area, and everything else is cut. A preset
without a score blade scores at the box's force 15 and depth 3, at the cut's speed.
`--score-force`, `--score-speed` and `--score-depth` override either. A score blade at least as heavy as the cut's in
both force and depth is refused, since its one pass would go as deep as a pass of the cut; with
`--preset paper` that means giving a lighter score. An SVG without scored lines cuts as it always
has, and so does every proxy sheet. `--no-scores` leaves the scored lines uncut, for another pass on
a sheet whose folds are scored already: the menu's "one more pass" does that by itself, and a
scored job's last line says so.

Each closed path is cut `--passes` times in a row by default, as continuous laps with no lift, so
the laps lie on top of each other. `--pass-by-pass` cuts every path once, then every path again,
`--passes` times over, with "Cutting, pass 2 of 3" as each whole pass starts. It is for re-cutting a
sheet that already has grooves, where one or two passes may be enough. The next pass starts as soon
as one ends, so press the Cameo's pause button at that line: it stops early in that pass, the
driver waits for as long as it stays paused, and pressing pause again carries on. Inside-first
order holds within each pass, so a part whose outline goes through in an early pass is loose for
the later passes of the slits and holes inside it.

After a cut at a terminal, mtg-proxy cut watches the mat. Unload it, load the next sheet, and five seconds after the mat
is back in, the same job starts on it, counting sheets as it goes. It only starts after it has
seen the mat leave, and Enter during the countdown holds it. A batch started with proof cuts has
them on its first sheet only.

Enter while it watches brings up the menu instead: "next sheet" cuts a sheet that's already
loaded, "next sheet, proof cuts first" asks for proof cuts again, "one more pass" rescans the
marks and cuts this sheet once more, "this sheet again, only some slots" asks which and cuts
those at full passes (see below), and "done" stops. Ctrl-C stops while it watches. From a script, a
stop exits, and `--passes 1` is the extra pass (`--passes 1 --no-scores` for a sheet with scored
folds).

A sheet that stops before anything was cut (marks not found or misread, a sheet lifting, the proof
stopped with `q`, no mat, the Cameo off or out of reach) says why and watches the mat again: put
the sheet right, unload and load it, and five seconds after the mat is back in the same job starts
again by itself, a proof on the next target. Enter or Ctrl-C brings up "try again now", "diagnose"
or "done" instead, with what to try for a sheet that won't register: diagnose reads across every
mark without a scan (about a minute on the fast reading, 4 on the slow one), says where each sits and
how it reads and cuts nothing, then the mat is watched for the sheet again. A Cameo that went off gets
no diagnose. After the sensor's own registration stopped (the default), the menu also offers
"register with the Cameo's own scan instead", which runs the same job with `--register scan`; where
the Cameo's fast sensor reading isn't there at all (another firmware, or the reading not answering),
the menu comes at once with the scan first, since a reload would stop the same way. The scan is only
ever chosen there: on 2026-11-11 a scan the firmware retried passed every check and miscut a sheet.
When the Cameo went off or out of range, the waiting line says what it waits for
("Waiting for the Cameo: switch it on…", then "Load the sheet…") and the cut finds the Cameo again
by itself. A Cameo switched off comes back with the mat out and its carriage rehomed, so the sheet is
always registered again; one that stayed on with the mat in is asked to be switched off and on.

A sheet that stops part way through the cut (the Cameo switched off or out of reach, the mat out)
says which cards are cut, "slots 1-3, 6 are cut, 4, 5, 7-9 aren't", and starts nothing by itself.
A card counts as cut only once the machine has been seen working on the last piece of it and has
stopped since; a piece still in the machine's buffer counts as not cut. Once the sheet is back in
(and the Cameo found again), a menu offers the cards not cut yet, this sheet from the start, only
some slots, or done; each finds the marks again. A job that can't be cut as given (an `--svg` that
isn't there, marks that differ from the layout's) stops at once.

`--slots` cuts only some of the 3x3's nine cards, for a sheet whose cut went wrong part way, such
as when the blade caught and the sheet moved. The slots are numbered row by row from the top-left,
the same numbers `redo`'s `p3.5` uses:

```
1 2 3
4 5 6
7 8 9
```

It takes single slots and ranges in any order (`5-9`, `1,4,7`, `2,5-6`). The marks are read as
usual, so the sheet can come off the mat, be straightened and go back on. The next sheet of the
batch cuts all nine again; "one more pass" keeps the same slots. An `--svg` sheet has no slots.
Rippled edges mean too much force or a dull blade. Max force or speed makes the machine skip; power-cycle to rehome.

The job follows Silhouette Studio's own conversation with this machine, recorded over Bluetooth
(`docs/studio-capture.md`). `mtgproxy.cameo`:

- `geometry`: the SVG → polylines in page mm, curves flattened to a 0.02 mm chord, each a cut or
  a score by its stroke. Everything inside an outline is cut before it, nearest start first.
  Closed loops are cut as continuous laps with a 0.5 mm overcut.
- `protocol`: the GP-GL strings, pinned by the tests to Studio's.
- `transport`: Bluetooth LE (bleak), USB (libusb1), or a recording stand-in for dry runs. Whatever
  bleak or libusb raise, a transport raises only `TransportError`: the Cameo switched off, out of
  range or unplugged.
- `session`: preflight (refuses without a loaded mat), mark description and scan, blade setup,
  the scores with their own blade, and the cut in ≤1 KB pieces with a status wait between them.
  The wait takes "ready" only once the machine has been seen moving on the piece (or after 1.5 s
  of "ready"), since the machine can answer "ready" for up to 0.7 s before it starts on a piece it
  holds. That also tells which cards the machine has finished when a cut stops part way. It always
  returns to the origin and never moves it.
- `proof`: the proof targets, the edge a proof cut traces, and whether one would touch the job.

Registration:

- Every sheet has 3-mark registration: a filled 5 mm square top-left and L marks top-right and
  bottom-left, scanned with `TB123`. `--reg-length` / `--reg-thickness` (mm, default
  6 × 1 on the 3x3, 9.4 × 1 on an `--svg` sheet) describe the L marks before the scan. Older sheets printed
  with 4-mark registration are refused (their `run.json` says so): rebuild and reprint them.
- `TB123` finds the square by an area search: rows 3 mm apart from the start to 30 mm below it,
  each sweeping 30 mm to its right, for a dark run 3.5–9 mm long. It then measures the square
  down and across and takes its centre less 2.5 mm as the corner, which lands on the L marks'
  centre lines. No bottom-right mark is read, so a stretched sheet's far corner goes unchecked.
- The square must print exactly 5 mm. The card-maker drew it with a 1 mm outline until the
  engine fork's cd4166a; at 6 mm the machine found it, its sideways pass ran past it and the scan
  failed (`-1`) from every start.
- The search starts 2 mm below the square's top edge and 6 mm left of it, or 1 mm from the paper's
  edge: (11, 1) mm on a 3x3 sheet (the square 3.5–8.5 mm across, 9–14 mm down). The first row runs through the square, and the sweep crosses its left
  edge from white paper. On laminated 3x3 sheets a start 2 mm above the square, near the paper's
  edge, took the firmware's retry and registered off the sheet, while 2 mm into it registered
  first time (2026-10-25). On plain A4, starts on or past the square never found it (`1`).
  `--scan-start TOP,LEFT` (repeatable) replaces the start with
  exactly those; `--paper-at` moves only the default start, and the check moves any start to where it
  finds the square (see Placement). Coordinates are from
  the job's own origin, which the job's first command (`TG1`) moves 16.5 mm in once per mat load:
  anything that measures positions on the machine must send it first.
- `--reg-inset MM` puts the expected marks MM from every paper edge instead of the 3x3's
  (3.5 mm from the sides and 9 mm from the top and bottom). An `--svg` sheet must give it, and
  takes its page from the SVG's own width and height; the deck box prints its marks 5 mm in. It
  must match the printed marks.
- Cuts may reach above or left of the top-left mark, as long as they stay on the paper: the
  cutting area then starts past them (`\\-y,-x`); every other job sends Studio's `\\0,0`.
  First used on the deck box's round 4 (2026-09-28). Keep 6 mm around every mark free of print
  (Graphtec's guidance): ink near a mark can be read as part of it.

The machine reports no mark positions (FQ5 reads -64 after every successful scan, straight or
tilted; its firmware keeps them to itself), so a misread can't be caught from the replies. Its
sensor can be read, though: TB63 reports how much light the spot under the head needs, 255 over
black ink and 151-242 over laminated paper. So every cut reads the marks itself (`cameo/sensing.py`):
before the scan, where the square lies, and after it 9 points through the frame the scan made: ink
in the middle of the square and on each L leg's centre line, paper just outside the square. A frame
off by about half a millimetre fails. A leg that never reads full ink still passes when it is a
narrow line darker than the paper on both sides by 40 (a double-sided sheet's leg peaked at 239
over paper at 91-132); the edge of a shadow is dark on one side only.

A sheet lies a few millimetres from where it was laid every time (laid against the mat's edge,
laminated, fed in), so before the scan the sensor finds the square and everything after follows
where it lies, without a word on the terminal: the session log has it ("square found … right and
… up of where it should be"). It reads the square's middle where the sheet is expected
(`--paper-at`, below) and blank paper 6 mm right of it. Ink there, and it halves its way to the
square's right edge (three readings) and bottom edge (four), which pins the square to 0.4 mm across
and 0.2 mm down, about 25 s on TB63 (a couple of seconds on a2, below).
The right and bottom edges because only blank paper lies past them on every sheet; past the top and
left lies the paper's edge, which a pouch reads as dark as ink. The scan then starts 3.5 mm into the
square wherever it is: the deck box's start has about a millimetre to spare. Until 2026-10-28 a
middle that read ink passed the sheet where it was expected, up to 2.5 mm off: two Betor runs
stopped "not flat" because the point inside the bottom-left L landed on the L's own leg, and three
deck boxes 1.5-2.3 mm right had every scan start off the paper and miss (43 s each).

When the square's middle reads no ink, the head hunts for it on a 3 mm grid out to 4.5 mm either
way, nearest first, and measures its top and left edges from the first reading that lands on it
(`driver.hunt`, then `measure`): a sheet 3 mm off is found in about a minute on TB63. One reading past the
right of each hit first skips ink that isn't the square (the pouch's band along the paper's top
edge, paper lifting off the mat) for one reading instead of the measure's eleven.

A landscape sheet (the deck box) comes out of the printer portrait with its square top-right,
and goes on the mat landscape with the square top-left. When the square is found nowhere on a
landscape sheet, the head reads once more where the square lies on a sheet loaded as printed, and
ink there stops the run with "The sheet lies portrait, as it comes out of the printer. Turn it a
quarter turn anticlockwise so the square is top-left, reload and try again."

Then it reads blank paper beside each mark, where the square says the sheet lies: 3 mm above the
square, inside each L's elbow 3 mm from its corner, and the middle of the top margin for comparison.
On glossy film the sensor reads the light the film mirrors back, so it sees the film's angle: where
the sheet lifts off the mat, blank paper reads 255 like black ink, the scan misreads or finds
nothing, and an ink reading there proves nothing. When paper beside a mark reads like ink, the run
stops before scanning and names the corner: "The sheet lifts off the mat at its top-right corner.
Nothing was cut. Press it down onto the mat, with the mat on a table; if it won't stay down, re-tack
the mat or use its other side", with the readings in the log ("blank paper inside the top-right L
reads 255, like ink; mid-top: 171"). One such sheet
had been stuck down on a mat lying on a chair cushion: the waves were too slight to see, and
re-laying it on a table fixed it. Paper above 220 there is only a warning ("The paper by the
top-right mark reads dark: the sheet may lift there, and the mark may misread"), and the check after
the scan catches a misread. Sheets that registered read 95-223 beside their marks. On the debug sensor
(a2, below) one reading beside a mark can't tell a corner lifting off the mat from a dim patch of film:
judged against the top margin's paper, it stopped fine laminated sheets that cut on a later load
(2026-12-13). There the readings are only logged. One that comes back as no number stops the run as
what it is, the link to the Cameo ("The Cameo's sensor gave no reading by the top-right corner. Switch
the Cameo off and on, reload the mat and try again"), not as a lifting sheet. On `--register scan` the
check after the scan reads TB63, on which those a2 readings say nothing, so an ink reading there counts
only where the mark's own paper points, read in the same check, read as paper on TB63.
Each reading stores a light level in the machine's slot 4, which the scan never uses (it checks
that first, and gives the scan its own light back afterwards: TB63 leaves the light where its ramp
stopped, and TB123 starts with the light as it finds it).

Those readings before the scan (the placement, its hunt, the flatness check) go through the
firmware's debug sensor read, not TB63 (`cameo/reading.py`). `FPGRFCC1` opens a hidden set of lowercase
commands until power-off (`protocol.UNLOCK`), of which the driver sends only `a0` (light on), `a1,120`
(its level), `a2` (one reading, 60 ms; 0.19 s with a move) and `a4` (off), plus `g9` to move the head
without the cutting area's clamp, which the square needs with the sensor 19.2 mm right of the blade.
`protocol.cmd` refuses any lowercase, `protocol.debug` accepts only those commands: two of the set
(`q`, `m`) never return. `a2` reads the other way round from TB63: paper 545-615, black ink 65-160
(the pouch's border 616, saturated) on the sheet it was measured on. On laminated sheets the film's
brightness moves by x0.4 to x1.5 from patch to patch, ink with it, and the patches move with every
reload, and glare adds light to ink and paper alike (Kelsien's square read 335 beside paper clipped at
616 on 2026-12-14), so blank paper on a dim patch reads as low as ink on a bright one, and ink can read
over half its paper. On a2 no reading is judged against a fixed level or as a share of paper: a reading
stands out when the paper read beside it on the same load reads 40 levels or more over it
(`sensing.A2_CONTRAST`; repeat readings of one point differ by 2-7 levels), and every edge lies halfway
between ink and paper read either side of it (`sensing.A2`). Before the survey, the square's middle is
ink when it stands out so from the paper 6 mm right of it; the hunt reads the paper past every reading it
takes, and the portrait check the paper beside the square where a portrait sheet has it. Placed right,
the placement and the flatness readings take 5.5 s (13 readings) against 41 s on TB63; a sheet 3 mm off
is hunted and found in about 8 s (up to 44 readings). The sensor's own registration skips the flatness
pass along the top (4 s): nothing after it reads those levels, and a reading with no number stops the
survey as it would stop there.
Everything after the scan is still TB63. Where `a2` can't be used (another firmware than V1.04, or no
number in answer), a cut registering with the sensor, the default, stops before reading the sheet,
says so, and offers the Cameo's own scan from the stop's menu; a cut with `--register scan` reads
everything before the scan on TB63, and the terminal says the mark checks take minutes longer.

After the scan every L leg also has blank paper read 2.5 mm either side of it (2.0 mm on the 3x3):
one ink reading on a leg proved nothing where the pouch's border and the mat read as dark as ink,
and on 2026-11-11 a scan that took the firmware's retry (24 s against 11-12 s) put the top-right L
too far out and a sheet miscut with every check green. A scan over 16 s is logged and warned about
(`slow_scan`); the leg check decides, there is no stop for the duration alone.

Every cut registers with the debug sensor (`--register sensor`, the default since 2026-11-11);
`--register scan` uses the Cameo's own scan instead, and so does `--no-check`; a stop's menu offers it
too. After the placement it finds every mark (`survey.py` in a2 mode, 60-100
readings), fits the page to them, refuses a fit that isn't square or whose marks are not as far apart
as printed, and measures every mark again at two more places along it, where the fit puts it there
(`driver.check_a2`, about 96 readings): the square across through rows 1.25 mm above and below its
middle and down through columns 1.25 mm either side of it, each leg across its centre line 1.75 mm from
its L's corner and 1.5 mm short of its free end, away from where the survey measured each, with the
survey's own method but starting from the fit. It knows where each edge should lie, so each place first
reads, in one sweep across the mark, the mark's ink and the paper either side and the places halving to
each edge reads when the fit is right, then measures from them, halving on only where an edge lies
elsewhere; the square's four ink corners are read once for the row and the column through them, the
second place past a leg's end is read only where the first shows a line, and the check starts at the
top-right L, where the survey ends. A place that measures more than 0.35 mm from the fit
refuses it, and so do two places along one mark more than 0.35 mm apart, an L whose legs measure unlike
each other in width (the narrower under 0.7 of the wider, where the logged loads came to 0.78 at the
least), and a line running on past a leg's free end at both 1.5 and 2.5 mm past it, standing out by
half the leg's depth and 40 levels (the paper's edge, the pouch's sealed border). A place where nothing
measures (glare rising across a leg by more than its depth) leaves that mark to the other place. The
cut then goes through the middle of each mark's three measures, the survey's and the check's two, so
one taken where glare or a streak sits on the mark moves it none. Three marks give the fit six numbers
and it has six, so it passes through whatever the survey measured: one mark misfound by a millimetre
shows in the fit only as 0.35-0.5 % of stretch or 0.2-0.29° of shear, which printers and pouches do
too, and a mark measured again only where the survey measured it measures the same: a speck of print
the survey took for a leg passed that way, the fit's corners 2.2 mm off (a review's simulator,
2026-12-14). Until 2026-12-14 this second look tested brightness at fixed points against the paper
round each mark, and passed a frame a millimetre off on a patchy sheet and any single mark misfound by
a millimetre (`docs/lessons.md`).

In the simulator (`tests/test_cameo_check_a2.py`), on both sheets and under every condition of
`tests/a2_sheet.py` (patches x0.4 to x1.5, slopes, glare, a bump or a step in brightness beside each
mark, the spot blurred by half again, noise, faint marks), it passes a right fit, and refuses every
whole frame shifted and every single mark misfound by 0.75-2 mm either way on either axis, naming that
mark, fits through a speck beside a leg, and fits on the pouch's band, the paper's edge, the sealed
border and a card's print. In an independent model of the sensor (`tools/sensor_sim`, written by a
reviewer from the logged profiles: glare of any shape, clipping, a spot with a halo, noise and jitter,
the machine's own shear), 600 random sheets within what must register fit and pass 570 times (490
before these checks), within 0.028 mm of the marks (median; 0.061 at the 90th percentile, 0.33 the
worst), and every single mark misfound and every frame shifted on 40 of them is refused. Where it is
off, it is glare with a sharp edge running along a faint leg, which leaves a sliver of the leg that
measures like one: such fits pass up to 0.40 mm off (0.54 before the width rule), and an unprinted
nozzle streak along a mark's whole edge moves it up to 0.29 mm. The 3x3's top-right L printed within a
millimetre of a sealed pouch's edge (the print 2.5 mm nearer that edge than the layout says) measures as one line with
the dark line at the paper's edge, and the fit comes out 0.3-0.4 mm wide and passes. No TB123 runs;
the cut goes through the fit in the mat's own frame, with the cut offset added. A sheet takes about
175-200 a2 readings, 37-42 s at 0.21 s a reading, from the placement to ready to cut in the simulators
(the survey and the check 171 on the replayed logs' loads, median), where halving to every edge in the
check took about 25 more, 5 s (130-190 readings and 25-35 s while the check measured each mark once). With nothing cut it stops where a mark can't be found or measured, and on firmware
other than V1.04, where the stop's menu offers the Cameo's own scan. The test sheet's gauges cut true
with it on 2026-11-11, with the sensor 19.2 mm right of the blade (`reading.SENSOR_RIGHT`) and the cut
offset measured against the scan; the bottom row came out a fraction of a millimetre low (the fit
reads the marks 279.46 mm apart, the print measures 279.13).

On the Cameo's own scan, a sheet lifting off the mat is named as soon as the readings show it, before
any rescan. Before the scan, read on TB63 (the fast reading isn't there), paper right of or below the
square that reads like its ink stops the run; on a2 one reading can't tell that from a dim patch, and
nothing read before the survey stops a run but a reading with no number. After the scan, when the
check fails and three or four of its paper readings beside the square read 70 or more above the
top margin's paper, the run stops with the same advice for the top-left corner. Meren's sheet
(2026-10-26) read 213-223 on all four sides against 110, and a Betor box on a worn mat (2026-10-28)
255, 185, 213 and 202 against 101; each rescanned three times, darker each time, until it was
pressed down. On every sheet that registered and cut, one side at most ever read 70 above, and a
misread frame can put at most two of the four points on the square's ink:
`tests/test_cameo_lifting.py` holds the rule against every check in the session logs.

The scan finds the square itself, then walks two fixed passes from it: down to the bottom-left L
and across to the top-right L, each starting 10 mm short of its L and crossing it half a leg from
the corner. On a 3x3 sheet both passes started beside a card's print, 2.0 and 2.6 mm off, and the
simulator, tilting the page, puts the bottom-left card's corner on the pass at 0.2-0.45° clockwise.
So the scan is told a frame 5.5 mm taller and 6.05 mm wider than printed
(`driver.run_ups`, worked out from the job's outlines): each pass starts past the print and walks
only blank paper to its leg, and every coordinate after the scan is stretched back by the same
ratio, since the scan scales the frame by measured over told size (TB55,1). The firmware checks the
frame's turn (within 5°), not its size. `mtg-proxy simulate` walks the passes the same way. First on
the machine on 2026-11-01: a deck box told a frame 7.5 mm larger both ways registered first time,
and every sensor check through the stretched frame agreed.

The 6 mm legs still limit the scan to a sheet turned about 0.4° either way, and a laminated sheet
lies as crooked as its paper sits in the pouch. A scan that finds nothing, or a frame the check
disagrees with, isn't tried again: the sensor finds the marks itself (`cameo/survey.py`). It finds
the square by its four edges and each L by both edges of both legs, halfway along each, looking
6 mm either side for the bottom-left L's upright leg (about 1.2° of turn) and placing the rest from
what that says. An edge is pinned by halving between ink and paper and interpolating between the
last two readings, and a line's centre is the middle of its two edges, so ink spread and the spot's
blur cancel. On the debug sensor every mark is measured against what it reads itself on the same load,
and nothing read before the survey (`survey.own_line`, `own_search`, `own_square`): each of a leg's
edges lies halfway between its own middle reading and the paper read 1.25 mm out on that side, and
each of the square's edges halfway between its ink 1.25 mm inside it and its paper 1.25 mm past it,
with paper's and ink's levels each running in a line across the square, so a sheet brighter on one
side of a mark, or glare over it, doesn't move it; where the square's ink steps from side to side (a
glare edge across it), each edge goes on its own side's ink and paper instead. A side whose paper
stands under half as far over its ink as the other side's is no edge (the pouch's band beside the
square, glare rising across a line by more than its depth), unless its paper reads at the ADC's top,
which means at least that deep. Each mark is measured again about the middle its last measure gave
until that settles, so where the first reading landed doesn't move it: a first look in the blur just
past the square's right edge put the square a millimetre off until 2026-12-14, its near edge taken
from its size. Glare over the square that ends short of the paper 6 mm on, which the first look is
judged against, has the paper just past the square's edge read instead, and the placement before the
survey does the same; a square that doesn't measure on its expected row is measured 1.25 mm above
and below it. A search takes a reading for a line where the paper near it on each side stands 40 levels
over it, and measures it from there. A place that gives no reading is unknown, never paper, and one
past the sensor's reach is skipped; a sheet laid so far left that the paper left of its square lies
past it stops before the survey, saying so. Each L is the first line of a leg's width, nearest where
it is expected, that has the L's other leg beside it, 2 mm either side of where the line puts it: the
paper's edge on a sealed pouch, about a millimetre wide and within the bottom-left upright's 6 mm search
on a sheet turned 0.4° or more anticlockwise, has none, and the next line is tried (until 2026-12-14
the first line ended the search, and such sheets stopped). A line that stands out under half as far as
its L's other leg, or measures under 0.7 of its width (a speck of print beside a leg, a sliver of a leg
under glare), is taken only when no other L is found. A mark the sensor reads 90-150 times without
finding stops the run, naming it, and so does one where a reading gave no number, as the link it is.
In the simulator (`tests/test_cameo_register_a2.py`) the cut lands within 0.1 mm of the marks under
every condition, and within 0.15 mm where glare puts the paper on one side of a mark past the ADC's top
(616) or rises across a mark within a millimetre or two (0.2 with a sharp glare edge across the
square's middle). Print that isn't a mark (a card, a pouch's band, glare) shows as the wrong width and
is passed over. The page is
fitted to the marks as the firmware fits its frame, and refused unless its edges come out square and
the marks as far apart as printed: on a2 within -0.1° to 0.5° off square and 0.5 %, from the logged
fits (every one of the 182 in output/cut came out 0.02-0.36° off square and within 0.29 %); on TB63
0.4° either way and 1.5 %. On TB63 about 30 readings, 100 s; the job is then cut through that fit, in
the same machine frame the readings were taken in.
In tests, sheets turned up to 1.1° cut within 0.15 mm of the line. A mark it can't find stops the
run with where it looked, nothing cut, and `mtg-proxy cut --diagnose` shows why: before any scan it
reads across the square and each leg in the loaded mat's frame, with the fast reading where the Cameo
has it (a minute or so; until 2026-12-14 always TB63, about 4 minutes, judged by TB63's levels while
every cut registered on a2) and with TB63 where it hasn't, and says which it read with, where the
sheet sits, how it is turned and stretched, on TB63 which marks never read as full ink or sit on
unusually bright paper, and what the blank paper beside each mark reads, in the words a cut would
stop or warn with (TB63's lifting stop is the Cameo's own scan's).

After the blade has cut, the marks' ink is read again where nothing more can be lost by it: the
legs of the nearest L after a proof cut (before anyone is asked) and after a job's scored lines
(before the outline), two readings, about 10 s. On 2026-10-26 a run at force 30, speed 10 and depth
8 cut its whole outline 2.5 mm left: the carriage slipped, and a slip moves the whole frame, which
one leg across each axis sees. Nothing is read once the job is cut: until 2026-10-28 five readings
there (27 s) never failed in 13 cuts, and another pass rescans the marks first.

What the checks cost, on the 220 gsm deck box of 2026-10-28 (betor-box.20261028-094916, 374 s):
before the scan about 45 s (it took 64 s there, the sheet 3.2 mm right of where it was expected and
hunted for; a sheet found at once took 17 s before 2026-10-28 and then scanned from where it was
expected), after the scan 35 s, after the scores about 10 s (28), after the cut nothing (27): about
90 s of checking where there were 154, the cut about 310 s.

A misread can also be caught by eye. With `--proof` the blade traces the edge of one proof target
and crosses it with an X corner to corner after the scan, in one light pass at force 10, speed 5, depth 2 (`--proof-blade FORCE,SPEED,DEPTH`
changes it), then sets the job's own blade again and waits. The targets are 3 mm filled black
squares printed with the marks, inside the mark frame and clear of the marks and the job: four on
every sheet the engine prints (see Sheet layout), or one `--proof-target X,Y` for each on a sheet
it didn't (their centres in page mm, `--proof-target-size` if they aren't 3 mm); `mtg-proxy deckbox
cut` passes a deck box sheet's from its sheet.json, and keeps count of those cut there. Lift the lid and look at the target. The groove along the edge is hard to see on its
own; the X's, across the black, shows as light lines. Registered right, the cut runs along the edge
of the black all round and the X's arms end in its corners. Registered off, white shows between the black and the cut on one side and the
cut runs inside the black on the other; the width of the white is the error, its side the
direction. `y` cuts the job, `r` goes home and scans again and the next round traces the next
target (up to three rounds), `q` stops with nothing more cut. A target whose outline would touch the
job is left out. Force 10 at depth 2 is a first guess, untried on the machine: meant to score the
laminate's film and stay far from cutting through, and the first proof on a laminated sheet shows
whether its groove is easy to see.

Each target is cut once, so the marks stay as printed and no round cuts on an earlier round's
groove. Until 2026-10-26 the proof cuts went on the marks themselves, at the job's own blade, and
after three rounds on one deck box sheet the grooves on and around the square kept the firmware's
area search from finding it. A retry after a stop goes on with the next target by
itself; a later run on the same sheet takes `--proof-from N`, N being the targets cut so far, which
a run that stopped after a proof cut prints. A sheet built before the targets existed is refused
with `--proof` when cut with its `run.json` (it says so): rebuild and reprint it, or cut it without.
Every run writes its own `output/cut/<name>.<date>-<time>.session.jsonl`, `<name>` the paper's
preset (`laminate-3x3`) or an `--svg`'s name: each byte sent and received, with timestamps, plus the
Bluetooth movement events.

Placement: sheet top-left on the mat grid, aligned to the paper edge, not the laminate edge.
Stick it down with the mat on a table or another hard, flat surface: on a soft one the mat bends
under your hand and the sheet bonds in waves the sensor reads as ink.
The cutter stands fully on its table or shelf, and the mat runs level in and out of it: a mat that
hangs off the front edge or droops tilts the sheet as it feeds. On 2026-10-26, with the cutter
pulled forward over a shelf's edge, scans missed the square and a re-tacked sheet registered 3 mm
off; with the cutter back on the shelf and its front propped level, it registered first time.
Standard 12x12" mat against the left notch, pinch rollers on the mat, lid closed, room neither
very bright nor very dark. A sheet that creeps on a worn mat skews long jobs: use a sticky mat
or tape the edges. If the scan fails nothing is cut. Glare from glossy laminate is a known cause
of failed scans; glossy sheets cut fine here, but matte is the safer choice if scans fail.

`--paper-at RIGHT,DOWN` says where the paper's top-left corner is expected, in mm right of and
below the grid's corner (negative: left or above; one number for both). Every reading before the
scan starts there, `--diagnose`'s included, and so does the default scan start; the check then finds
the sheet within a few millimetres of it and follows it. Without `--paper-at`, a laminated sheet is
expected where the cut logs found them: 5 mm right of and 1.75 mm above the grid's corner
(`cutting.PAPER_AT`, where each kind of sheet lies, the deck box's pouch beside the 3x3's). The six proxy sheets of 2026-10-28, the first printed through the PC, lay
4.2-6.1 mm right and 0.7-3.4 mm above it, and with the paper expected on the grid's corner each one
was hunted for (50-160 s). `--preset paper` expects plain paper on the grid's corner. After the scan
everything is measured from the top-left mark, so the cut itself is the same.

A laminated sheet can also lie with its whole pouch on the mat's tacky area, the pouch's corner on
the grid's: a pouch margin left on the untacky border lifts, and the scan misreads the marks beside
it. The deck box lays its sheets this way, and `mtg-proxy deckbox cut` (and `--preset box`) expects
the paper where the cut logs found such sheets, 5.5 mm right and 2.75 mm down (`cutting.pouch_at`,
docs/deck-box.md).

Finish: cut cards can delaminate at the edges. Run them through the laminator again. Cloudy
lamination is too cold (run 80 µm pouches on the 5 mil setting); wavy cards are too hot.

## Work that needs the Cameo

`docs/on-the-machine/` holds one Markdown file per task that can only be finished at the Cameo with
you there. The file's `# ` title is the task's name and its first paragraph says what it is. While a
file is there, the wizard shows a reminder above the main menu and before "Cut a sheet" and "Cut a deck
box", and the main menu has a `Start: <title>` entry. It opens Claude Code in the repo with a prompt to
work through the file with you (or prints the `claude` command if it isn't on PATH). Deleting the file
closes the task and removes both.

## Development

```sh
uv sync
uv run pytest           # ~220 tests, no network, no printer, no Cameo, ~4 s
uv run ruff check src tests && uv run ruff format src tests
```

The pre-commit hook runs both. Dependencies are pinned to the engine's `requirements.txt` in
`pyproject.toml`; bump both when the fork updates. The engine is imported in-process
(`engine.py` puts its root on `sys.path` and runs its click commands under `chdir`), so its
working dirs stay where it expects them.

## Sources

- [silhouette-card-maker docs](https://alan-cha.github.io/silhouette-card-maker/)
- [GitHub issue #162](https://github.com/Alan-Cha/silhouette-card-maker/issues/162), an Alpha user's 4-corner registration experience
- [Silhouette School: 3 vs 4 registration marks](https://www.silhouetteschoolblog.com/2026/01/silhouette-registration-mark-types.html)
- [Silhouette School: registration failures on glossy media](https://www.silhouetteschoolblog.com/2016/10/silhouette-print-and-cut-registration-failed.html)
