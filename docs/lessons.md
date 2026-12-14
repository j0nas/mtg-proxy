# Lessons

Every encounter with the printer, the sheets, the Cameo or this code that cost time is logged here:
what we saw, what we first thought it was, what it turned out to be, the general lesson, and what
changed. Read this before working on building, registration or cutting. The firmware's side of
things is in cameo-re (`INVESTIGATION.md`, `NOTES.md`); the README keeps the dated measurements
behind each setting.

## General lessons

**Check the inputs before explaining the outputs.** When something that worked starts failing,
first establish what changed upstream: which code built the artifact (on every machine involved),
where it came from, and what it physically is. On 2026-10-31 a whole evening went to theories about
sheet tilt, lifting laminate and card print near the scan's passes, while the sheets had been printed
by a checkout weeks behind GitHub, with another layout. Two minutes of sensor readings across the
sheet's corner showed it; they should have come first.

**Fix the class of failure, not the instance.** The instance was "these eight sheets carry the
first 3x3 layout's marks". The class is "the machine that builds a sheet and the machine that cuts
it can run different code, and nothing notices". Code that handled the old layout's narrow margins
fixed the instance and was removed once the sheets were cut; the freshness check and the marks
recorded in run.json fix the class. Before writing a fix, name the class it belongs to and ask
whether the fix would still be needed if the class were fixed. A guard only protects the checkouts
that have it: on 2026-11-10 the class came back on a checkout older than the check, and what ended
it was running everything on one machine.

**A wrapper must not offer more than the commands it wraps, and every option it shows must do what
its label says.** The wizard's make and backlog menus carried a box worded as one thing (the backs
of double-faced cards, in a separate PDF, which happens anyway) that set another (a generic back
behind every card, interleaved into the main PDF). A label written apart from the code it drives
drifts from it; a test that ticks each box and checks the build it produces would have caught it.
And an irreversible step that spends material (a print) should say what it will produce, page
count included, before it asks. The other way round, a stop's advice must be something the operator
can do from where they are: "Rerun with --register scan" reached operators in the wizard and the deck
box's menus, which can't pass it, and the stop's menu then offered to press the sheet flat (2026-12-14).

**Make artifacts carry their contract, and check it where they meet.** A sheet's run.json now
records the code that built it and the marks it printed, and `cut-proxies` refuses a sheet whose
marks differ from its own layout's. A sheet cut without its run.json carries no such check, so the
freshness check before every build and cut is the first line. The contract says what the artifact
is, and the program that processes it decides how: a deck box sheet comes over with its cut files,
marks and proof targets, and nothing about its blade (2026-12-14).

**A source's label is a claim about the thing; check it against the thing before building on it.**
Scryfall labels each image's quality, and a check built on that label flagged 12 backs of a sheet
where 3 printed blurry (2026-12-01). Measuring the images themselves, and comparing with the printed
cards the operator had in hand, found a test that agreed with the paper. Ask the operator what they
see before a warning goes out on someone else's label.

