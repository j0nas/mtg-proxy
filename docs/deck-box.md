# The paper deck box

The deck box workbench (formeriet, `apps/paper-deck-box`) designs a laminated tuck box for a
sleeved 100-card deck, prints its A4 landscape sheet through the PC on Epson Premium Glossy
(220 gsm), and hands the printed sheet to mtg-proxy. From there the sheet is cut here: its window
from the bare print when the front has one, then laminating, then the box, with a proof cut when
asked and one more pass when it holds on. The code is `src/mtgproxy/deckbox.py`. This page is the
runbook, with the measurements behind each setting and their dates; `docs/lessons.md` has the
encounters that produced them.

## Handing a sheet over

After a print the workbench runs (through `mtg-proxy.sh`, from any folder):

```
mtg-proxy deckbox add --name <deck id> --title "<title>" --box <box.svg> [--window <window.svg>] \
    --inset <mm> [--target X,Y]... --target-size <mm> --paper <plain|glossy|premium> [--printed <ISO date-time>]
```

| Option | What it is |
|---|---|
| `--name` | the deck's id: lowercase letters, digits and dashes |
| `--title` | the box's title, as the lists show it |
| `--box` | the box's cut file: an SVG with its page size in mm. Paths stroked `#00ff00` are the fold dashes, scored in a light pass first; every other path is cut through |
| `--window` | the window's cut file, on the same page, for a box whose front has a window |
| `--inset` | the marks' corners' distance from the paper's edges, mm (5 on the art sheet). The marks are the 3-mark pattern with 9.4 mm legs |
| `--target X,Y` | a proof target's centre, page mm from the top-left corner; one per target, in the order proof cuts take them |
| `--target-size` | the proof targets' side, mm (3 when left out) |
| `--paper` | what it printed on: `premium` (Premium Glossy 220 gsm, the box's own), `glossy` (the proxies' 135 gsm photo paper), `plain`. The papers, their weights and print queues are one table, `src/mtgproxy/papers.py`, that printing and the proxy sheets' cut read too |
| `--printed` | when it printed (default: now) |

It checks what it is given: each SVG reads, has something to cut and keeps it on the page, the
window's page is the box's, and every target lies inside the mark frame. Anything wrong is one line
on stderr and exit 1, and nothing is kept. Otherwise it copies the SVGs into
`output/deck-boxes/<name>.<date>-<time>/` (`$MTG_PROXY_DECK_BOXES` moves the folder), writes a
`sheet.json` beside them and prints one line saying how to cut it. The copies are the sheet's own:
a later change in the workbench can't change how a printed sheet cuts. Each `add` is one printed
sheet, its proof targets all uncut, so a reprint is another `add`.

`mtg-proxy deckbox` (or `deckbox list`) lists the sheets: those with work left first, newest
printed first, each with what's next.

### sheet.json

A plain JSON object, readable and writable by hand (a sheet laminated before it was handed over,
say). The cuts keep it up to date.

| Field | Meaning |
|---|---|
| `name`, `title`, `printed`, `paper`, `inset`, `targets`, `target_size` | what `add` was given (`targets` as `[[x, y], …]`) |
| `window` | whether the folder has `window.svg` (informational: the file decides) |
| `handed_over` | when `add` ran |
| `laminated` | when it was found laminated: the box was on the mat, or the operator said so. `null` until then |
| `window_cut` | when the window cut went through. `null` until then |
| `window_open` | the window was cut through the laminate with the box |
| `box_cut` | when the box cut went through. `null` until then |
| `proof_targets_used` | how many of `targets` proof cuts have traced; the next proof cut takes the one after |
| `paper_gsm`, `laminate_um` | the box's stock as last cut, the default for the next cut on this sheet |

A stage counts as done when its field holds a date-time or `true`; `null`, `false` or a missing
field is not yet. Fields this version doesn't know are kept as they are.

## Cutting it

From the `mtg-proxy` menu, "Cut a deck box" lists the sheets as `deckbox list` does. Pick one and
it asks only what the sheet needs next:

1. A window not cut, on a sheet not laminated: cut it now from the bare print, a dry run, a probe
   or a diagnose of it, or "laminated already: cut the window open with the box". Then the stock it
   printed on, the print paper's first, each with its blade.
2. The box: what it is laminated in (Enter: an 80 µm pouch and the print paper's weight, or the
   stock it was last cut on; "another" asks both numbers), with the blade and score blade that
   stock gets. Then what to do: cut the box (one more pass on this sheet first, once the box is
   cut), a proof cut on the next target first, a dry run, a probe, or a diagnose.