**A reading has more than one cause: report what was seen, and rule out the boring cause first.**
"Blank paper above the square reads like ink" was reported as "the sheet lifts off the mat"; it was
the square sitting 5.5 mm higher than the layout said, so the reading landed on the pouch's edge. A
message that names one cause sends the operator to fix the wrong thing. The boring cause (the
sheet isn't what we think it is) is the one to rule out before the interesting one. The same goes
for a check: one that passes on any dark reading passes on the paper's edge, the pouch and a card's
print as well as on the mark (2026-11-11). A check needs a reading that would come out differently
if the failure it guards against had happened.

**Every search gets a budget and fails with a reason.** The sensor survey once spent 4.5 minutes
searching a corner where no reading came out as paper. A search now gives up after five readings
with no paper, and paper that no reading can tell from ink stops the run before the scan, naming
the corner. Failure should be cheap and say what to do.

**When measurements stop agreeing with each other, restore a known machine state before measuring
more.** After a run was interrupted mid-survey and Bluetooth writes started timing out, readings of
the same sheet contradicted each other by millimetres. A power-cycle and reload fixed both. The
steppers run open-loop: a carriage that slips stays off until power-off (cameo-re NOTES.md).

**Physical constraints the operator states are requirements.** The laminate has to be tacked down
along its whole edge; advice to line the paper's corner up with the grid's corner put the pouch's
top border over the mat's untacky margin, and that sheet caught and came off the mat.

**Verify a theory on the machine before building on it.** The run-ups past the print and the
sensor survey were built for a tilt that the logs never showed. They are sound in the simulator and
in the tests, and the survey may prove its worth, but they were not the answer to that evening's
problem. Measure first; then build for what was measured.

**Fix the fail-fast before rerunning a slow failure.** Editing the code while a run is in progress
is safe (the process has already loaded it), so the fix that makes the next failure cost seconds
goes in first, and a run that is going to fail is stopped and restarted on it.

**A boundary that says what it raises has to convert everything below it.** The transports
promised `TransportError` and every caller relied on it, while bleak and libusb raised their own
errors through them: a Cameo switched off mid-cut was a traceback (2026-12-13). Convert at the
boundary, make closing never raise, and test it with the library below standing in and failing.

**"Ready" is not "done".** A state polled right after sending work can describe the moment before
the work started. The Cameo answers "ready" for up to 0.7 s after a piece of a cut arrives, so a
wait that takes the first "ready" can send the next piece on top, or go home with the cut still in
the machine. Wait to see the work start, then stop.

**A message has two readers: the operator at the Cameo and whoever debugs the log.** The operator
needs what happened, whether anything was cut, and what to do with their hands, in the words on the
sheet ("the top-right mark"). The debugger needs millimetres, sensor levels and the code's own names
("upright leg", "TB63"). One string serving both served the operator badly. Put the plain sentence
on the terminal and the numbers in the session log beside it (`detail`), and keep both when writing
a new stop.

**A threshold measured on one sheet belongs to that sheet.** The debug sensor's ink and halfway
levels were measured on one laminated sheet (2026-11-11), and two later sheets whose marks printed
fainter failed ten times in a row although the sensor was over every mark (2026-12-13). Judge a
mark against what its own sheet reads beside it, and hold the check after a fit to the same standard
the search used to find the marks: a check stricter than the search refuses fits the search got
right. A fallback added to one sensor path belongs on the other too. A reading a few millimetres away
isn't the paper beside the mark either: on laminated film the paper 3 mm above the square read up to
1.8 times the paper 1.25 mm from it, and the square measured against the farther one came out 0.26-0.45
mm off (2026-12-14). And one reading can't tell apart two causes that dim the paper alike, a dim patch
and a corner lifting off the mat: a stop built on it stops good sheets, so leave the decision to the
readings that can tell, the marks against their own paper.

**Judge a reading by what glare can't change.** A sensor reading is clip(gain x reflectance + offset),
and on laminated film both gain and offset move from patch to patch. A share of paper (ink under half of
it) holds only while nothing is added to ink and paper alike; glare is, and put Kelsien's square at 335
beside paper clipped at 616 (2026-12-14). Positions where readings cross halfway between ink and paper
read beside them, and differences between them, hold whatever a patch does; a share of paper, the palest
or darkest of several readings, or a level measured on one sheet don't. A reading at the ADC's top means
at least that much, and one that gave no number means nothing, never paper or ink.

**A fit with no spare measurement can't check itself.** Three marks give six numbers and the fit has six
unknowns, so it passes through whatever was measured: one mark misfound by a millimetre bends it by a
fraction of a percent and passes any test of its shape. The check after it has to measure each input
again, by another path (from where the fit puts it, not where the survey started), and it has to be
tested on one input wrong at a time, not only on everything shifted together (2026-12-14). Another path
means another place too: measured again where the survey measured it, a speck of print the survey took
for a leg measures the same however often it is measured, and a fit through it cut 2.2 mm off. Measure
where the thing checked for would come out differently, and once there are spare measures, fit through
them, so that no single one decides.

**The first match is a candidate, not the answer.** A search that stops at the first thing of the right
width took the paper's edge for a leg, and a speck beside a leg for the leg: the first is whatever lies
nearest the guess. Judge each candidate against what else must hold if it is the thing (an L's other leg
beside it, as deep and as wide), and go on to the next when it doesn't hold (2026-12-14).

**A simulator built on the code's model can't find the model's mistakes.** The a2 simulator only ever
multiplied brightness, as the code assumed, and its spot was smoother than the logs' sharpest edges: the
code passed it, and passed fits a millimetre off. Give the simulator what the code leaves out (light
added, brightness that isn't a line, clipping, noise) and replay real readings, before trusting either.

## 2026-12-14: two more reviews found a speck cut through, sealed pouches refused, and a stop nobody could follow

Two more reviews of the a2 registration as the entry below left it (e54e8f0 to 02d8eb9), the same day and
still before any of it ran on the Cameo. One wrote its own model of the sensor from the logged profiles,
not from `tests/a2_sheet.py` (now `tools/sensor_sim`: glare of any shape, clipping, a spot with a halo,
noise, head jitter, the machine's own shear), and drove the real placement, survey, fit and check
through it. The other read the callers, the paths a run can take, the tests and the docs.

- A wrong cut. On a 3x3 turned 0.3°, a speck of print 0.8 mm across at 0.6 of the paper, 2.1-2.2 mm
  right of the bottom-left upright on the row the survey searched, was taken for the leg: the search
  took the first line of a leg's width nearest where it looked, the check measured the leg again on
  that same row and found the speck again, the end test only looked past the leg's free end, and the
  fit came out 0.47° off square with the machine's shear at 0.02°, inside the 0.5° the limits pass. Its
  corners cut 2.2 mm off; 6 of 180 such sheets passed.
- Right fits passed 0.2-0.55 mm off: a glare spot 2 mm across on the square's edge where the survey
  measured it, a sharp glare edge running 0.25-0.4 mm off the middle of a faint leg, an unprinted
  nozzle streak in a leg or along the square's edge.
- Right fits refused. A sealed pouch's dark line along the paper's left edge, about a millimetre wide,
  lies within the bottom-left upright's 6 mm search when the sheet is turned 0.4° or more anticlockwise
  (0.8° on the deck box): it was taken for the leg, had no level leg beside it, and the search stopped
  there, the stop blaming the print or the sheet not lying flat. 14 of the 168 logged 3x3 loads were
  turned 0.36° or more that way. Glare over the square that ends 1-3.5 mm past it left the paper 6 mm on,
  which the first look and the placement judged the square against, dimmer than the square's lifted
  ink; a sharp glare edge across the square's middle clipped one side's paper, so that side's depth came
  out under half the other's and the square never measured. Of 600 random sheets within what must
  register, 110 were refused, 88 of them at the bottom-left L.
- A faint leg's end test refused a dip of 40-60 levels in the paper past it; a 3x3 laid 0.55 mm or more
  left of the mat's zero said "Couldn't find the top-left square" instead of that it lay too far left;
  a reading that gave no number ended as "Couldn't find" too.
- On firmware other than V1.04, or with a2 not answering, the default sensor registration stopped with
  "Rerun with --register scan", which neither the wizard nor the deck box's cut can pass, after a
  warning about "the slow one" and before the stop menu's advice to press the sheet flat; the README and
  the deck box runbook said it fell back on the scan by itself. Seven rules had no test that failed
  without them: dropping the check's verdict altogether survived every test. Diagnose read TB63 and
  judged by TB63's levels while every cut registered on a2, and the a2 stops sent operators to it.

First thought: the design itself had failed again. It hadn't: every judgement still came from ink and
paper read on the same load, at halfway, by levels, and none of the findings broke that. What failed was
two shortcuts on top of it. The check measured each mark again from another start but at the same
place, so a feature on that row measured the same twice, and the survey took the first line of the right
width, without asking whether the rest of the L agreed with it. Under them, readings assumed to be what
they usually are: the paper 6 mm past the square taken to be on the same light as the square, a clipped
side's depth taken at face value, the square's ink taken to run in a line from side to side. And the
messages and docs described a fallback the code had dropped.

The lessons: see "A fit with no spare measurement can't check itself" (another path means another place)
and "The first match is a candidate, not the answer" above, and the stop's advice under "A wrapper must
not offer more than the commands it wraps".

What changed (5d431f5, and the tools in 9c91334). The check (`driver.check_a2`) measures each mark at two
places away from where the survey did (`sensing.measures`): the square across through rows 1.25 mm above
and below its middle and
down through columns 1.25 mm either side, each leg 1.75 mm from its L's corner and 1.5 mm short of its
end. Each place within 0.35 mm of the fit, and the two within 0.35 mm of each other; a place where nothing
measures leaves the mark to the other. An L's legs must measure alike in width, the narrower at least 0.7
of the wider (`survey.LEGS_ALIKE`; the replayed logs came to 0.78 at the least), unless both sides of a
leg's paper clip. A line runs on past a leg's end only where it stands out at both 1.5 and 2.5 mm past
it, by half the leg's depth and by 40 levels. The cut then goes through the middle of each mark's three
measures (`driver.refined`), judged again. The survey's L (`own_ell`) is the first line nearest where it
is expected that has the L's other leg beside it, and one under half as deep or 0.7 as wide as that leg
is taken only when no other L turns up. The square: each edge on its own side's ink and paper where the
ink steps across it (`LINEAR_INK`), a side clipped at the ADC's top exempt from BALANCE, the paper 0.75 mm
past an edge where 1.25 mm doesn't stand out, the far paper just past the far edge where 6 mm on doesn't
(`NEAR_FAR`), the square about the first look itself where the rough edge was a glare step, and rows
1.25 mm above and below where it doesn't measure on its expected row. The placement and its hunt read
the paper just past the square's right edge where the paper 6 mm on doesn't stand out. A sheet whose
square's left paper lies past the sensor's reach stops before the survey saying it lies too far left; a
place past the reach in a search is unknown, in the check too, where it stopped the run. A reading with
no number at a mark is said as the link (`sensing.no_reading`), in the survey and the check. The check's
stops say what went wrong (a mark measured elsewhere, legs unlike, a line running on, no reading), and a
fit whose marks lie too far apart says to check it printed at 100 %. Without the fast reading the run
stops at once and its menu offers the Cameo's own scan, first, and after any stop of the sensor's
registration offers it beside "try again" (`cutmenu.SCAN`, `cli._after_stop`): the operator's choice
only, since a scan miscut a sheet on 2026-11-11. Diagnose reads a2 where the Cameo has it and says which
it read with. `check_marks` is TB63's alone; its a2 branch and `check_a2`'s `checks`, reached only from a
test that claimed `held` used it, are gone. The a2 check logs `check_a2` and `check_a2_mark`, and the fit
it cuts through `sensor_refit`. The replay and both simulators are in `tools/`.

In the reviewer's model (`tools/sensor_sim`), before and after: 600 random in-spec sheets pass 490 and
568 times, refused 110 and 32; the fits that pass lie within 0.038 and 0.029 mm of the marks (median;
90th percentile 0.083 and 0.062, the worst 0.27 and 0.29), none over 0.35 either time. The speck passes 6
of 180 times 2.2 mm off before, none after (all 180 fit). The sealed border turned -1° to 1°: 10 of 42
refused before, none after. Glare over the square ending 1-3.5 mm past it: 58 of 96 refused before, 2
after (where it ends 1 mm past); a sharp glare edge across it: 48 of 96 refused before, none after. A
glare spot on the square's edge: 26 of 108 refused and passes up to 0.36 mm off before, 1 refused and up
to 0.18 mm after. Every single mark misfound 0.75-2 mm (1,920) and every frame shifted (280) on 40 sheets
is refused before and after, and every erased mark or leg (420). A glare edge along a faint leg still
passes fits up to 0.41 mm off (0.54 before), and an unprinted streak along a mark's whole edge up to 0.29
(0.35). In `tests/a2_sheet.py`, all 48 conditions cut before and after, within 0.135 mm of the marks
after (0.106 before), and a sharp glare edge across the square's middle, which stopped before, fits
within 0.2 mm. A sheet takes about 200 readings from the placement to ready to cut, 35-45 s (197 in
`tests/a2_sheet.py`, 220 in the reviewer's model, median), against 137 and 157, 25-35 s.

Replayed on profiles fitted to every logged a2 load (`tools/replay/model_replay.py --check`), the new
survey fits each of the 181 loads the code before it fitted exactly where that did (to 0.000 mm); the
check passes all 134 that cut, reading 120 times; and the fit the job would cut through moves 0.024 mm at
most from the survey's (0.028 mm from the logged fit, median; 0.077 at the 90th percentile, 0.32 the
most, the moves of the entry below). Of the 48 that didn't cut, 46 fit and pass; foil-staples 20:03 on
11-15 stops (laid 0.62 mm left of the mat's zero, the paper left of its square past the sensor's reach,
which the replay's survey doesn't know about) and Thomil 19:55 on 11-24 still stops on readings the logs
don't have. The check's places and the paper past each leg's end lie where no log read, so the replay
takes each mark there to be straight and blank past its end: it shows that right fits pass, not what a
speck or a streak there would do.

Limits: glare over the square that ends a millimetre or less past it, and a sheet lying 3 mm or more off
its expected place under glare that ends 1.5 mm past the square, stop (the reviewer's model and the
probes behind `tests/test_cameo_register_a2.py`); a sharp glare edge across the square's middle fits up
to 0.2 mm off, the clipped side's halfway lying too near the ink (pinned in that file); glare along a
faint leg and a streak along a mark's whole edge, above. Each mark's check costs about 10 readings more
than before, a sheet some 10 s. Not yet run on the Cameo.

Later the same day the check got cheaper (d13361e). It measured each place as the survey searches, halving
from a mark's ink towards its paper, though it knows where the fit puts each edge. Each place now first
reads, in one sweep across the mark, the mark's ink, the paper either side and the places halving to each
edge reads on a right fit (`survey.verify_line`, `verify_square_edges`), and then measures by the same
rules, which find those readings already taken; the square skips the halving step that only shows its edge
lies nearer, eight readings a place for ten. The square's four ink corners lie on both the row and the
column the check reads through them, 0.01-0.03 mm apart, and are read once (`driver.SHARE`). The second
place past a leg's end is read only where the first shows a line, since a line must run on at both. And
the check starts at the top-right L, where the survey ends (`driver.VISIT`): two long moves where it made
three. Replayed on every logged load, the check takes 96 readings where it took 120 (median; the survey's
75 unchanged), 20 s where it took 25 at 0.21 s a reading. All 134 loads that cut pass, the fit they would
cut through within 0.006 mm of before, and 46 of the other 48 as before. The logs also say what a reading
costs: 0.18 s after a move under 1.75 mm, 0.27-0.3 s after one of 2-10 mm, 1.0 s after one of 200 mm and
1.4 s after 340. Costed that way, the check took 30 s in the reviewer's model and takes 21. The flatness pass
before the survey went too on this path (4 s a sheet in 94 logged runs): its quiet points along the top
fed nothing after the rework, since the later TB63 checks ignore a2 levels and the survey stops on a
reading with no number as the pass did. `--register scan` still reads them.

Half the readings was the aim, and it can't be had without giving up a rule. A leg's place needs its ink
and the paper either side, for halfway on each side, and two readings within 0.35 mm of each other either
side of each edge to place it: seven, which it already took. Interpolating across 0.6 mm put the square
0.04 mm off on most replayed runs (`survey.GAP`), and on an edge as sharp as the logs' sharpest one reading
at the expected edge, interpolated to the ink, reads an offset about three times over; paper read nearer
than 1.25 mm lies in the leg's blur. The savings are the square's halvings and corners, the second place
past each end, and the moves.

A first try read two readings 0.35 mm apart centred on where the fit puts each edge, the tightest bracket
for a clean edge. It took as few readings and passed a glare spot on the square's edge a little closer, but
found a pale unprinted streak just inside the square's edge more often than halving does: where one ran
along the whole edge the cut came out 0.28-0.31 mm off over three noise streams of the reviewer's model,
against 0.24-0.29. Reading the halving's own places, each mark measures from the same readings as before.
In the reviewer's model, before and after: 600 sheets pass 568 and 570 times (two right fits the width rule
refused now pass), within 0.029 and 0.028 mm (median; 0.062 and 0.061 at the 90th percentile; the worst
0.29 and 0.33, one sheet whose bottom-left L measures 0.15 mm off and whose fit came out 0.25-0.36 mm off
over 16 noise streams on the code before); every single misfind (1,920), shifted frame (280), erased mark
or leg (420) and speck beside a leg is refused as before; a glare spot on the square's edge passes up to
0.16 mm off (0.18), a glare edge along a faint leg 0.40 (0.41), a streak along a whole edge 0.28 (0.29).
Its squares read narrower at halfway than the logged loads' (4.86-5.21 mm), their edges more often short
of the halving's last places, and the check takes about 100 readings there. Not yet run on the Cameo.

## 2026-12-14: two reviews found the a2 fix of the same day passing fits a millimetre off

The entry below describes four commits (92c1dc2, da57607, e499ad8, 45d972c) that judged every a2 mark
against paper read round it on the same load. Two reviews of them, the same day and before any of it
ran on the Cameo, found wrong cuts they let through in the very simulator they were tested in:

- A first look in the blur just past the square's right edge, the paper brightening that way, put the
  square's first edge 1-2 mm out. The paper read past the other edge then lay on the square and read
  dark, was taken for the pouch's band, and the near edge came from the square's size: the fit 0.95 mm
  off (paper x0.7, rising 40 % over 10 mm, the spot 1.25-1.5 times as wide), passed by the check.
- The check passed a square 1-1.25 mm off: its paper point lay 0.25 mm from the ink and read 0.71 of
  the palest paper, over the 0.55 it asked, where right fits read 0.63-0.71. It took ink as under half
  the palest of an L's paper points, so one point on a patch 1.42 times brighter passed a leg 0.75-1 mm
  off. Every single mark misfound by a millimetre passed: the tests only ever shifted whole frames.
- With a faint top-right L the search reached 7 mm and could take the paper's edge or a sealed
  border's dark line for a leg, stopped only by the 1.5 % stretch limit with 0.3 % to spare (Kelsien
  14:42 had done it with the top edge, stopped by 0.80° of squareness).
- It refused right fits too: a faint leg the survey measured against its brighter side failed the
  check's "under 0.75 of every side", and the placement wanted the square under half the paper beside
  it, which a square under glare (335 beside 616, Kelsien 14:27) or at 0.54-0.58 of it (a laminated
  3x3 at 21:12 on 12-13) wasn't.
- A side that gave no reading counted as paper; a crossing at 0.0 mm counted as none; a missing L
  cost about 100 readings; a reading that came back as no number told the operator to press the sheet
  down; and on `--register scan` the TB63 check's guard read a2 quiet points that judged nothing any more.

First thought, in the entry below: the flaw was one reading taken elsewhere, and paper read round each
mark on the same load would fix it. What it was: the rules were still shares of paper (ink under half
of it, a faint mark under 0.75 of it, paper over 0.55 of the palest), and a share holds only while the
light multiplies ink and paper alike. Glare adds to both: Kelsien's square at 335 beside paper clipped at
616 is an ink share of 0.54 or more, where black ink on even film reads 0.17. The check tested
brightness at fixed points, which a fit a millimetre off can still meet, and the fit has no measurement
to spare: three marks give six numbers for six unknowns, so a misfound mark shows only as 0.35-0.5 % of
stretch or 0.2-0.29° of shear, inside what printers and pouches do. And nothing tested could show it.
The simulator multiplied brightness and nothing else, with linear slopes, the code's own model; the
replay fitted the logs with that model too; and its spot (0.45 mm) was smoother than the logs' edges,
some as sharp as 0.15 mm, where halving an edge once more turned out to matter after all.

The lessons: see "Judge a reading by what glare can't change", "A fit with no spare measurement can't
check itself" and "A simulator built on the code's model can't find the model's mistakes" above.

What changed (e54e8f0, c10790d, 172dde3). Every a2 judgement is a position or a difference read on
the same load: each edge lies halfway between the ink and the paper read either side of it (the square's
paper and ink each in a line across it, a leg's each side on its own), a reading stands out by
`sensing.A2_CONTRAST` (40 levels: repeat readings of one point differ by 2-7, the faintest logged mark
stood 74 under its paper), and a side standing under half as far over its ink as the other side is no
edge. Each mark is measured again about the middle its last measure gave until that settles, and the
square's near edge is never taken from its size; a place that gave no reading is unknown. The check after
the fit (`driver.check_a2`) measures every mark again from where the fit puts it and refuses a mark more
than 0.35 mm from it, or a line running on past a leg's free end as deep as the leg. On a2 `judge` takes
-0.1° to 0.5° off square and 0.5 % of stretch, from the 182 logged fits (0.02-0.36°, -0.22 % to +0.29 %);
of eight edge-on fits it now refuses all, where 0.4° and 1.5 % passed three. An L's other leg is
looked for 2 mm either side, and a missing L stops in 20-45 readings. The placement, its hunt and the
portrait check judge the square by `A2_CONTRAST` against paper read beside it, and halve to its edges at
halfway between its middle and that paper; a reading there that gave no number is unknown, where it had
counted as paper. A flatness reading that came back as no number says so ("The Cameo's sensor gave no
reading by the … corner"). On `--register scan` the TB63 check takes ink as proven by the mark's own TB63
paper points.

In the simulator (`tests/a2_sheet.py`, now with glare, a bump or a step in brightness beside each mark,
and noise; 24 conditions on the deck box and the 3x3), a right fit lands within 0.1 mm of the marks and
passes, within 0.15 mm where glare clips the paper on one side of a mark at the ADC's top or rises across
it within a millimetre; every whole frame shifted 0.75-2 mm and every single mark misfound 0.75-2 mm, on
either axis, is refused and that mark named; frames on the band, the paper's edge, the sealed border and a
card's print are refused, the print 1 mm nearer the edge included. The first of the two reviews found the
first look in the blur past the square (the first finding above); its sweep of that first look, over
13,140 starts from 3.6 mm left to 3.6 mm right of the square under paper x0.4-1.5, slopes, blur and glare,
puts its middle within 0.13 mm (it was 0.95 mm off). A sheet takes 130-190 readings, 25-35 s, against
95-105 before.

Replayed on profiles fitted to every logged a2 load (`tools/replay/model_replay.py`, whose control
reproduces the code that ran to 0.017 mm), the 134 runs that cut all fit again, their mark corners moving
0.03 mm (median; 90th percentile 0.08, the most 0.32). Eight move more than 0.1 mm. Six are the square's,
and there the new square sits within 0.001 mm of the profile's own middle across (median; 0.004 down)
where the logged one sat 0.020 off (0.008 down); the largest are the two narrow fits that cut, Thomil
20:10 on 11-24 (202.61 mm wide to 202.93) and swamps 10:49 on 11-25 (202.71 to 203.02). The other two are
the top-right L's legs on the faint laminated 3x3 of 2026-12-13 (21:12 and 21:18), 0.07-0.15 mm, where
nothing says which is right. Each leg otherwise moves 0.007-0.010 mm (median; 90th percentile under
0.03). The check passes all 134, every mark measuring again within 0.035 mm of its fit. Of the 48 loads
that didn't cut, 47 now fit and pass, the 34 the earlier checks refused among them, and the narrow fits
of 2026-11-24 to 12-02 come out as wide as their sheets' other tries (bun-ball 13:23 from 202.56 to
203.01, swamps 10:41 from 202.66 to 202.94); Thomil 19:55 on 11-24 stops in the survey, on readings the
logs don't have. bun-ball 14:00 and 14:01 on 11-29 come out 202.82-202.83, on profiles that miss the
logs' readings by 23-34 levels: unsettled. The check's reading past each leg's end lies where no log
read, so the replay can't test it. Of the 232 logged placements, the 60 the new rules read only logged
points for come out as logged but five, each moved one halving step (0.37-0.75 mm) by halfway now lying
between the square's middle and the paper beside it; the hunt now reads paper past every reading, which
the logs don't hold, so the rest can't be replayed. Where the placement puts the survey's first look
moves no fit: from every first look within 3.6 mm of the square's middle that finds the square, the
survey measures it within 0.13 mm.

Limits, pinned in tests: where the ADC clips the paper on one side of a mark, that side's halfway lies too
near the ink, and the mark measures up to 0.13 mm towards it; a faint leg under glare that rises across it
within a millimetre or two by up to half its depth moves up to 0.13 mm (more is refused); an L printed within a millimetre of a sealed pouch's edge (the
3x3's top-right, the print 2.5 mm nearer the edge than the layout) measures as one line with the edge's
dark line and the fit comes out 0.3-0.4 mm wide, the check agreeing. Not yet run on the Cameo.

## 2026-12-14: a laminated deck box failed registration eight times, the check refusing right fits

Kelsien's deck box failed registration eight times between 14:10 and 14:46, at a different mark
each time, and cut on the ninth try. Arahbo, Yuma and Anti-Venom, printed the same night and
laminated the same way, cut on the same code (ccd425a) and the same blade just before it. Anti-Venom
had failed the same way at 12:30.

The session logs in output/cut (`quiet`, `check`, `sensor_fit`) show the sheet changed, not the code.
On the four sheets that cut, blank paper read in a steady band per corner (418-613). On Kelsien the
same corner read anything from 217 to 616 from one load to the next, with ink moving the same way:
the bottom-left read paper at 217-259 and legs at 28-52 on one load; the top-left read paper clipped
at 614-616 and the square at 335 on another. A glossy film that tilts the sensor's light toward or
away from it does that, and the patches move with every reload. The room light was ruled out on
2026-12-13. Jonas presses every sheet onto the mat hard with a cloth-wrapped scraper and sees no
lifting, but a mat losing its tack could let a sheet lift by less than the eye can see, which would dim
the paper and blur the marks' edges, unevenly across a few millimetres. What makes the brightness move
is not known, and the registration shouldn't depend on either answer.

Four of the eight failures, and Anti-Venom's at 12:30, were `check_marks` refusing a fit the survey
got right: 286.86-286.93 x 200.24-200.42 mm, against 286.93 x 200.40 on the try that cut, with ink at
the refused mark 2.6-9 times darker than the paper beside it (1.8 where that paper clipped at 616).
The check judges each blank-paper point against one `quiet` reading taken a few millimetres away
before the survey and wants at least 0.75 of it. One quiet point on a bright patch (496 above the
top-left square, the paper round the square 327-387) failed the sheet. Where the quiet point read
under `A2_PAPER_MIN` (300), the check swapped in `A2_PAPER` (550), measured on one sheet on
2026-11-11, so paper at 188-259 beside legs at 27-52 read as ink. The try that cut passed with
top-left paper just as dim, 4 levels over the line. Of the other four failures, the top-right L
wasn't found twice and a fit came out 0.80° off square once (Kelsien's top-right legs read 0.53-0.70
of their paper, the faint top-right marks of 2026-12-13), and once the placement search found no
square.

The lesson: "A threshold measured on one sheet belongs to that sheet" went into the ink side of the
check on 2026-12-13 and left the paper side holding one reading and one constant, so a right fit
passed or failed on where a bright patch fell. A check of a fitted frame should test what a wrong
frame would change: on the same load, ink at the fitted ink points clearly darker than the paper
points round the same mark. A sensor near its ceiling (616) also understates contrast; a clipped
reading means at least that much.

What changed: on a2, `check_marks` hands over to `driver.check_a2`, which judges each mark against
blank paper read round that same mark on the same load. It reads a mark's paper points first, and the
palest of them is that mark's paper. Each paper point must read at least 0.55 of it
(`sensing.A2_CHECK_PAPER`), and the ink under half of it; a mark that reads between passes as faint
when its darkest reading is under 0.75 of the paper right beside it on every side (a leg's sides
1.25 mm off, or the square's four paper points), each of those reading as paper. Across the right
fits in the logs, the darkest ink came to at most 0.65 of its mark's paper and every paper point to
at least 0.63 of it. The quiet point, the 550 fallback and the rule that ink counts only where the
quiet point read as paper are gone from this check: where the paper round a mark reads like its ink,
no ink reading passes against it, which is what that rule was for. A clipped paper reading only makes
the contrast look smaller, so a pass computed with it stands. The TB63 check after a scan is
unchanged: its thresholds are absolute (ink 250-255 against paper up to 245). (Corrected the same day:
it did use the a2 quiet points, on `--register scan` with the debug sensor open: an ink reading counted
only where the quiet point beside its mark read as paper, and once those readings stopped judging
anything on a2, any reply passed that test. See the entry above.)

Replayed through both rules, the 182 logged a2 checks from 2026-11-11 to 12-14 (the old rule's
replay agrees with the logged verdict on all 168 it can judge): the 134 that cut pass under both,
and the five right fits refused on 2026-12-14 pass under the new one. On Kelsien's 14:27 try the
top-right upright leg would now take nudges and sides that weren't read then; estimated from the
survey's readings across that leg on the same load, it passes as faint (257 against 456 and 387).
Twenty more fits the old rule refused pass under the new one, and six of those were off: they came
out 0.26-0.45 mm narrower than the next try (bun-ball 13:23, 13:43 and 14:01 on 2026-11-29, swamps
10:41 on 11-25, Thomil 20:14 on 11-24, Thomil swaps 09:13 on 12-02). In each, the square's blank
paper read 0.56-0.83 of the quiet point above it, and the survey, which pins the square's edges
halfway between 100 and that quiet point, put an edge too far out: on bun-ball 13:23 the first reading
past the square's right edge read 339 against ink at 82 and paper at 404-433, exactly the survey's
halfway to the quiet point's 578, so it counted as ink and the edge went there. The old check
refused these for the same dim paper, by accident; no reading the check takes resolves 0.4 mm. The
other fourteen read the same width as their next try. In the simulator (`tests/test_cameo_check_a2.py`,
a sheet read through a spot fitted to the test sheet's profiles) the new rule refuses every frame a
millimetre or more off with each corner anywhere from x0.4 to x1.5 as bright (from 0.75 mm on an
even sheet), and frames on the pouch's band or the paper's edge, as the old rule does; both pass a
frame half a millimetre off. (Corrected the same day: that held for whole frames shifted, the only kind
the tests tried. A single mark misfound by a millimetre passed both rules under every condition, and on a
patch one point 1.42 times brighter than the rest, a frame 1-1.25 mm off passed too. See the entry above.)

The survey had the same flaw. It measured every leg where its readings crossed halfway from A2_INK
(100) to the quiet point, and took a reading as a line only against that point. Kelsien's faint
top-right legs read 307-348 at their darkest, 6-16 levels under that halfway, so the edges went where
the readings barely crossed it: the legs measured 0.02-0.35 mm wide and were passed over, twice
ending in "Couldn't find the top-right mark" (14:29, 14:45) and once with the paper's top edge,
4.7 mm off, taken for the level leg (14:42, the fit 0.80° off square). Now, on a2, `survey.own_line`
reads the paper 1.75 mm either side of a line and puts its edges halfway between the palest of the
two and the line's own darkest reading, and the search counts a reading as standing out against the
palest one it has taken. (Overtaken the same day by the paragraph after next, which reads that paper
1.25 mm out and follows a line between the two sides, and then by the entry above.) Replayed on those three tries' logged readings (every point the new code
reads lies on a logged reading or between two up to 0.9 mm apart), it finds the top-right upright at
294.29 mm, 1.15 mm wide, where the old code had a 0.02 mm sliver at 294.22, at 296.81 in the 14:45
try, and the level leg at 8.21 instead of the paper's edge at 3.52. With those, 14:45 fits 286.85 x
200.34 mm and 14:42 fits 286.97 x 200.48, square, against 286.93 x 200.40 on the try that cut;
14:29 fits 286.81 x 199.92, its height from marks measured as the old code did. Over the other 631
logged leg searches the replay can cover, the new code puts each leg within 0.03 mm of where the old
one did (95th percentile; median 0.002). Each leg costs two more readings, 8 on a sheet, about 1.5 s.

The rest of the flaw went the same day. The survey still measured the square halfway from A2_INK to
the quiet point (the six fits above); the search judged its first reading against the quiet point and
gave up after eight readings with none above halfway to it; the flatness check before the survey
stopped the run where a quiet point read under half the top margin's paper, or that paper under 300;
and before all of it, the placement took any reading under 300 (A2_PAPER_MIN) for no paper at all and
judged the square's middle against 550 (A2_PAPER) instead. The flatness check had already stopped fine
sheets: one laminated 3x3 twice on 2026-12-13 (21:30, 21:31) as "too dark to tell from ink", its top
margin at 279 and 287 with the quiet points at 1.25-1.87 times that, and it cut on the next load; and
Raggadragga's top-right at 14:51 the same day, its quiet point at 0.48 of the top margin, which cut two
loads later at 0.58.

What changed: on a2 nothing read before the survey judges a mark, and no reading is judged against a
fixed level. The square (`survey.own_square_side`) reads the paper 6 mm past its far edge (blank on
every sheet), which says whether the first reading stands out at all and gives a rough far edge; then
its ink 1.25 mm inside each edge and the paper 1.25 mm past it, the near edge where the square's size
puts it. Paper's level runs in a line between the two paper readings, the ink is the same share of it,
and each edge lies where the readings cross halfway between them, so a slope across the square moves
neither edge. Paper past the near edge under 0.55 of the far side's (the pouch's band) leaves the near
edge to the size. A leg reads its paper 1.25 mm either side (1.75 before; on the 3x3 that reading lay
1.25 mm from the quiet point inside the L), follows a line between the two the same way, and is read
again about its middle where the darkest reading lay off it. The search (`own_search`) measures a
reading once it reads under 0.75 of the palest reading within 1.75 mm and no darker reading lies a step
either side, and runs its whole reach: at most 29 readings, 6 s, before measuring what it finds, each
line about 10 readings more. On a2 the flatness readings stop the run
only where the sensor gives no reading: one reading can't tell a lifted corner from a dim patch, and
the marks are judged against their own paper after it. The placement takes any reading as the paper's
level; 550 stands in only where none answered. A2_INK stays for one thing, the halfway at which the
placement pins the square's edges to place the survey's first looks: whenever it runs, that halfway
lies between the square's ink and the paper beside it, and taken as a share of the paper instead it
moved 6 of the 232 logged placements by a halving step, and 4 of the 5 that went on to a survey further
from where the survey found the square. A sheet takes about 20 more readings, some 5 s: 74-86 in the simulator, against 53-61.

The replay. A harness answering each reading from what the load logged reproduces all 182 logged a2
fits exactly on the code that ran. The new code reads mostly where the logs have nothing (the square's
ink and paper either side of each edge, the paper past it), so each row the survey read across a mark
was fitted with the sensor's own model of it (paper in a line, ink a share of it, a Gaussian spot),
every reading of that load on or near the row going in, and both codes were run on those profiles. The
code that ran reproduces its own fits there to 0.017 mm (median; 90th percentile 0.043). On the 133 runs
that cut, the new code moves the fit's mark corners by 0.027 mm (median; 90th percentile 0.081), each
leg by 0.007 (95th percentile 0.024) and the square by 0.012 (95th percentile 0.072). Where the square
moves, the logs alone say why: where the old cut sat in each of its edges' own contrast (against the
square's middle and the paper the check read 1.25 mm past that edge), and whether the old survey fell
back on the square's size, predict the old square's error, and the new code's move undoes it
(correlation -0.94 across, -0.82 down, over 179 runs; 0.012 mm left, median, 0.043 at the 90th
percentile). The six fits, width before and after against the next try:

| try | width before | after | next try |
| --- | --- | --- | --- |
| bun-ball 13:23 | 202.56 | 202.96 | 203.00 |
| bun-ball 13:43 | 202.66 | 202.92 | 203.02 |
| bun-ball 14:01 | 202.80 | 202.84 (202.97 by the logs' own prediction) | 203.01 |
| swamps 10:41 | 202.66 | 202.94 (203.07 by the prediction) | 203.04 |
| Thomil 20:14 | 202.59 | 202.93 | 202.88 |
| Thomil swaps 09:13 | 202.93 | 203.00, its height 279.31 to 279.74 | 203.27, height 279.51 |

For bun-ball 14:01, swamps 10:41 and Thomil swaps 09:13 the fitted profiles reproduce the old fit
only to 0.19-0.30 mm (their square's paper doesn't run in a line), so those three are estimates, and
Thomil swaps 09:13 isn't settled. Two more fits of the same kind cut: swamps 10:49 on 2026-11-25
(202.71 mm wide, the sheet's other tries 203.01-203.07) and Thomil 20:10 on 11-24 (202.61, its other
cuts 202.87-202.98), 0.3 mm narrow at the left edge; the new code fits them 203.02 and 202.93. Two
laminated 3x3 tries that cut on 2026-12-13 move 0.15-0.17 mm (21:18, 21:28: a faint square on a steep
slope), where the profiles reproduce the old fit only to 0.14 mm: unsettled too. Replayed on all 232
logged a2 placements, the new rules locate the square as the run did in all but one: vadrik-swaps 10:38
on 12-02, stopped as lifting with the square's middle and the paper beside it both at about 195, would
hunt instead, on readings the log doesn't have.

In the simulator (`tests/test_cameo_register_a2.py`, the whole registration through `driver.cut`, and
the sheet in `tests/a2_sheet.py`), the fit lands within 0.1 mm of the marks and passes the check on
both sheets with each corner x0.4 to x1.5 as bright and clipped at 616, a slope of 30-50 % over 10 mm
across every mark, the spot 1.5 times as wide, evenly or rising across a few millimetres, and the quiet
point on a patch brighter or dimmer than its mark, alone and together: 0.005-0.052 mm, and 0.09 where a
x1.5 patch clips the paper on one side of the square only. The code before this change stopped on six
of those 13 conditions on each sheet (as a sheet lifting off the mat, as paper too dark, or as a mark
it couldn't find), fitted the deck box's square 0.63 mm off with the quiet point bright and passed it,
and came within 0.07-0.11 mm under a slope. Frames 1 and 2 mm off, on the pouch's band, on the paper's
edge or the sealed border, and the square on a card's print are refused under every condition
(`tests/test_cameo_check_a2.py`).

Limits, pinned in tests: a faint leg (0.7 of its paper at its darkest) seen through a spot a quarter
wider, or on a patch past the ADC's top, no longer stands out, and the survey says it can't find the
mark; patches past about x2 do the same to black legs. On the 3x3 the check's paper point inside each
L lies 0.5 mm from the quiet point, and a patch there under 0.55 of the paper outside the L fails the
check on a right fit. Where one L's paper points span 0.56-1.0 of each other (beyond the 0.63-1.0 of the
sheets that cut), the check can pass that L a millimetre off, judging its leg's ink against the
palest of them, and the other L refuses the frame. Not yet run on the Cameo.

## 2026-12-14: the deck box's cuts moved here from the workbench

Until now the paper deck box workbench (formeriet) drove the Cameo through `cut-proxies`: it kept
its own copy of how a box is cut (the blade for each paper and pouch, where a pouch lies on the
mat, the window merged into the box for an open window, how many proof targets were cut) and turned
it into flags. Three encounters came from that split:

- **Tatyova's window cut at force 33, meant to be 20** (2026-11-11). The workbench's dev server had
  loaded its cut settings at startup and kept sending the old ones after the file changed; the
  session log's `FX33` showed what was sent. The window came out clean, so 33 stayed.
- **Every `--svg` cut failed** the same day, the str-for-Path bug above: the workbench's cuts were
  the only `--svg` cuts, and no test here sent one.
- **Proof cuts were counted by reading `cut-proxies`' output** with a pattern, and when its wording
  changed (2026-11-29, "Proof cut on target N") the workbench had to follow.

The class: two programs held the knowledge of one job, joined by a command line, so every change on
one side had to be mirrored on the other, and a running process could hold an old copy. The lesson:
one program owns a job, and the hand-over between programs carries what the artifact is (its cut
files, its marks, its targets, its paper), never how to process it. What changed: `mtg-proxy deckbox
add` takes a printed sheet over and copies its cut files into a folder of its own, the window and
box cuts run through `cut_flow` here, the sheet's sheet.json keeps what is cut and the proof targets
used (from the cut's own options, not its output), and the box and window blades are presets beside
the proxy sheets', under the same Blade settings.

The same day, a review of the move found the deck box still keeping its own copy of cut settings
inside mtg-proxy, the same class one level down: one setting or behaviour defined per workflow, so
a change reached one workflow and not the other.

- **A blade change saved after a cut didn't reach one more pass on a box of another stock.** The
  box's blade for anything but 220 gsm in 80 µm was worked out when the cut was planned and handed
  to the cut loop as fixed flags, and flags win over the saved preset. The 3x3 sheets and the
  measured stock took the change; this didn't. Now the plan hands the loop how to work the blade
  out (`blade`), and the loop asks it again after the blade settings change, as it asks the preset.
- **The fold score and the cardstock window couldn't be adjusted.** The score blade (force 15,
  speed 10, depth 3) and the cardstock window (the paper preset at force 20, depth 3, 2 passes)
  went in as flags, out of Blade settings' reach, and the cardstock flags overrode a saved paper
  blade. The score blade is now part of the `box` preset and the cardstock window a preset of its
  own (`window-cardstock`), both in Blade settings.
- **What to try for a sheet that won't register, and diagnose, were the deck box's alone**, in the
  wizard; the menus of what a cut can do were two lists in different words; the print papers were
  in three tables; where a pouch lies on the mat was in two modules. Each is one now, read by both
  workflows: `cutmenu.MODES` and the stop menu, `papers.PAPERS`, `cutting.PAPER_AT`.
- **Checking the new `blade` options by hand wrote the operator's data/blade.json.** Tests point
  `cutting.BLADE_FILE` elsewhere (tests/conftest.py); a command run from the checkout doesn't. The
  saved box change was reset at once and the file is as it was. Check a command that saves
  settings through a test, or with the file's path patched, never against the checkout.

The lesson: when a job moves into a program, move its settings into the program's own places for
them (the presets, the menus, the tables), not beside them. A test that saves a blade change and
then runs each workflow's next cut shows whether a setting lives once: run it for every workflow.

The deck box's earlier cut encounters, from the workbench's notes, for whoever cuts the next one:

- **Force 20 stopped short whatever the depth** (Aminatou, the first box on 220 gsm, 2026-10-26).
  First thought: a heavier sheet wants more depth, so it was cut at depth 6, then test squares at
  7, 8 and 9. All stopped equally short: the force limits it. Force 33, speed 4, depth 6, 3 passes
  went through, and is the `box` preset with a fourth pass since Tatyova's box held on after three
  (2026-11-11, cause unknown; the blade may be wearing).
- **Proof cuts on the marks ruined the marks** (Aminatou, 2026-10-26). Three rounds traced the square
  and the L's at the box's force 33, and the grooves kept the scan from finding the square again.
  Proof cuts now go on targets of their own, one per round, at a light blade.
- **A dark sheet laminated straight off the printer clouded and delaminated** (Orah, 2026-10-26):
  the ink wasn't dry. The runbook says to let it dry first.
- **A continuous score along each fold delaminated the film** along the tuck's and the lid's folds
  (2026-10-26). The folds became 3.5 mm dashes scored in the light pass, which Orah's and Rocco's
  boxes proved the same day.
- **Boxes laid with the pouch's corner on the grid's lay further right than expected** (2026-10-28):
  4.5-6.7 mm right and 1.2-3.5 mm down against the 3 mm the pouch's margin gives, and three scans
  started on the pouch's band and missed. The cut now expects 5.5 right and 2.75 down
  (`deckbox.paper_at`, now `cutting.pouch_at`), within 1.6 mm of every one.
- **A 125 µm pouch is past the AutoBlade** (Gisa, 2026-11-01, above): six passes at force 33 left
  the bottom film whole, and force 38 skipped. The box blade warns from a 0.47 mm sandwich on.

## 2026-12-13: faint marks at the top of two laminated sheets failed registration ten times

After about 17 laminated sheets cut that evening, two new sheets failed registration on every try,
in two ways: "Couldn't find the top-right mark" (six times) and "The marks don't read where the
sensor found them" (four times). Jonas had watched the head sit over every mark. He dimmed the room
light, which changed nothing: the sensor has its own light.

The code was the same commit (8b98216) that had cut the nine sheets before, so the sheets were the
input that changed. Comparing each mark's levels across the session logs in output/cut (`survey`,
`check` and `quiet` events) showed it at once. On the 17 good sheets the top-right L's legs read
104-149 a2 and the square 68-107. On the two failing sheets the legs read 193-316 beside paper at
316-450, and the square 132-224. The bottom-left L read as dark as ever. A leg at 0.55-0.7 of its
paper never reaches the survey's halfway cut, (100 + paper) / 2, so `survey.line` dropped it. On
one try the search then ran 5 mm on and took the paper's edge inside the pouch (about 1 mm wide and
dark) for the upright leg, and found no level leg beside it. When the survey did find every mark
(203.00 x 279.00 mm apart, 0.02°), `check_marks` re-read each leg at the fitted centre and wanted
ink, under half the paper. The legs read "between", and the faint-leg fallback that check had for
TB63 was switched off for a2, on the assumption that a2 contrast is always strong.