What to do is the proxy sheets' list from the cut menu's Options, word for word
(`cutmenu.mode_choices`): the window leaves out the proof cut, since the sheet's targets are for
the box, and only a 3x3 cuts some slots.

Each cut is the same cut loop proxy sheets go through, for this one sheet: the sensor check, the
proof prompt, a stop that waits for the sheet to be reloaded. After the cut the menu comes at once
(one more pass, the blade settings, done), and the mat isn't watched for a next sheet, which would
cut this box onto it. A stop before anything was cut watches the mat for the sheet to come back,
as for proxy sheets; Enter brings up its menu: try again now, registering with the Cameo's own scan
instead, a diagnose (with what to try for a sheet that won't register), or done. After a diagnose it
watches the mat again, and the same menu comes back. Where the Cameo's fast sensor reading isn't
there at all, the menu comes at once, the scan first: a reload would stop the same way.

From a script, `mtg-proxy deckbox cut NAME` does the same. NAME is the deck's id (its newest sheet)
or a sheet's folder name from the list.

```sh
mtg-proxy deckbox cut tatyova --window              # the window, from the bare print
mtg-proxy deckbox cut tatyova --window --stock paper  # on another stock: 220 | cardstock | paper
mtg-proxy deckbox cut tatyova                       # the box, laminated (220 gsm in 80 µm)
mtg-proxy deckbox cut gisa --open-window            # laminated before its window was cut
mtg-proxy deckbox cut tatyova --proof               # a proof cut on the next target first
mtg-proxy deckbox cut tatyova --passes 1            # one more pass, the folds left alone
mtg-proxy deckbox cut tatyova --laminate 100 --paper-gsm 220   # another stock: the blade is worked out
mtg-proxy deckbox cut tatyova --margin 2.5          # a pouch reaching 2.5 mm past the paper
mtg-proxy deckbox cut tatyova --dry-run             # no machine: the whole job against a stand-in
mtg-proxy deckbox cut tatyova --diagnose            # a sheet that won't register (about a minute)
```

It refuses what doesn't fit the sheet before anything moves: the box of a sheet whose window isn't
cut (cut the window, or `--open-window`), the window of a sheet already laminated, a proof cut with
every target used. `--probe`, `--usb` and `--verbose` work as with `mtg-proxy cut`.

## 1. The window, on the bare print

Cut the window before laminating: the two films then seal to each other across the hole. Cut
through the laminate with the box, the window comes out open, with no film across it (Gisa's,
2026-11-01).

Load the bare print on the mat print up, landscape with the square top-left: it comes out of the
printer portrait with the square top-right, so turn it a quarter anticlockwise (loaded as it came
out, the run stops before the scan and says so). The paper's own top-left corner goes on the grid's
top-left corner. Lid closed. There is no proof cut: the sheet's targets are for the box, after
laminating.

| Stock | Blade | Known |
|---|---|---|
| 220 gsm Premium Glossy (`--paper premium`) | `window` preset: force 33, speed 4, depth 3, 2 passes | cut Tatyova's window clean in one go (2026-11-11) |
| cardstock or glossy photo paper (`--paper glossy`) | `window-cardstock` preset: force 20, speed 5, depth 3, 2 passes | a guess that hasn't cut a window |
| plain paper (`--paper plain`) | `paper` preset: force 10, speed 5, depth 1, 1 pass | made for 80 gsm copier paper; it probably won't cut 220 gsm through |

Force 33 looked like more than paper with no film needs, but 33 is what cut Tatyova's window (the
workbench meant to send 20 and sent 33 from code it had loaded earlier), so it stays until a lighter
one is tried.

Lift a corner of the window piece before you unload: it should come away cleanly. If it holds on,
one more pass. Then peel the mat away from the sheet (bend the mat, not the paper) and leave the
window piece behind.

## 2. Laminating

Let the ink dry first. Orah's dark sheet, laminated straight off the printer, clouded under the film
and delaminated (2026-10-26). Put the paper centred in the pouch, an even film border all round, and
let it cool flat under a stack of books: a curled sheet lifts off the mat. Optionally measure the
sandwich with calipers.

Use 80 µm pouches. 220 gsm in 125 µm films is past what the AutoBlade cuts through (below); 100 µm
is untried.

## 3. The box

### Loading

Print up, landscape with the square top-left, the whole pouch on the tacky area with
the pouch's top-left corner (text upright) on the grid's top-left corner. With the paper's corner
there instead, the pouch's margin lies on the mat's untacky border and lifts, and a lifted corner
misreads its mark. Press it down with the mat on a table or another hard, flat surface: on a soft
one (a chair cushion did it) the mat bends under your hand and the sheet bonds in waves too slight
to see, which the sensor reads as ink. Use a mat with good tack. Lid closed.