What printed the marks faint at the top is not known: the print fading there, or cloudy laminate.

The lesson: see "A threshold measured on one sheet belongs to that sheet" above.

What changed (3c645e1): in `survey.A2_MODE` a leg that stands out from the paper but never reaches
halfway is measured against its own darkest reading, so its edges lie halfway between that and the
paper. `check_marks` passes a faint leg on a2 when its darkest reading is under `sensing.A2_FAINT`
(0.75) of the blank paper 1.25 mm off it on both sides. The failing session's own readings, replayed
through the new search, find both top-right legs about 1.3 mm wide where the print puts them, and the
next try on the Cameo cut the sheet. The refusal now names the mark ("The sensor found every mark,
but a second look didn't confirm the top-right mark"). A sheet whose legs read fainter than 0.75 of
their paper still stops, and the paper's edge still passes the leg-width filter when no real leg
comes first.

## 2026-12-13: the Cameo switched off mid-run crashed the cut

Jonas reported a crash when the Cameo disconnected or was switched off in the middle of a run. No
traceback was on record. The cut loop (`cli.cut_flow`) catches `CutError`, `EngineMissing`,
`LayoutError` and `RuntimeError`, and `run_cut` turns `TransportError` into a `CutError`, so the
question was what the transports raise when the link dies. Reproduced with stand-ins for bleak's
scanner and client and libusb's context and handle (`tests/fake_cameo.py`), on the code as it was:
over Bluetooth a write in flight raises bleak's own `BleakError("disconnected")` and every write after
it `BleakError("Service Discovery has not been performed yet")`; over USB the write raises
`USBErrorNoDevice`, and the transport's `close()` raised it a second time from `wrap_up`'s `finally`.
None of them is a `TransportError`, so each went past every handler to a traceback, the wizard
included. The same happened in the mat watch after a sheet, so switching the Cameo off after the
last sheet of a batch crashed too, and in the proof's y/r/q wait. A Cameo that went quiet before the
link noticed did not crash: its status query got no reply, and the cut said "stopped in the middle
of the cut (it says no reply)" and offered the whole job again over a sheet that was partly cut. The
proof wait also read its answer on a thread of its own, which a stop would have left reading the
terminal.

Counting which cards a stop had left cut turned up a second thing. The cut goes out in 1 KB pieces,
and the driver took the first "ready" after each piece as done. In output/cut, 7 of 2138 pieces sent
to the machine were answered "ready" 0.3-0.7 s after they arrived, before it started on them, and
the next piece went out on top. On 2026-12-02 (vadrik-swaps, 10:18) the last two pieces of a sheet
were, and the driver logged the cut done, sent the head home and closed the link with them still in
the machine. Whether this has anything to do with the blade catching that day is not known.

The lessons: see the two general lessons above, "A boundary that says what it raises" and "Ready is
not done".

What changed: the transports raise only `TransportError` and never raise from `close()`; a status
query with no reply is a lost connection. The proof wait reads stdin on the main thread and polls
the machine between reads. The cut takes "ready" only after seeing the machine move (or after 1.5 s
of "ready"), and the session counts the job's lines the machine finished (`session.Progress`). A stop
now says how far it got: a lost connection with nothing cut says so; part way through, it names
the slots cut ("slots 1-3, 6 are cut, 4, 5, 7-9 aren't"), counting a card only once the machine has
been seen working on its last piece and stopping. At a terminal the cut then watches the mat, finding
the Cameo again by itself ("Waiting for the Cameo: switch it on…"). With nothing cut, the same job
starts again once the sheet is reloaded, as any stop before cutting now does (marks not found, a
misread, a lifting sheet); after part of the cut a menu offers the cards not cut yet. Tested with the
stand-ins over Bluetooth and USB, not yet on the machine.

## 2026-12-02: the blade caught and the rest of the sheet cut out of place

Jonas reported that on a few sheets the cutter got caught part way through the cut and the cards
after that point were cut misaligned. Nothing in the driver saw it: the
session logs of the 2026-12-02 batches (vadrik-swaps and thomil-swaps) all end normally apart from
one marks misread that cut nothing, so a job that went wrong this way finishes looking like a good
one. Why the blade catches has not been looked into yet.

The general lesson: when the machine can fail in a way it can't report, the operator needs a way to
redo part of a job. A sheet's cut was all-or-nothing. `--slots` now cuts any subset of the nine
cards after a fresh registration, and the menu after a cut offers the same as "this sheet again,
only some slots". The slot numbers are the ones `redo` and the manifest already use (row by row
from the top-left, the order the engine places the fronts in); the DXF the cut comes from lists the
cards column by column, so the cut SVG is now written in slot order.

Jonas ran `--slots` on the Cameo on 2026-12-06 and it recut the sheet as intended.



Jonas cut the Batman deck's real-backs duplex sheet, and the backs of Tundra, Underground Sea and
Scrubland (30A 280, 281, 277) came out blurry. Nothing in the build had said a word. The first check
was of the image files, expecting the blurry ones to be smaller: every cached back was 745 × 1040,
sharp or not, because Scryfall enlarges a small image to its PNG size. The card JSON called all
three `image_status: lowres`.

The first fix warned on every printing Scryfall doesn't call `highres_scan`. On the deck's 99 backs it
flagged 12: the three duals, the five Special Guests fetch lands (SPG 111-118), LTC 358 and 361, and
LTR 409 and 421. Jonas held up the printed SPG Arid Mesa: it looked fine. Scryfall's `lowres` covers
any image that isn't from its own scanner, many of them sharp, so the label was the wrong input.

A measure of fine detail in the art box (FFT energy above half the Nyquist frequency) put the 30A
duals far below everything else, but its softest high-res scan, a comic-style Anguished Unmaking
(SOC 293), sat closer to them than to the median: art style moved the score. What held was measuring
the sharpest part of the whole card, which is always type, and type is sharp in any real scan: per
48-pixel tile, what halving the image and enlarging it again loses, at the 98th percentile tile. Over
218 backs, 991 cached Scryfall images and 253 of the deck's own renders, the 30A cards scored 2.9 to
4.7, a phone photo of a foil Rogue's Passage (SLD 7112, since replaced on Scryfall by a scan) 6.5,
and everything else 10.0 or more. The line is at 8.