### Where the cut expects the paper

The pouch reaches about 3 mm past the paper, so the paper's
corner lies about 3 mm right of and below the grid's, and the cut logs of 2026-10-26 to 28 found
boxes laid that way 4.5-6.7 mm right and 1.2-3.5 mm down. The cut expects the paper 5.5 mm right
and 2.75 mm down (the margin plus 2.5 right and 0.25 up), within 1.6 mm of every one of them, and
the sensor finds the square within a few millimetres either way and follows it without a word. On
2026-10-28, with 3 mm expected, three boxes 1.5-2.3 mm right had every scan start on the pouch's
band past the paper's edge and miss. For a pouch with a wider or narrower border, `--margin`. These
numbers are in `src/mtgproxy/cutting.py` (`PAPER_AT`, `POUCH_MARGIN`, `LAID_SHIFT`), beside where a
laminated or foil 3x3 lies.

### The sensor check

It runs on every cut, about 45 s on the Cameo's fast sensor reading (firmware V1.04): it finds the
square, measures every mark where it lies against the ink and the paper it reads right beside it,
fits the page to them, measures every mark again at two more places along it where the fit puts it,
and cuts through the middle of each mark's three measures. A fit that isn't square, whose marks aren't
as far apart as printed, or whose marks measure somewhere else the second time, stops the run with
nothing cut, naming the mark. Without the fast reading (another firmware, or the reading not
answering) the run stops before the sheet is read, and its menu offers the Cameo's own scan instead.
Registered that way, the marks are checked on the slow reading, and a corner that lifts stops the run,
naming the corner. The scan once miscut a sheet whose marks then read right (2026-11-11), so it is the
operator's choice from the menu, never something the cut falls back on by itself. The README's
Cutting section has the details.

### The folds

They are 3.5 mm dashes (134 of them at 100 cards), scored first in one pass at force 15,
depth 3, speed 10: on Orah's and Rocco's 220 gsm boxes (2026-10-26) that cut the dashes through the
top film and left the sheet whole. Speed 10 since Rocco's: the dashes cut as cleanly as at speed 4,
and the pass took 43 s against 48. The depth caps how far the blade reaches. This is the `box`
preset's score blade: Blade settings shows and changes it with the rest of the preset
(`mtg-proxy blade box --score-depth -1`), and a worked-out blade for another stock keeps it.

### The blade

The box cuts with the `box` preset: force 33, speed 4, depth 6, 4 passes, for 220 gsm in an 80 µm
pouch (about 0.39 mm). On Aminatou's sheet (2026-10-26) force 20 at depths 7, 8 and 9 all stopped
equally short, and force 33, speed 4, depth 6 went through in 3 passes: the force limits it, not the
depth. Tatyova's box held on after those 3 passes and was torn out (2026-11-11), so it makes 4.

Another stock gets a blade worked out from the box preset. The sandwich is the paper at Epson's
0.27 mm per 255 g/m² plus both films. A thicker one keeps the force and speed, gets the passes the
preset's rate per pass needs, and a depth step for each 0.1 mm more; a thinner one keeps 4 passes at
a shallower depth. Only 220 gsm in 80 µm has been cut, so the wizard and `deckbox cut` say when a
blade is worked out: lift a corner before you unload.

| Stock | Sandwich | Blade | Known |
|---|---|---|---|
| 220 gsm, 80 µm | 0.39 mm | force 33, speed 4, depth 6, 4 passes | cut through (3 passes, 2026-10-26; 4 since 2026-11-11) |
| 135 gsm, 80 µm | 0.30 mm | force 33, speed 4, depth 5, 4 passes | worked out, never cut |
| 220 gsm, 125 µm | 0.48 mm | force 33, speed 4, depth 7, 5 passes | past what the AutoBlade cuts |

Gisa's 220 gsm in a 125 µm pouch (2026-11-01): force 33, depth 7, 4 passes cut the paper and the top
film and left the bottom film whole; it looked cut through until it was lifted. Force 38 then made
the carriage sound like it skipped. Force 33, depth 9, 2 passes still left the bottom film, and the
box came out with a knife. The AutoBlade reaches 0.1 mm a depth step (0.1-1.0 mm), so depth 7
already reached past 0.48 mm: the force is what's short. Tool holder 1, where the AutoBlade sits, is
rated at 300 gf (the Cameo 5's specs as retailers list them). The Kraft blade in tool holder 2 (5 kgf) would cut it, and
mtg-proxy doesn't drive it. So boxes stay in 80 µm pouches, and a sandwich of 0.47 mm or more gets a
warning before the cut.

A cut that stops short gets more depth first, then passes, and force only after those: a skipped
stepper loses its place on this open-loop machine.

### A proof cut

It is off by default: the sensor check reads every mark, and on 2026-10-26 four proof
cuts in a row agreed with it. What only a cut shows is the blade's offset from the sensor, which
moves when the blade or its holder is reseated, so ask for one on the first sheet after that. It
traces the edge of the next proof target (a 3 mm black square printed with the marks) and crosses
it with an X, in one pass at force 10, speed 5, depth 2, then sets the box's blade again and waits.
Lift the lid and look: on its edge all round, `y` cuts the box; white between the black and the cut
on one side is the registration error, and `r` scans again and traces the next target; `q` stops
with nothing more cut. The sheet keeps count in `proof_targets_used`, so the next proof on it goes on
a fresh target. Until 2026-10-26 proof cuts went on the marks themselves, and three rounds on
Aminatou's sheet grooved the square until the scan no longer found it.

### After the cut

Lift a corner before you unload. If it holds on, one more pass: it scans the marks
again and cuts the outline and slits once more, the scored folds left as they are (scored again
they would cut through). A recut of a box whose window was cut open with it goes round the window
too.

## Blade settings

The `box`, `window` and `window-cardstock` presets are in the Blade settings menu (in the
`mtg-proxy` menu, the cut menu and after each cut) and `mtg-proxy blade box --force +1`, like the
proxy sheets' presets. The box's score blade for the folds is there too, as score force, speed and
depth (`mtg-proxy blade box --score-force +1`). A change is saved in `data/blade.json` and every
cut after takes it. The blade for another stock is worked out from the box preset as saved at each
run, so more force or depth saved after a cut reaches one more pass on that same sheet. Back to the
built-in settings for a new blade.

## Troubleshooting

| Symptom | What to do |
|---|---|
| "The sheet lies portrait, as it comes out of the printer" | Turn it a quarter anticlockwise so the square is top-left, reload |
| "This Cameo's fast sensor reading isn't available" | Switch the Cameo off and on and try again; still not, choose "register with the Cameo's own scan instead" from the stop's menu, and cut a proof first: a scan once miscut a sheet |
| "the sheet lifts off the mat at its …" | Only on the Cameo's own scan (chosen from the stop's menu, or `--register scan`): press that corner down, the mat on a table; retack the mat or use its other side if it won't stay |
| "The Cameo's sensor gave no reading by the …" | The link to the Cameo, not the sheet: switch the Cameo off and on, reload the mat, try again |
| "Couldn't find the top-left square" or "… mark" | Check that mark printed whole and the sheet lies straight on the mat, reload and try again; then diagnose |
| "a second look didn't find … where the first put it" | The sensor measured that mark somewhere else along it than the first time: nothing was cut; look for a speck or smudge beside the mark, reload and try again, then diagnose if it repeats |
| "couldn't measure … cleanly: glare or a streak lies along it" | Reload, which moves the glare; if it repeats at that mark, look for a streak in its print |
| "a line runs on past the end of …" | The paper's edge or the pouch's border was taken for a leg: lay the sheet straight, the marks clear of the pouch's edge, and reload |
| "The marks the sensor found lie further apart or closer than printed" | Check the sheet printed at 100 % (actual size); if it did, reload and try again |
| Stopped after the scans, nothing cut | No scan agreed with the marks: unload, press it flat, try again; then diagnose (in the stop's menu, or `--diagnose`), which reads across every mark without a scan (about a minute on the fast reading, 4 on the slow one) and says where each sits and how it reads |
| Cuts off the print at one corner | Ink near that corner's mark read as part of it: the sheet needs 4 mm of blank paper round each mark; reprint from a current workbench |
| Cuts skewed more and more along the job | The sheet crept on the mat: a stickier mat, or tape the edges |
| Corners still attached | One more pass; then a depth step (`mtg-proxy blade box --depth +1`); force last |
| Laminate lifts or wrinkles while cutting | Flatten the sheet, a stickier mat; then lower speed, then lower force |
| A fold dash cut through | The score's depth a step lower (`mtg-proxy blade box --score-depth -1`) |
| A fold dash barely marked | The score's force a step higher (`mtg-proxy blade box --score-force +1`), then its depth |
| The window piece holds on | One more pass on the window (`deckbox cut NAME --window --passes 1`) |

## What hasn't been on the machine

The cardstock window blade (`window-cardstock`) and the glossy print's default to it; the box's
fourth pass, added after Tatyova's box held on; every worked-out blade for a stock other than 220 gsm
in 80 µm; the fold dashes through a film thicker than 80 µm; and the hand-over and wizard flow here,
the diagnose from a stop's menu among it, which have run in tests and dry runs only.