What changed: `scans.py` measures every image on a build's sheets, fronts and backs, Scryfall's and
`--images`. The build names the blurry ones in run.json (`blurry`), with Scryfall's label as a note
and up to three printings it has a high-res scan of to pin instead, and ends with a framed warning;
`print` and the wizard's print step repeat it for the sheet they send. The Batman deck's
`make_duplex.py` builds from images it got itself, so it measures them with `scans.sharpness` and
records them the same way, and its `./deck build` now shows a framed warning in full and again when
the build ends, where before it kept only the last six lines of each step. Untested on paper: a card
scoring just above 8. The nearest measured, a digital Tropical Island render at 10.0 and the 2023
Asia Legacy Championship Volcanic Island at 10.5, look sharp on screen.

## 2026-11-29: the cut's output was written for the log, and the operator stopped reading it

Sheet 10 of the bun-ball batch stopped with "the sensor found no top-right L's upright leg within 3.5
mm of 13.1 mm down, 208.2 mm in, where the other marks put it", under a header of mark insets, a
blade line with offsets, a scan start in millimetres, and a warning quoting raw levels ("low contrast
inside the top-right L (blank paper: 375, mid-top: 508)"). Jonas, cutting the batch, asked for output
meant for him. Every line had been written while debugging registration, for an agent reading the
log, and the terminal echoed the same strings.

What changed: `SessionLog.say` and `warn` take the operator's sentence and a `detail`; both go to the
log, the terminal shows the sentence (`tell.py`), and `cut --verbose` adds the detail. `CutError`
carries a `detail` the same way, and the session log now records the stop as an `error` event. A
run is a headline ("Cutting bun-ball, sheet 10: 9 cards, laminate blade, 3 passes"), a few steps,
`!` warnings, and a stop that says what to check. The low-contrast warning now names the likely
cause: paper reads darker the nearer it lifts to the sensor.

## 2026-11-15: the first foil sheet

The first sheet on holographic sticker paper (`foil-staples`), kiss-cut with the new `foil` preset.
All nine cards cut on the first full run, but on the way:

- **The proof's `y` would have cut through a stale fit.** Jonas unloaded the mat to peel the proof
  square, reloaded it and said go. The prompt would have taken `y` and cut the cards through the fit
  read before the reload, and the reload had put the mat in 0.74 mm further left. First thought: none;
  it was caught only because the reload was mentioned. The class: the operator's answer is trusted
  without checking that the machine's state it rests on still holds. Changed: the proof wait polls the
  status every second and once more after the answer, and a mat that went out turns `y` and `r` into a
  stop that says to rerun (`driver.prove`, test in `test_cameo_proof.py`).
- **Two loads in six stopped before cutting with "the sensor can't reach 1.28 mm in on the mat".**
  First thought: Jonas had loaded the mat too far left. Partly, but the class is the default
  placement: an unlaminated sheet laid on the grid's corner puts the 3x3's left marks, 3.5 mm in, so
  that the blank paper read 2 mm outside them sits at the sensor's reach (1.7 mm in on the mat), and
  the mat goes in a few tenths of a millimetre differently each time. Laminated sheets lie about 5 mm
  right, in their pouch, and never came near it. The 17.5 mm head limit stays: past it the head may
  hit the frame and lose its place. Changed: a foil sheet is expected 2.5 mm right of the grid's
  corner (`cutting.FOIL_AT`, now `cutting.PAPER_AT["foil"]`), and the cut notes say to lay it there.
- **A bleak traceback when the Mac's Bluetooth was off.** Now a plain message that says to switch it on
  (`blueutil -p 1`) or use `--usb`.
- **Ink flaked a little along the cards' edges** at Silhouette Studio's holographic sticker setting,
  force 14, speed 13, depth 2. Proof squares on the margin, outline only (the X split them into
  triangles that showed nothing), still cut through the film at force 10 and at 7, the edge cleanest
  at 7. The preset is now force 7. Not yet known whether that frees whole cards as easily as a 3 mm
  square, which needed a slight tug.
- **The marks read 203.1-203.5 mm apart across**, against 203 printed and 203.01-203.02 on the
  laminated test sheet. Within the fit's 1.5 %, and the cards came out right. Not explained yet: the
  paper may print a little wider, or the bare holo film may show the legs' edges differently.

The lesson: an artifact's contract (here, the fit of a loaded sheet) holds only while the state it was
measured in holds, so a step that waits on a person has to check that state again before it acts. And
a new medium brings its own placement, not only its own blade: check where its marks fall against the
machine's reach before the first sheet.

## 2026-11-15: a wizard box printed twelve sheets of card backs

Seen: the kotis deck (106 cards, no double-faced ones) built from the wizard printed 24 pages on
glossy instead of 12: every second sheet was the generic "PROXY" card back. The job had left the
PC's queue before it could be paused, and it was cancelled at the printer partway through.

First thought: the wizard had changed a default. It hadn't: every other choice it passes matches
`mtg-proxy make`'s defaults. kotis/run.json said `fronts_only: false`, so the wizard's box "print
double-sided cards' backs (separate duplex PDF)" had been ticked. That label describes the default
duplex PDF for double-faced cards; the box actually set `fronts_only=False`, the old `--backs` mode,
which puts the card back behind every card in the main PDF. The print question said only "Print
kotis.pdf on the glossy queue?", so nothing showed 24 pages before the job went.

Lesson: see the general lesson on wrappers above. Sheets here are always fronts only, so the option
had no reason to exist anywhere.

Changed: the card-back option is gone altogether: the wizard boxes, `make --backs/--back`,
`backlog build --backs`, `make-back`, assets/back.png, the double-sided build path and the numbered
test backs. The build empties the engine's game/back, so no generic back can reach a PDF. run.json
no longer records `fronts_only` (older files still read). The wizard's print question now gives the
page count. tests/test_wizard.py checks no wizard box mentions backs, and test_build_cli.py that
the options are refused.

## 2026-10-31 to 11-01: eight sheets printed by a stale checkout

Eight laminated 3x3 proxy sheets, printed on the PC by `make-proxies` from a checkout that hadn't
been pulled in weeks. It printed the first 3x3 layout (2026-10-24): marks 3.5 mm from every edge,
10.5 mm legs, frame 203 x 290 mm. The Mac cut them as today's layout: 9 mm from the top and bottom,
6 mm legs, frame 203 x 279 mm. All eight were cut in the end, with `--reg-inset 3.5`, a
`--paper-at` measured per sheet, and `--reg-length 6` for the last three.

- **The scan took the bottom-left card's corner for the bottom-left L.** First thought: a sheet
  turned 0.2-0.45° on the mat brings that card's print onto the scan's bottom-left pass (the
  simulator agrees that it would). Built: run-ups that start both passes past the print, and a
  sensor survey that registers without the scan. Actual cause: the frame was 11 mm taller than
  the cutter assumed, so the pass started 11 mm above the real L, right beside the card.
- **Runs stopped as "the sheet lifts off the mat at its top-left corner".** First thought: lifting
  laminate, and later a wavy corner. Actual cause: the square sat 3.5 mm below the paper's edge
  instead of 9, so the blank-paper reading 3 mm above it landed on the pouch's dark edge band, and
  the placement took that band for the square and put the paper 7 mm too high. A sensor map of the
  corner (12 x 13 readings) showed the square right next to the paper's top edge.
- **The placement searched the wrong place.** Hand-laid sheets lay up to 10 mm apart on the mat
  from one to the next, and a `--paper-at` taken from the previous sheet was 5-9 mm off. The
  placement's search reaches 4.5 mm and, past that, latched onto the pouch's band or a card's art.
  Two short rows of readings (one across the left margin for the paper's edge, one down through
  the square) found each sheet in about a minute. A search that finds the paper by its edges when
  the square isn't near where it is expected would make this automatic (not built).
- **Bluetooth writes timed out**, on the first commands after connecting, three times in four
  connections, after a run had been interrupted mid-survey. Readings of the same sheet then
  disagreed by millimetres. A power-cycle and reload fixed both.
- **A sheet caught and came off the mat**, after I advised putting the paper's corner near the
  grid's corner, which left the pouch's top border off the tack. Laid with the laminate edge along
  the tacky edge, the next sheets stayed put.
- **The check after a correct scan failed** on "blank paper above the square", 2.25 mm from the
  paper's edge on that layout, and the survey it fell back to couldn't measure the square, whose
  near edges had the pouch's band 3.5 mm away. Worked around for these sheets, then removed: the
  layout is retired, and the freshness check keeps it from coming back. The survey still measures
  the square from its right and bottom edges, because today's 3x3 also has only 3.5 mm of paper
  left of the square.
- **The survey took 4.5 minutes to fail** on a corner whose paper read 221-255 everywhere. Now a
  search gives up after five readings with no paper, and paper above 235 beside a mark stops the
  run before the scan (no sheet that registered ever read more than 223 there).
- **One sheet's corner was too glossy to read** (paper 220+ around the top-right L): both the scan
  and the survey failed. Trimming the warped laminate off fixed it; it then cut first time.
- **One sheet's top row of cards came out slightly low.** Probably the old layout again: the scan
  measures the square's height from a pass starting 7 mm above it, which there began in the
  pouch's band. Not pursued, since the layout is retired.
- **One run stopped as "lifting" for a sheet lying 2.5 mm off**: its square's edge read past where
  a square with ink under its middle can end. The placement now searches around it instead.

The run-ups were built for the tilt that turned out not to be the cause, and were first tried on the
machine the same night, on Gisa's deck box (a 125 µm pouch): told a frame 7.5 mm larger both ways,
the scan registered first time and every sensor check through the stretched frame agreed. Its
first try had stopped with the sheet lifting during the scan (paper beside the square 135-141
before it, 197-224 after); a stickier mat held it.

Gisa's next cut, force 33, depth 7, 4 passes, worked out from 80 µm for its 125 µm pouch, cut the
paper and the top film and stopped in the bottom one: the extrapolation took a thick film to cut
like paper. A pass at force 38 then made the carriage sound like it skipped, and Jonas paused it.
**Raise depth, then passes, before force**: a skipped stepper loses its place on an open-loop
machine. Interrupting that paused run hung it: its return to the origin waited on the pause for
ever, behind cut commands already in the Cameo's buffer. It now gives up after a minute and says
to switch the Cameo off and on, which drops them; pressing pause would carry them out.

What changed for the class: `make-proxies` and `cut-proxies` compare this checkout and its engine
with GitHub before they run, and stop when either is behind (`freshness.py`, `--allow-stale`
overrides it); run.json records both versions and the printed marks, which `cut-proxies` checks
against its layout; every cut's session log records the versions that cut it.

## 2026-11-11: the wizard's cut handed on --svg as a string

The paper deck box's window cut (`cut-proxies --svg … --reg-inset 5 --preset paper …`) stopped
before reaching the Cameo, with `AttributeError: 'str' object has no attribute 'is_file'` in
`run_cut`. First thought, on the deck box's side: its change the evening before, which dropped `-p`
and `--layout` from its flags. Actual cause: feed974 split `cut` into the command and `cut_flow`, so
the wizard could call the flow, and the command forwarded `ctx.params`. Typer calls the command with
converted values (a `Path` for `--svg` and `--run`), while `ctx.params` keeps Click's raw ones, a
str. Every `--svg` cut failed. The cut's tests stub `run_cut` and none of them passed `--svg`, and
the wizard's tests stub `cut_flow`, so all of them stayed green.

The lesson: when a refactor changes how a command hands its options on, test it through the real
entry point with each kind of value it converts, a path among them. Two copies of the same input
that differ in type are a trap; hand on the one the function was given.

What changed: `cut` forwards its own arguments as Typer gave them, and `test_cutting.py` sends
`--svg` through the CLI and checks that `run_cut` gets a `Path`.

## 2026-11-11: a scan the firmware had to retry passed every check and miscut

The last of seven cuts of the Tatty DFC sheet (`output/cut/tatty-dfcs-and-staple-mdfcs.20261111-125454`)
came out right at the top-left and far out on the right. The scan answered "found", all nine
readings after it passed, and the cut went ahead.

Two things in its log set it apart from the six before it. The scan took 24 s against 11 s for the
others (one took 17 s): that is the firmware's retry, which recalibrates the light, searches again
from a third of a frame away, and still answers "found". And the readings after the scan test each
L with one point on each leg and accept any dark reading, where the square also gets blank paper on
all four sides. The paper ends 3.5 mm right of the top-right L, and the pouch's sealed border and
the mat beyond it read as dark as ink, so a corner registered out there reads 255 on both legs. The
likely mechanism, not yet measured on the sheet: on the retry, the top-right pass (it starts 4 mm
inside the leg and sweeps outward) missed the leg and fired on the paper's edge, and the pass up the
horizontal leg then ran past that leg's end. The firmware's only check on its fit is a turn under 5°.

The first question was how the checks let it through, and the answer was already in the code:
`sensing.py` records that on 2026-10-26 the top-right leg readings passed "only because everything
there read 255". The gap was noted and left open.

The lesson: a check proves only what it could have failed on. Dark at one point can't fail for a
frame registered onto the paper's edge, the pouch or a card's print, which are the misregistrations
that happen. Behind it is a larger pattern: every check so far tests the consequences of a fit the
firmware computes and won't show, and each failure has added another indirect test.

What changed: after the scan, every L leg now also has blank paper read 2.5 mm either side of it
(2.0 mm on the 3x3, whose marks lie 3.5 mm from the paper's edge), judged against the paper level the
square's checks use, so a leg must be a thin line with paper beside it; `held` still reads only
ink, since a cut groove beside a mark reads dark. A scan over 16 s (the retry; 11-12 s otherwise) is
logged as `slow_scan` with its duration and says so on the terminal, and the stricter check decides;
no stop for the duration alone. A test has everything round the top-right L read as ink after the
scan and the cut stop before the blade goes down. On the good test sheet the new points read paper
(96-113) and the legs 255 (`output/cut/stepC-scan-*`). The other fix on the table, registering from
our own readings, is `--register sensor` (see the debug-sensor entry above). The root, that the
firmware reports neither its sensor nor the marks it found, is being looked at as a firmware patch in
cameo-re.

## 2026-11-11: the firmware's debug sensor read, in the dark and in the wrong place

Looking for a flash patch turned up a command that needs none: `FPGRFCC1` opens the firmware's
debug set, whose `a2` reads the sensor once in 60 ms (cameo-re NOTES.md). Two of its first three
runs on a laminated test sheet read nonsense. The first read 0-4 everywhere. First thought: `a2`
reads another channel. Actual cause: TB63, which the placement had just used, switches the light
off when it ends, and TB61 only sets its level. The second read paper on the square and dark
everywhere at the top-right. Actual cause: the sensor sits 19.2 mm right of the blade, and TB63
moves the head by that before it reads, so no reading so far had shown it. With the light on and
the head shifted, all three marks read crisply (paper 550-615, ink 65-160). The left marks then
needed a move the cutting area doesn't clamp (`g9`), which travels 1.2% short across the carriage
and 0.7% along the feed: a fixed calibration that normal moves apply and `g9` skips, measured
after a power cycle.

The lesson: a command lifted out of the firmware's own routines comes without what its callers do
around it (here, switching the light on and moving the sensor over the spot). Read the callers
before the first try, and make that first try a row across a known feature: both mistakes showed
in one run each because every run read profiles, never single points.

What changed: the readings before the scan (the placement and its hunt, the flatness check) now
use `a2` through `cameo/reading.py`, and the scripts that worked were cameo-re's
`scripts/debug_sensor_sweeps.py` and `scripts/debug_sensor_g9.py` (logs: `output/cut/a2-test*.session.jsonl`).
The helper opens the set once per connection and does what the callers did around TB63: light on
(`a0`, `a1,120`) and off, the head 19.2 mm left of the point, `g9` at 1.0068 and 1.0118 times the
distance. The safety rule is in the code: `protocol.cmd` raises on any lowercase letter,
`protocol.debug` takes only `a0`, `a1,n`, `a2`, `a4` and `g9`, and a test sends a whole cut through a
fake machine and checks that nothing else lowercase left the driver. On other firmware than V1.04, or
when `a2` doesn't answer with a number, the run falls back to TB63 and says so on the terminal.
`sensing.py` judges both scales (`Tb63`, `A2`): on a2, ink is a reading under half the blank paper
read beside the mark, paper at least three quarters of it, and blank paper under half of the top
margin's reads as a lifted sheet. That last threshold is a guess from the TB63 behaviour (a mirroring
film took light away from the sensor); no a2 reading of a lifted or wavy sheet exists. The checks
after the scan are still TB63, which needs the paper beside the square on its own scale: they now read
the four paper points before the square's middle, and the "lifts" test reads one TB63 reading of the
top margin when it needs it. Measured on the test sheet (`output/cut/stepB-*.session.jsonl`): the
placement and flatness check took 5.5 s placed right and 7-8 s with the sheet 3 mm off, against 41 s on
TB63; a2 puts the square's bottom edge 0.3-0.4 mm higher than TB63 does (TB63 saturates at 255 over a
spot half on the ink, which makes the square look bigger), not yet checked against the scan.

A second step made the sensor register the sheet itself (`cut --register sensor`, off by default).
`survey.py`, which did this on TB63 only as a fallback after a failed scan, now takes a mode
(`survey.A2_MODE`: readings 0.5 mm apart, edges halved to under 0.2 mm, given up after eight readings
with no paper) and runs on the debug sensor: after the placement and flatness check every mark is
surveyed, the page fitted, the fit refused unless square and as wide and tall as printed, and the
marks read again through the fit (the square with paper on four sides, every leg with paper either
side). No TB123 runs, so no transform sits under the cut's moves; the fit is in the mat's own frame,
which the `g9` moves read in. On the test sheet, three runs and one from a start 3 mm off: 46
readings, 12.4 s for the survey and 30-32 s from connect to ready to cut (against 76 s for the scan
path, readings included), marks 203.01-203.02 x 279.45-279.46 mm apart against 203 x 279 printed,
turned 0.03°, the fit's origin repeating within 0.01 mm. The acceptance cut, the same evening on the
same test sheet: every gauge card came out with its margin within a fraction of a millimetre of
1.0 mm on all four sides, so the sensor's 19.2 mm is the offset in `M`'s terms and
`data/cut_offset.json` carries over. The top of the bottom-right card came out a little closer to
its frame, which fits the fit's height: 279.46 mm against 279.13 for the print, measured with `M`
over the cards' hairlines. A likely cause is backlash along the feed: the survey halves in on each
edge from both sides, where the hairline readings all came from one side. Approaching every reading
from the same side would test it. With that, the sensor's registration became the default
(`--register sensor`); `--register scan` keeps the Cameo's own scan as the fallback until more
sheets have cut through the new flow, and `--no-check` uses it too. The sensor
cannot reach left of 1.7 mm on the mat, so a sheet laid much further left than the test sheet's
3.6 mm stops with a plain message.

## 2026-11-10: the PC's engine clone fell behind again

`make-proxies` on the PC (WSL) stopped at the duplex PDF with `create_pdf: No such option
'--no_back_marks'`. First thought: pull the engine; that fixed the run. Actual cause: the same class
as 2026-10-31. The PC kept its own mtg-proxy clone with its own engine clone, pulled by hand and at
different times: mtg-proxy there already passed the new flag, its engine was from before the fork
added it, and the clone predated `freshness.py`, so nothing compared either with GitHub. Moving the
engine into the dotfiles was considered and dropped: it would swap one pair of drifting checkouts for
another.

What changed for the class: everything runs from the Mac. `--print` already sent sheets to the PC's
Epson queues over SSH, so the PC's clone only fed the Windows mirror (`mirror.py`, removed with it),
and the clone is deleted. A bare `mtg-proxy` is now a wizard through make, print and cut, so there is
one command to run, on one machine.
