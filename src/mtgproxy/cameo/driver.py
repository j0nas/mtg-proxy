"""Entry points: plan a job from an SVG, open a transport, cut, or probe the registration.

``cut`` can stop between the scan and the cut for a proof cut around a printed target (``proof``),
which the operator checks by eye before anything else is cut. ``probe`` is an experiment, not a cut: it scans the marks and asks the machine every query that
might report where it found them, before and after the scan. Run it twice with the sheet moved a
known distance; a reply that moves with the sheet is a readback we can check against tolerances.
"""

from __future__ import annotations

import math
import statistics
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from functools import partial, reduce
from pathlib import Path

from . import geometry, proof, protocol, sensing, survey
from .reading import DebugSensor, Unavailable, too_far_left
from .session import (
    CutError,
    Fit,
    Frame,
    Job,
    Progress,
    Session,
    SessionLog,
    check_bounds,
    far_corner,
    low_corner,
)
from .transport import BleTransport, RecordingTransport, Transport, TransportError, UsbTransport

FIRMWARE = b"CAMEO 5 ALPHA V1.04    \x03"
DRY_ANSWERS = {
    b"\x1b\x05": b"0\x03",  # ready
    b"FG": FIRMWARE,
    b"a2": b"  580\x03",  # the debug sensor: blank paper (the unlock, a0, a1 and a4 get no reply)
    b"TB123": b"    0\x03",  # marks found (a scan result is padded to five characters)
    b"TB60": b"    0\x03",  # the scan's light slot
    b"TB62": b"  120\x03",
    b"TB63": b"   40\x03",
}

# Queries that might report registration state; the probe logs each reply before and after a
# scan. On firmware V1.04 FQ5 changes with the scan (0 → -64 on a straight sheet) and [ / U report
# the cutting area's corners; the GP-GL O* outputs get no reply at all, so they are left out.
PROBE_QUERIES = ("FQ0", "FQ1", "FQ2", "FQ3", "FQ4", "FQ5", "FQ6", "FQ7", "FQ8", "FQ9", "[", "U", "TB71", "FA")


LOWEST = 1.0  # mm: no start above or left of this
BACKUP = 7.0  # mm the head backs up above the search row that caught the square, to measure it down
EDGE_CLEAR = 1.5  # mm inside the paper's top edge that measuring pass must start


def default_start(frame: Frame) -> tuple[float, float]:
    """Where the mark search starts, (top, left) mm from the origin: 2 mm below the square's top
    edge, or lower so the pass that measures the square starts EDGE_CLEAR inside the paper, and 6
    mm left of it, or as far left as LOWEST allows from the paper's edge, then moved with the paper
    (``Frame.on_mat``). (11, 1) on a 3x3 sheet (the square at 3.5-8.5 mm across, 9-14 mm down),
    (8.5, 1) on the 5 mm deck box, (11.5, 4) with its pouch on the tack and the paper 3 mm in both
    ways.

    Once a search row catches the square, the head backs up BACKUP above that row and measures the
    square's middle down from there (cameo-re NOTES.md, "Locating it"). On 2026-10-26 the deck box
    started 2 mm into its square, 7 mm below the paper's top edge: that pass began on the edge,
    which a laminated sheet's pouch shows as dark as ink, and every scan, TB123 twice and TB122,
    found the square and failed to measure it (reply -1). Starting 3.5 mm into the square, the pass
    starts 1.5 mm inside the paper.

    The machine finds the square by an area search: rows 3 mm apart from the start to 30 mm below
    it, each sweeping 30 mm to its right, for a dark run 3.5-9 mm long (firmware V1.04, cameo-re
    NOTES.md). It then measures the square down and across. Starting 2 mm into the square, the
    first row runs through it. The sweep has to cross the square's left edge from white paper:
    on plain A4 with the square 10 mm in (2026-10-24), starts 2-6 mm in from the left found it
    and starts at 11-13 mm, on or past the square, never did (reply 1). The square must print
    exactly 5 mm (the engine fork's cd4166a): at 6 mm the machine found it and then failed to
    measure it (reply -1) from every start.

    On laminated 3x3 sheets (2026-10-25) a start 2 mm above the square, near the paper's edge,
    took the firmware's second try (28 s) and registered off the top of the sheet, while a start
    2 mm into it found the marks first time twice (13-14 s) and then registered four sheets cut in
    a row."""
    top = max(frame.top + 2, min(BACKUP + EDGE_CLEAR, frame.top + proof.SQUARE - 1.5))
    return frame.on_mat(top, max(LOWEST, frame.inset - 6))


def plan(
    svg: Path,
    frame: Frame,
    blade: protocol.Blade,
    passes: int,
    bias: tuple[float, float],
    score_blade: protocol.Blade | None = None,
    pass_by_pass: bool = False,
) -> Job:
    """The job an SVG describes. Its scores (``geometry.SCORE`` strokes) are scored once with
    ``score_blade`` before anything is cut, or left out when it is None (a sheet scored already).
    The cuts go ``passes`` times: each closed loop's laps in a row, or with ``pass_by_pass`` every
    path once, then every path again. A score blade at least as heavy as the cut's in both force
    and depth is refused: its one pass would go as deep as a pass of the cut."""
    cuts, scores = geometry.load_kinds(svg)
    if score_blade is None:
        scores = []
    if not cuts and not scores:
        raise CutError(f"{svg} has no paths to cut")
    if scores and score_blade and score_blade.force >= blade.force and score_blade.depth >= blade.depth:
        raise CutError(
            f"the score blade (force {score_blade.force}, depth {score_blade.depth}) is no lighter than the "
            f"cut's (force {blade.force}, depth {blade.depth}): the scored folds would cut like the outline. "
            "Give --score-force or --score-depth below the cut's"
        )
    start = (frame.inset, frame.top)
    ordered = geometry.order(cuts, start=start)
    folds = geometry.order(scores, start=start)
    lines = geometry.passes(ordered, 1 if pass_by_pass else passes)
    job = Job(
        lines,
        frame,
        blade,
        bias,
        shapes=[*folds, *ordered],
        scores=geometry.passes(folds, 1),
        score_blade=score_blade if scores else None,
        repeat=passes if pass_by_pass else 1,
    )
    check_bounds(job)
    return job


def connected(log: SessionLog, firmware: str, t: Transport) -> None:
    """Tell the operator the Cameo answered and holds a mat."""
    how = {"ble": "Bluetooth", "usb": "USB"}.get(t.name.split()[0])
    if how is None:  # the dry run's stand-in, which run_cut has already named
        log.note(f"connected: {firmware} via {t.name}")
        return
    log.say(f"Connected over {how}, mat loaded", f"{firmware} via {t.name}")


def lying(turn: float) -> str:
    """How the sheet lies on the mat, for the operator: 'the sheet lies square', 'the sheet is turned 0.3°'."""
    return "the sheet lies square" if abs(turn) < 0.05 else f"the sheet is turned {abs(turn):.1f}°"


QUICK_SCAN_S = 4.0  # s a Bluetooth search lasts while a wait looks for the Cameo again and again


def open_transport(
    connection: str, ble_name: str, log: SessionLog, dry_run: bool, quick: bool = False
) -> Transport:
    """The link to the Cameo; ``quick`` searches Bluetooth for QUICK_SCAN_S, not 20 s, for a wait that
    tries again until it answers (cutting.wait_for_next_sheet)."""
    if dry_run:
        return RecordingTransport(log, DRY_ANSWERS)
    if connection == "usb":
        return UsbTransport(log)
    if quick:
        return BleTransport.connect(ble_name, log, timeout=QUICK_SCAN_S)
    return BleTransport.connect(ble_name, log)


@dataclass
class Result:
    firmware: str
    start: tuple[float, float]
    extent: tuple[float, float, float, float]


# The operator's answer to a round of proof cuts: (round, rescan offered, tick) → "y" cut, "r" rescan,
# anything else stops. While it waits for the answer it calls tick() about once a second, which reads
# the machine's status (``ask``) and raises a TransportError when the Cameo is gone.
Confirm = Callable[[int, bool, Callable[[], None]], str]


def cut(
    job: Job,
    t: Transport,
    log: SessionLog,
    starts: list[tuple[float, float]],
    confirm: Confirm | None = None,
    check: bool = False,
    proof_blade: protocol.Blade = proof.BLADE,
    on_target: Callable[[proof.Target], None] | None = None,
    register: str = "scan",
    progress: Progress | None = None,
) -> Result:
    """The whole job. Once anything moved the machine, it always ends back at the origin.

    With ``check``, the sensor finds the square before the scan and every reading and the scan's
    start follow where it lies (``check_placement``), reads blank paper beside each mark (does the
    sheet lie on the mat there? ``check_flat``) and every mark after the scan (does the print agree
    with the frame the scan made?). The scan is told a frame stretched by its run-ups, so that it
    walks to the far Ls over blank paper (``run_ups``). A scan that finds nothing, or a frame the
    print disagrees with, isn't tried again: the sensor finds the marks itself and the job is cut
    through what it found (``surveyed``). A sheet lifting off the mat stops the job as soon as the
    readings show it (``sensing.press_down``). With ``confirm``, each proof round traces the next of
    the frame's proof targets with ``proof_blade`` between the registration and the cut
    (``prove``), and nothing else is cut until the operator says so; ``on_target`` hears of each
    target as it is cut. With ``register="sensor"`` (and ``check``) no scan is sent: the sensor's own
    readings of every mark are fitted and checked (``sensor_registered``) and the cut goes through that
    fit, in the mat's own frame. A rescan returns to the origin and repeats a fresh run's start.
    ``progress`` follows how far the job's own cut gets (``session.Progress``), for a stop part way."""
    s = Session(t, log) if progress is None else Session(t, log, progress=progress)
    try:
        if check:
            job = replace(job, frame=replace(job.frame, run_up=run_ups(job.frame, job.shapes or job.lines)))
            if job.frame.run_up != (0.0, 0.0):
                log("run_up", down=job.frame.run_up[0], across=job.frame.run_up[1])
        targets: list[proof.Target] = []
        if confirm:  # the area must hold the targets' cuts too, which may reach past the job's own
            targets = proof_targets(job, log)
        extent, reach, low = reach_of(job, targets, check)
        proofs = min(proof.ROUNDS, len(targets))
        rounds = max(proofs, 1)
        for attempt in range(rounds):
            if attempt:
                s.finish()
                s.wait_ready(60)
            firmware = s.preflight()
            if attempt == 0:
                connected(log, firmware, t)
                log.say("Finding the marks")
            else:
                log.note(f"connected: {firmware} via {t.name}, mat loaded")
            if check and attempt == 0:
                slot = check_light_slot(s, log)
            s.prepare()
            try:
                if check and attempt == 0:
                    t_pre = time.monotonic()
                    try:
                        s.sensor = DebugSensor.open(s, firmware)
                    except Unavailable as e:
                        if register == "sensor":  # no fallback: the scan miscut once (2026-11-11)
                            raise CutError(
                                "This Cameo's fast sensor reading isn't available, and finding the marks with "
                                "the sensor needs it. Nothing was cut.\nThe Cameo's own scan can find them "
                                "instead: choose it from the menu, or rerun with --register scan.",
                                f"{e}; the sensor's own registration (--register sensor) reads a2",
                                sensor_missing=True,
                            ) from None
                        log.warn(
                            "The Cameo's fast sensor reading isn't available: the marks are checked with the "
                            "slow one, which takes minutes longer",
                            f"{e}: TB63",
                        )
                    placed = check_placement(s, job.frame, log)
                    starts = follow(starts, job.frame, placed)  # the square sits off: so does the sheet
                    job = replace(job, frame=placed)
                    # On the sensor's own registration nothing reads the flatness: the later TB63 checks
                    # (held, kept_place) ignore a2 levels, and a reading that comes back as no number
                    # stops the survey as it would stop here. Its pass along the top costs 4 s a sheet.
                    flat = (
                        sensing.Flatness((), None, sensing.A2_SCALE)
                        if register == "sensor"
                        else check_flat(s, job.frame, log)
                    )
                    log("prescan", seconds=round(time.monotonic() - t_pre, 2), sensor=bool(s.sensor))
            except CutError:
                lights_back(s, slot)  # the next job's scan, checked or not, gets its light
                raise
            if check:  # the readings leave the light wherever they put it: back to the scan's level
                lights_back(s, slot)
            job = replace(job, frame=replace(job.frame, fit=None))  # each round registers afresh
            extent, reach, low = reach_of(job, targets, check)
            where: survey.Where | None = None  # where the survey looks first, when it must
            start = starts[0]
            scanned = False  # the scan found marks, and installed its frame
            by_sensor = check and register == "sensor"
            try:
                if by_sensor:
                    job = sensor_registered(s, job, log, slot)
                    extent, reach, low = reach_of(job, targets, False)
                    s.setup(job.blade, job.frame, low)
                else:
                    start = s.register(job.frame, starts)
                    scanned = True
            except CutError as e:
                if by_sensor:
                    raise
                if not check:
                    raise
                log.warn(
                    "The Cameo's scan didn't find the marks: finding them with the sensor instead",
                    "; ".join(filter(None, (str(e).replace("\n", " "), e.detail))),
                )
                where = partial(_on_mat, job.frame)
            if where is None and not by_sensor:
                if low != (0.0, 0.0) and attempt == 0:
                    log.note(
                        f"cut reaches {max(0.0, -reach[1]):.2f} mm above / {max(0.0, -reach[0]):.2f} mm left "
                        f"of the top-left mark: cutting area widened to {low[0]:g}, {low[1]:g} mm"
                    )
                s.setup(job.blade, job.frame, low)
            if check and where is None and not by_sensor:
                seen: dict[tuple[str, str], int | None] = {}
                failed = check_marks(s, job.frame, log, flat, seen=seen)
                s.send(protocol.select_light(slot))  # for the rescan, or the next sheet's scan
                if failed:
                    beside = {what: level for (mark, what), level in seen.items() if mark == "top-left"}
                    reference = (
                        flat.reference if flat.scale is sensing.TB63 else top_margin(s, job.frame, log)
                    )
                    if sensing.lifts_by_square(beside, reference):
                        sides = ("to its left", "to its right", "above it", "below it")
                        *each, last = (
                            f"{beside.get(w)} {at}"
                            for w, at in zip(sensing.BESIDE_SQUARE, sides, strict=True)
                        )
                        raise sensing.press_down(
                            ["top-left"],
                            f"blank paper beside the square reads {', '.join(each)} and {last}, against "
                            f"{reference} in the middle of the top margin; " + "; ".join(failed),
                        )
                    log.warn(
                        "The marks don't read where the Cameo's scan put them: finding them with the sensor instead",
                        "; ".join(failed),
                    )
                    where = job.frame.machine
                else:
                    log.say(
                        "Marks checked",
                        f"every mark reads where the scan put it ({len(sensing.checks(job.frame))} readings)",
                    )
            if where is not None:
                job = surveyed(s, job, log, flat, slot, where, through_scan=scanned)
                extent, reach, low = reach_of(job, targets, False)
                s.setup(job.blade, job.frame, low)
            if confirm is None:
                break
            done = attempt + 1  # proof rounds cut
            rescan = attempt + 1 < rounds and done < proofs
            target = targets[done - 1]
            end = target.cuts()[-1].points[-1]  # where the proof cut leaves the blade
            verify = partial(held, s, job.frame, log, flat, slot, end) if check else None
            if prove(s, job, log, confirm, target, done, rescan, verify, low, proof_blade, on_target):
                break
        # No reading after the job's own cut: by then there is nothing left to guard. Until
        # 2026-10-28 every checked job read five marks' ink once it was cut (about 27 s); in the 13
        # cuts in output/cut it never failed, and a further pass rescans the marks before it cuts
        # (cli's "one more pass").
        between = None
        if check and job.scores:
            between = partial(kept_place, s, job.frame, log, flat, slot, job.scores[-1].points[-1])
        s.cut_job(job, low, between)
        return Result(firmware, start, extent)
    finally:
        wrap_up(s, t, log)


def _on_mat(frame: Frame, x: float, y: float) -> tuple[float, float]:
    return frame.on_mat(y, x)


def reach_of(
    job: Job, targets: list[proof.Target], check: bool
) -> tuple[tuple[float, float, float, float], tuple[float, float, float, float], tuple[float, float]]:
    """The job's commanded extent, the reach its cutting area must hold (the proof targets' cuts
    and, with ``check``, the paper points the check reads beside the marks), and that area's near
    corner (``low_corner``), all in the job's frame as it stands."""
    extent = reach = check_bounds(job)
    if targets:
        reach = check_bounds(replace(job, lines=[*job.lines, *(tg.outline() for tg in targets)]))
    if check:
        points = [sensing.registered(job.frame, c) for c in sensing.checks(job.frame)]
        reach = (min(reach[0], *(x for _, x in points)), min(reach[1], *(y for y, _ in points)), *reach[2:])
    return extent, reach, low_corner(reach)


# The firmware's run-ups to the far Ls (cameo-re NOTES.md, "The three-mark sequence"): each starts
# RUN_UP short of its L's corner line, half a leg in, and walks to the first dark run. On a 3x3
# sheet both start beside a card: the bottom-left one 2.0 mm left of the bottom-left card's print,
# the top-right one 2.6 mm above the top-right card's (mtg-proxy simulate), which a sheet turned
# 0.2-0.45° brings onto the pass (the simulator, tilting the page; not yet seen on the machine).
RUN_UP = 10.0
PRINT_NEAR = 5.0  # mm from a run-up's line within which print counts as beside it, turned or not
PRINT_CLEAR = 1.75  # mm past an outline a run-up starts: the engine's 0.7 mm bleed, and the spot
RUN_UP_KEEP = 2.0  # mm of blank paper a run-up keeps before its leg


def run_ups(frame: Frame, shapes: list[geometry.Polyline]) -> tuple[float, float]:
    """(down, across) mm to stretch the frame the scan is told by, so that each run-up starts
    PRINT_CLEAR past every outline (and proof target) within PRINT_NEAR of its line, keeping
    RUN_UP_KEEP of blank paper before its leg. The scan scales every later coordinate by the told
    size over the measured one, and ``Frame.machine`` stretches them back; the firmware checks only
    the frame's turn against the told size (within tan 5°, cameo-re NOTES.md), not its stretch.
    3x3: (5.5, 6) mm, so both run-ups start below and right of the cards' print."""
    half = proof.crossing(frame)
    t = frame.thickness / 2
    boxes = [s.bbox() for s in shapes]
    boxes += [
        (tg.x - tg.size / 2, tg.y - tg.size / 2, tg.x + tg.size / 2, tg.y + tg.size / 2)
        for tg in frame.targets
    ]
    most = RUN_UP - t - RUN_UP_KEEP

    def stretch(ends: list[float], start: float) -> float:
        need = max((e + PRINT_CLEAR - start for e in ends), default=0.0)
        return math.ceil(min(max(need, 0.0), most) * 20 - 1e-9) / 20

    # Bottom-left: down the line x = inset + half, from RUN_UP above the corner line to the leg.
    x, y0, leg = frame.inset + half, frame.top + frame.height - RUN_UP, frame.top + frame.height - t
    down = stretch(
        [
            b[3]
            for b in boxes
            if b[0] - PRINT_NEAR <= x <= b[2] + PRINT_NEAR and b[1] < leg and b[3] + PRINT_CLEAR > y0
        ],
        y0,
    )
    # Top-right: across the line y = top + half, from RUN_UP short of the corner line to the leg.
    y, x0, leg = frame.top + half, frame.inset + frame.width - RUN_UP, frame.inset + frame.width - t
    across = stretch(
        [
            b[2]
            for b in boxes
            if b[1] - PRINT_NEAR <= y <= b[3] + PRINT_NEAR and b[0] < leg and b[2] + PRINT_CLEAR > x0
        ],
        x0,
    )
    return down, across


def surveyed(
    s: Session,
    job: Job,
    log: SessionLog,
    flat: sensing.Flatness,
    slot: int,
    where: survey.Where,
    through_scan: bool = False,
) -> Job:
    """The job with its frame fitted to the marks the sensor finds (``survey``), starting where
    ``where`` puts each: after a scan that found nothing, on the loaded mat; after one the check
    disagreed with, through the frame the scan left (``through_scan``: the fit's shape is judged
    loosely, that frame's own distortion unknown). The cutting area first opens to the whole page
    there, so no reading is held back at its edge."""
    f = job.frame
    corners = [where(x, y) for x in (0, f.page_w) for y in (0, f.page_h)]
    s.send(
        *protocol.cutting_area(
            max(y for y, _ in corners) + 2,
            max(x for _, x in corners) + 2,
            min(0.0, min(y for y, _ in corners) - 1),
            min(0.0, min(x for _, x in corners) - 1),
        )
    )
    t0 = time.monotonic()
    n = [0]

    def read(y: float, x: float) -> int | None:
        n[0] += 1
        return s.sense(y, x, SENSE_SLOT)[0]

    try:
        limits = survey.THROUGH_SCAN if through_scan else survey.TB63_LIMITS
        fit = survey.survey(f, read, where, log, flat.paper_at, limits)
    finally:
        s.send(protocol.select_light(slot))
    turn = fit.turn()
    way = "clockwise" if turn > 0 else "anticlockwise"
    log.say(
        f"Marks found with the sensor; {lying(turn)}",
        f"the sensor found every mark ({n[0]} readings, {time.monotonic() - t0:.0f} s), the sheet turned "
        f"{abs(turn):.2f}° {way}: cutting through where it found them",
    )
    return replace(job, frame=replace(f, fit=fit))


def sensor_registered(s: Session, job: Job, log: SessionLog, slot: int) -> Job:
    """Register the sheet from the sensor's own a2 readings instead of the scan (``--register sensor``):
    survey every mark in the mat's own frame (``survey.survey`` in ``survey.A2_MODE``), fit the page to
    them (refused unless the fit is square and the marks as far apart as printed), then measure every
    mark again at two other places along it, where the fit puts it there (``check_a2``), and refuse the
    fit where one isn't there. The job then goes through the fit: no TB123 runs, so
    no transform is installed under the cut's moves, and the fit's coordinates are the plain mat frame
    that ``reading.DebugSensor`` reads in (``Frame.machine``'s fit branch, with the cut offset
    ``job.bias`` added, as the scan path adds it: data/cut_offset.json was measured against TB123's
    frame, so the acceptance cut against the test sheet's printed gauges decides whether it carries
    over, and ``reading.SENSOR_RIGHT`` too). Raises a CutError, nothing cut, on anything unlike the
    print. A sheet laid so far left that the sensor can't reach the paper left of its square and its
    bottom-left L stops before the survey, saying so: until 2026-12-14 those readings came back unknown
    and the stop said it couldn't find the square."""
    sensor = s.sensor
    assert sensor is not None
    f = job.frame
    where = partial(_on_mat, f)
    for px, py in (
        (f.inset - survey.PLATEAU, f.top + proof.SQUARE / 2),
        (f.inset - survey.OWN_SIDE, f.top + f.height),
    ):
        _, mx = where(px, py)
        if not sensor.reaches(mx):
            raise too_far_left(mx)

    def read(y: float, x: float) -> int | None:
        if not sensor.reaches(x):  # a search's far end, past the head's reach: unknown
            raise survey.OutOfReach
        return sensor.sense(y, x)[0]

    t0 = time.monotonic()
    sensor.on()
    reads0 = sensor.reads
    try:
        fit = survey.survey(f, read, where, log, mode=survey.A2_MODE)
        found = replace(f, fit=fit)
        t1 = time.monotonic()
        width = math.hypot(*fit.across) * f.width
        height = math.hypot(*fit.down) * f.height
        log(
            "sensor_fit",
            width=round(width, 3),
            height=round(height, 3),
            turn=round(fit.turn(), 3),
            origin=[round(v, 3) for v in fit.origin],
            printed=[f.width, f.height],
            readings=sensor.reads - reads0,
            seconds=round(t1 - t0, 2),
        )
        found_them = (
            f"the sensor found every mark ({sensor.reads - reads0} readings, {t1 - t0:.1f} s): {width:.2f} x "
            f"{height:.2f} mm apart against {f.width:g} x {f.height:g} printed, the sheet turned {fit.turn():.2f}°"
        )
        log.note(found_them)
        reads1 = sensor.reads
        checked = check_a2(s, found, log)
        failed = checked.refused
        log(
            "sensor_check",
            readings=sensor.reads - reads0,
            checked=sensor.reads - reads1,
            failed=[str(r) for r in failed],
            seconds=round(time.monotonic() - t1, 2),
        )
    finally:
        lights_back(s, slot)
    if failed:
        raise refused(failed, found_them)
    first, fit = fit, refined(f, fit, checked.offs)
    moved = max(math.dist(fit.at(*p), first.at(*p)) for p in corners_of(f))
    log(
        "sensor_refit",
        width=round(math.hypot(*fit.across) * f.width, 3),
        height=round(math.hypot(*fit.down) * f.height, 3),
        turn=round(fit.turn(), 3),
        origin=[round(v, 3) for v in fit.origin],
        across=[round(v, 6) for v in fit.across],
        down=[round(v, 6) for v in fit.down],
        moved=round(moved, 3),
    )
    flaw = survey.judge(fit, limits=survey.A2_LIMITS)
    if flaw:
        raise CutError(
            "The marks the sensor measured don't line up, so it misread one. Nothing was cut.\n"
            "Check the marks printed cleanly, then reload and try again.",
            f"{found_them}; measured again, the marks don't fit together: {flaw}",
        )
    log.say(
        f"Marks found and checked; {lying(fit.turn())}",
        f"{found_them}; every mark measures again where the fit puts it, at two more places along it "
        f"({sensor.reads - reads1} readings), and the fit goes through the middle of each mark's three "
        f"measures (it moved {moved:.2f} mm at most)",
    )
    return replace(job, frame=replace(f, fit=fit))


def corners_of(f: Frame) -> list[tuple[float, float]]:
    """The three mark corners, page mm: top-left, top-right, bottom-left."""
    return [(f.inset, f.top), (f.inset + f.width, f.top), (f.inset, f.top + f.height)]


@dataclass(frozen=True)
class Refusal:
    """One reason ``check_a2`` refuses a fit: ``mark``'s ``what``, and ``kind``: "off" (it measures away
    from where the fit puts it, or doesn't measure), "unsure" (an L's legs measure unlike each other),
    "runs on" (a line runs on past a leg's end), or "no reading" (a reading there came back as no
    number)."""

    mark: str
    what: str
    kind: str
    why: str

    def __str__(self) -> str:
        return f"{self.mark}, {self.what}: {self.why}"


def refused(failed: list[Refusal], found_them: str) -> CutError:
    """The stop for a fit ``check_a2`` refused, headed by what went wrong: no reading, a mark a second look
    didn't find where the first put it, an L whose legs don't measure alike, or a line running on past a
    leg's end."""
    detail = f"{found_them}; then " + "; ".join(map(str, failed))

    def names(kind: str) -> list[str]:
        return list(dict.fromkeys(r.mark for r in failed if r.kind == kind))

    if names("no reading"):
        return sensing.no_reading(names("no reading"), detail)
    off = " and ".join(sensing.mark_name(m) for m in names("off"))
    if off:
        return CutError(
            f"The sensor found every mark, but a second look didn't find {off} where the first put it. "
            "Nothing was cut.\nCheck it printed cleanly, with nothing printed or smudged beside it, then "
            "reload and try again.",
            detail,
        )
    unsure = " and ".join(sensing.mark_name(m) for m in names("unsure"))
    if unsure:
        return CutError(
            f"The sensor found every mark, but couldn't measure {unsure} cleanly: glare or a streak lies "
            "along it. Nothing was cut.\nReload the sheet, which moves the glare, and try again.",
            detail,
        )
    ends = " and ".join(sensing.mark_name(m) for m in names("runs on"))
    return CutError(
        f"The sensor found every mark, but a line runs on past the end of {ends}: the paper's edge or the "
        "pouch's border, taken for a leg. Nothing was cut.\nCheck the sheet lies straight on the mat, "
        "then reload and try again.",
        detail,
    )


def proof_targets(job: Job, log: SessionLog) -> list[proof.Target]:
    """The frame's proof targets the rounds can take, in order: one whose cut would touch the job is
    left out, and said so. With none left the job stops before the machine moves."""
    sheet = job.frame.targets
    kept, touching = proof.clear_of(sheet, job.shapes or job.lines)
    of = max((tg.number for tg in sheet), default=0)
    for tg in touching:
        log.say(f"Proof target {tg.number} is skipped: its cut would touch the cards", tg.name(of))
    if not kept:
        why = "each would touch the cards" if sheet else "the sheet has none"
        raise CutError(f"No proof target to cut: {why}. Nothing was cut.\nRerun without --proof.")
    return kept


def held(
    s: Session,
    frame: Frame,
    log: SessionLog,
    flat: sensing.Flatness,
    slot: int,
    near: tuple[float, float] | None = None,
) -> list[str]:
    """After the blade has cut: are the legs of the L nearest ``near`` (page mm, where the blade
    stopped) still ink where the frame puts them? What failed, one line each. Only ink: a cut groove
    beside a mark reads dark, so it can fake ink but never paper, and a frame that slipped reads
    paper on a leg's centre line.

    On 2026-10-26 a second pass on the Aminatou box (force 30, speed 10, depth 8, the depth changed
    from 6) cut 2.5 mm left of the first everywhere, after every reading before it had agreed with
    the marks: the carriage slipped once, before or at its first cut, and the whole outline moved
    with it. A slip moves the whole frame, so one vertical leg sees it in x and one horizontal leg in
    y, to half a millimetre; until 2026-10-28 this read the square and both Ls (five ink readings,
    about 28 s), and after the 5 proof cuts and 7 scorings in output/cut it never failed. The
    square's middle sees only a slip of 2.5 mm or more, and the far L the same slip again."""
    failed = check_marks(s, frame, log, flat, checks=sensing.legs(frame, near))
    s.send(protocol.select_light(slot))
    return failed


def kept_place(
    s: Session,
    frame: Frame,
    log: SessionLog,
    flat: sensing.Flatness,
    slot: int,
    near: tuple[float, float] | None = None,
) -> None:
    """Between a job's scores and its cuts: the marks' ink still where the frame puts it (``held``,
    the L nearest ``near``, where the scores ended), or nothing more is cut. The blade changes
    depth there (the score's to the cut's), and on 2026-10-26 the one run that changed depth
    mid-session cut 2.5 mm off."""
    lost = held(s, frame, log, flat, slot, near)
    if lost:
        raise CutError(
            "The Cameo lost its place changing from the scoring blade to the cutting blade: the folds are "
            "scored, nothing else was cut.",
            f"after the scores the marks no longer read where the registration put them: {'; '.join(lost)}",
        )
    log.say("Marks still in place after the scoring", "the marks still read where the registration put them")


def check_light_slot(s: Session, log: SessionLog) -> int:
    """The slot the scan takes its light from; refuses to read the marks when it is the one TB63
    overwrites. Sets the light to that slot's level, undoing a reading an earlier job left."""
    slot = protocol.number(s.query(protocol.cmd(protocol.LIGHT_SLOT)))
    log("light", selected=slot, slot=SENSE_SLOT)
    if slot is None or slot == SENSE_SLOT:
        raise CutError(
            "The Cameo's scan light is set up wrong for reading the marks. Nothing was cut.\n"
            "Switch the Cameo off and on, then try again.",
            f"the scan's light slot reads {slot!r}: reading the marks would overwrite it",
        )
    s.send(protocol.select_light(slot))
    return slot


def lights_back(s: Session, slot: int) -> None:
    """After the readings before the scan: the debug sensor's light off, and the scan's own level
    selected, which TB123 starts from as it finds it."""
    if s.sensor:
        s.sensor.off()
    s.send(protocol.select_light(slot))


def palest(sc: sensing.Scale, levels: list[int]) -> int | None:
    """The reading that reads most like paper, None without any."""
    return reduce(sc.paler, levels) if levels else None


def scale_of(s: Session) -> sensing.Scale:
    """How the readings before the scan read: the debug sensor's a2 when it is open, else TB63."""
    return sensing.A2_SCALE if s.sensor else sensing.TB63


def read_loaded(s: Session, frame: Frame, pt: sensing.Point | sensing.Check) -> tuple[int | None, str | None]:
    """A reading before the scan, at page point ``pt`` moved onto the loaded mat (``Frame.on_mat``):
    the debug sensor's a2 when it is open (``reading``), else TB63. Every reading before the scan
    goes through here; after it, ``sensing.registered`` and TB63."""
    y, x = frame.on_mat(pt.y, pt.x)
    if s.sensor:
        return s.sensor.sense(y, x)
    return s.sense(y, x, SENSE_SLOT)


def moved(frame: Frame, off: tuple[float, float]) -> Frame:
    """``frame`` with the paper ``off`` (right, down) mm further on the mat."""
    right, down = frame.paper_at
    return replace(frame, paper_at=(round(right + off[0], 2), round(down + off[1], 2)))


def follow(starts: list[tuple[float, float]], before: Frame, after: Frame) -> list[tuple[float, float]]:
    """The scan starts (top, left) moved as the paper moved from ``before`` to ``after``."""
    dx = after.paper_at[0] - before.paper_at[0]
    dy = after.paper_at[1] - before.paper_at[1]
    return starts if (dx, dy) == (0, 0) else [(top + dy, left + dx) for top, left in starts]


def check_placement(s: Session, frame: Frame, log: SessionLog) -> Frame:
    """Before the scan: where is the square? Its middle where the frame expects it, then blank paper
    right of it (``sensing.beside``), which the readings near the square are judged against
    (``sensing.thresholds``). Ink there, or dim ink DIM_INK above that paper, there or NUDGE either
    side, and the square's right and bottom edges say where it lies (``locate``); no ink, and the
    head hunts for it (``hunt``). Either way every later reading and the scan's start follow it
    there, in the frame this returns, and only the session log says how far it moved: a sheet lies a
    few millimetres from where it was laid every time, laid against the mat's edge, laminated and fed
    in, and that is no news to the operator. Found nowhere, a landscape sheet is read once more where
    the square lies when the sheet is loaded portrait, as it leaves the printer (``sensing.turned``):
    ink there says so. Either way nothing is scanned. On the debug sensor (a2) the middle is ink when
    it stands A2_CONTRAST under the paper read beside it, whatever either reads (``sensing.A2``), and so
    is the square read where a sheet loaded portrait has it, against paper read beside it there: until
    2026-12-14 ink was under half that paper, so glare over the square (335 beside paper clipped at 616)
    hid it, and the portrait check took its paper from the other corner.

    Until 2026-10-28 a middle that read ink passed the frame unmoved, and so did a sheet up to 2.5
    mm off: the readings after it and the scan then assumed the frame. On 2026-10-28 two Betor runs
    stopped before the scan with 255 inside the bottom-left L, its own leg with the sheet 3 mm right;
    on 2026-10-26 and 27 three deck boxes 1.5-2.3 mm right of the frame had their scans start on the
    pouch's dark band past the paper's edge, and miss, 43 s each, until the square was measured.

    On 2026-10-26 a laminated deck box went on the mat as it came out of the printer, its square
    top-right. The millimetres in the stop are where the head read, on the mat."""
    sc = scale_of(s)
    c = sensing.placement(frame)
    level, reply = read_loaded(s, frame, c)
    log("placement", x=c.x, y=c.y, level=level, reply=reply)
    side = sensing.beside(frame)
    paper, reply = read_loaded(s, frame, side)
    log("placement paper", x=side.x, y=side.y, level=paper, reply=reply)
    local = paper if sc.blank(paper) else None
    ink = level if c.reads(level, local, sc) is True else None
    if ink is None and sc is sensing.A2_SCALE and level is not None:
        # A glare patch over the square that ends short of BESIDE leaves the paper there dimmer than the
        # square's lifted ink: the paper just past the square's right edge, on the patch, instead.
        near = sensing.beside_near(frame)
        near_paper, reply = read_loaded(s, frame, near)
        log("placement paper", x=near.x, y=near.y, level=near_paper, reply=reply, near=True)
        if c.reads(level, near_paper, sc) is True:
            ink, paper, local = level, near_paper, near_paper
    # Single readings inside the square swing (238-255 on the deck box's sheet): a dim one gets a
    # second try either side. A middle that reads like the paper beside it is off the square, and
    # a try at its edge would pass a sheet lying 2.5 mm off (2026-10-26): that one is looked for.
    dim = ink is None and sc.dim(level, local)
    for k in (-1, 1) if dim else ():
        nl, reply = read_loaded(s, frame, c.nudged(k * sensing.NUDGE))
        log("placement", x=c.x + k * sensing.NUDGE, y=c.y, level=nl, reply=reply)
        if c.reads(nl, local, sc) is True:
            ink = nl
            break
    if ink is not None:
        found = locate(s, frame, log, ink, paper)
        if found is None:  # its edge lies past where the square can end from its middle: look round it
            found = hunt(s, frame, log, local)
        elif max(abs(found[0]), abs(found[1])) < MEASURE_MOVE:
            found = (0.0, 0.0)
    else:
        # The middle missed the square, so it may be the paper, and the point right of it the square's
        # own dim ink (238-249 passes as blank) when the sheet lies 3.5 mm or more right: the paler.
        found = hunt(s, frame, log, palest(sc, [v for v in (level, paper) if sc.blank(v)]))
    if found is None:
        t = sensing.turned(frame)
        if t is not None:
            t_level, t_reply = read_loaded(s, frame, t)
            log("placement_turned", x=t.x, y=t.y, level=t_level, reply=t_reply)
            near = None
            if sc is sensing.A2_SCALE:  # against paper read beside it there, as the square's own
                tb = sensing.turned_beside(t)
                near, tb_reply = read_loaded(s, frame, tb)
                log("placement_turned", x=tb.x, y=tb.y, level=near, reply=tb_reply, beside=True)
            if t.reads(t_level, near, sc) is True:
                raise CutError(
                    "The sheet lies portrait, as it comes out of the printer. Nothing was cut.\n"
                    "Turn it a quarter turn anticlockwise so the square is top-left, reload and try again."
                )
        my, mx = frame.on_mat(c.y, c.x)
        raise CutError(
            "Couldn't find the sheet's top-left square on the mat. Nothing was cut.\n"
            f"Put the paper's top-left corner {frame.placed()} corner, reload and try again.",
            f"no square at {my:g} mm down, {mx:g} mm in on the mat, where it should be, nor within "
            f"{HUNT_RANGE[1]:g} mm of it any way",
        )
    there = frame if found == (0.0, 0.0) else moved(frame, found)
    log("located", dx=found[0], dy=found[1], paper_at=there.paper_at)
    log.note(
        f"square found {_off(found[0], 'right', 'left')} and {_off(found[1], 'down', 'up')} of where it "
        f"should be: the paper's corner is {there.placed()}"
    )
    return there


def _off(d: float, plus: str, minus: str) -> str:
    return f"{abs(d):g} mm {plus if d >= 0 else minus}"


HUNT_STEP = 3.0  # mm between the hunt's readings: under the square's 5 mm, so one lands on it
# mm the square's middle may lie from where the frame expects it, either way. The frame now
# expects the sheet where the cut logs found such sheets lying (cutting.PAPER_AT, for 3x3 sheets and
# deck boxes alike), and Jonas lays one within about 3 mm of that, any way. A grid over it finds any
# square whose middle lies within HUNT_STEP / 2 + 1 mm past either end. Until 2026-10-28 it ran 3
# mm up and left to 6 mm down and right, for a frame that expected a pouch's paper 3 mm in, where
# every deck box lay further right.
HUNT_RANGE = (-4.5, 4.5)
BESIDE_HIT = 0.75  # mm past the right edge of any square holding a hunt's ink reading


def hunt(s: Session, frame: Frame, log: SessionLog, paper: int | None) -> tuple[float, float] | None:
    """Where the square sits from where the frame expects it, (right, down) mm, or None: readings on
    a HUNT_STEP grid over HUNT_RANGE, nearest the expected middle first, until one reads ink; from
    there ``measure`` halves its way to the square's top and left edges. An ink reading that isn't
    the square (the pouch's dark band past the paper's edge) has no paper within a square's width
    above or left of it, so it measures as nothing and the hunt goes on. ``paper`` is blank paper's
    level near the square; without it the lowest reading so far stands in (TB63 only).

    Before measuring, one reading BESIDE_HIT past the right edge of any square that could hold the
    hit: blank paper there, or the hit isn't the square. Dark there, it is the pouch's band along
    the paper's top edge or paper lifting off the mat, and nine to eleven readings are saved: on
    2026-10-28 a lifting Betor sheet measured ten such hits and hunted for 7 minutes. On the debug sensor
    that reading is taken past every reading, and a reading is a hit only where it stands A2_CONTRAST
    under it, or under the paper just past the square's right edge when the hit lies right of its middle
    (``sensing.BESIDE_NEAR``: a glare patch over the square that ends short of the other), then measured
    against it: nothing read elsewhere is its paper. A grid point past the sensor's reach is skipped.

    It replaced rows of readings a millimetre apart, 64 of them at about 4 s each, which took over
    four minutes on 2026-10-26 for a sheet lying 3 mm right: the grid finds a square that far off
    in a few readings, and measuring it takes nine."""
    sc = scale_of(s)
    c = sensing.placement(frame)
    lo, hi = HUNT_RANGE
    steps = [round(lo + i * HUNT_STEP, 4) for i in range(round((hi - lo) / HUNT_STEP) + 1)]
    grid = sorted(
        ((dx, dy) for dx in steps for dy in steps if (dx, dy) != (0.0, 0.0)),
        key=lambda d: (math.hypot(*d), d[1], d[0]),
    )
    seen: list[int] = []  # TB63: the readings so far, the palest standing in for ``paper``
    for dx, dy in grid:
        pt = replace(c, x=c.x + dx, y=c.y + dy)
        if not reaches(s, frame, pt):
            continue
        level, reply = read_loaded(s, frame, pt)
        log("hunt", x=pt.x, y=pt.y, dx=dx, dy=dy, level=level, reply=reply)
        if level is None:
            continue
        side = replace(pt, x=pt.x + proof.SQUARE + BESIDE_HIT)
        if sc is sensing.A2_SCALE:  # every reading against the paper past the square it may lie in
            base = None
            for past in (side, replace(pt, x=pt.x + sensing.BESIDE_NEAR)):
                beside, reply = read_loaded(s, frame, past)
                log("hunt", x=past.x, y=past.y, dx=dx, dy=dy, level=beside, reply=reply, beside=True)
                if c.reads(level, beside, sc) is True:
                    base = beside
                    break
            if base is None:
                continue
        else:
            base = paper if paper is not None else palest(sc, seen)
            seen.append(level)
            if c.reads(level, base, sc) is not True:
                continue
            beside, reply = read_loaded(s, frame, side)
            log("hunt", x=side.x, y=side.y, dx=dx, dy=dy, level=beside, reply=reply, beside=True)
            if beside is not None and sc.inkward(
                beside, (level + (sc.nominal_paper if base is None else base)) / 2
            ):
                continue
        right, down = frame.paper_at
        there = replace(frame, paper_at=(right + dx, down + dy))  # its middle on the ink just read
        off = measure(s, there, log, base)
        if off is not None:
            return round(dx + off[0], 2), round(dy + off[1], 2)
    return None


def reaches(s: Session, frame: Frame, pt: sensing.Check) -> bool:
    """The debug sensor can be put over page point ``pt`` on the loaded mat (TB63 always can): a search
    that runs past the head's reach leaves those places out, where a reading ``read_loaded`` is asked
    for there stops the run (``reading.too_far_left``)."""
    if s.sensor is None:
        return True
    _, x = frame.on_mat(pt.y, pt.x)
    return s.sensor.reaches(x)


EDGE_HALVINGS = 5  # the square's 5 mm halved five times: each edge to 0.16 mm
MEASURE_MOVE = 0.25  # mm: a measured square closer than this to the frame's leaves the frame be


def measure(s: Session, frame: Frame, log: SessionLog, paper: int | None) -> tuple[float, float] | None:
    """Where the square sits from where the frame expects it, (right, down) mm, from its top and left
    edges, for a hunt's hit. Ink under the frame's square middle (``sensing.placement``) puts each
    edge within the square's width above or left of it, with blank paper beyond: halving that span
    EDGE_HALVINGS times pins the edge, a reading counting as ink when it is nearer the middle's level
    than ``paper``'s. Eleven readings, about 45 s. None when the middle isn't ink against the paper,
    or an edge's readings never reach paper (no edge in that span: the pouch's dark band past the
    paper's edge reads so, which is why a hit is measured from this side and not ``locate``'s)."""
    sc = scale_of(s)
    c = sensing.placement(frame)
    ink, reply = read_loaded(s, frame, c)
    log("measure", edge="middle", x=c.x, y=c.y, level=ink, reply=reply)
    if ink is None or c.reads(ink, paper, sc) is not True:
        return None
    base = paper if paper is not None else sc.nominal_paper
    assert base is not None  # on a2 ``reads`` wants the paper
    cut = (ink + base) / 2

    def edge(axis: str) -> float | None:
        lo, hi = -proof.SQUARE, 0.0  # offsets from the middle: paper at lo, ink at hi
        for _ in range(EDGE_HALVINGS):
            mid = (lo + hi) / 2
            pt = replace(c, x=c.x + mid) if axis == "x" else replace(c, y=c.y + mid)
            if not reaches(s, frame, pt):  # unknown: no edge measured here
                return None
            level, reply = read_loaded(s, frame, pt)
            log("measure", edge=axis, x=pt.x, y=pt.y, level=level, reply=reply)
            if level is None:  # unknown, neither paper nor ink: no edge measured here
                return None
            if sc.inkward(level, cut):
                hi = mid
            else:
                lo = mid
        return None if lo == -proof.SQUARE else (lo + hi) / 2

    ex = edge("x")
    ey = None if ex is None else edge("y")
    if ex is None or ey is None:
        return None
    return round(c.x + ex - frame.inset, 2), round(c.y + ey - frame.top, 2)


LOCATE_SPAN = sensing.BESIDE  # mm right of and below the square's middle its edge is looked for in
# Halvings (across x, down y) before the scan. The start sits 1 mm inside the paper's left edge and
# misses only when the sheet lies further right than measured, by 0.7 mm or more (2026-10-26:
# 1.5 mm): three, 0.38 mm, do across. Down, the deck box's start has about a millimetre to spare
# (``locate``): four, 0.19 mm.
LOCATE_HALVINGS = (3, 4)
# mm past the square's 5 mm an edge may measure from a middle that reads ink and stay the square's.
# That middle lies 0.1 mm or more inside the square (ink reads from 0.1 mm inside the 50 % point of
# an edge measured on 2026-10-28), so a clean sheet's edge lies within 4.93 mm of it (the moves'
# 0.05 mm steps included), which halvings of LOCATE_SPAN place at 5.06 at most; the next estimate
# up, 5.44, is paper reading like ink past where any square can end.
LIFTED_EDGE = 0.3


def locate(
    s: Session,
    frame: Frame,
    log: SessionLog,
    ink: int | None = None,
    beside: int | None = None,
    halvings: tuple[int, int] = LOCATE_HALVINGS,
) -> tuple[float, float] | None:
    """Where the square lies from where the frame expects it, (right, down) mm, from its right and
    bottom edges. Its middle where the frame puts it reads ``ink`` and blank paper right of it
    (``sensing.beside``) reads ``beside`` (each read here when None); not ink against that paper,
    and this returns None. Ink there puts each edge within 5 mm right of and below that middle, with
    blank paper past it: ``halvings`` (across, down) readings across LOCATE_SPAN pin each edge to
    LOCATE_SPAN / 2^halvings, a reading counting as ink when it is nearer full ink than the palest
    paper read. Before the scan, three across and four down, about 24 s: the deck box's scan start,
    3.5 mm into its square (``default_start``), has about a millimetre to spare upward (2 mm in
    failed on 2026-10-26, 2.3 mm in registered on 2026-10-28) and no more known downward, so its
    bottom edge is pinned to 0.19 mm.

    The right and bottom edges, because nothing but blank paper lies past them on any sheet: the
    deck box prints nothing within 4 mm of a mark (formeriet MARK_QUIET), a proxy sheet's
    cards start below the square's row. Past the top and left edges lies the paper's edge, which a
    laminated sheet's pouch shows as dark as ink 5 mm out on the deck box. So paper beside the square
    that reads like ink, LOCATE_SPAN right of its middle or out to an edge more than LIFTED_EDGE past
    the 5 mm a square with ink under its middle can reach, is the sheet lifting off the mat there,
    and the job stops before the scan (``sensing.press_down``)."""
    sc = scale_of(s)
    c = sensing.placement(frame)
    if ink is None:
        ink, reply = read_loaded(s, frame, c)
        log("locate", edge="middle", x=c.x, y=c.y, level=ink, reply=reply)
    if beside is None:
        side = sensing.beside(frame)
        beside, reply = read_loaded(s, frame, side)
        log("locate", edge="beside", x=side.x, y=side.y, level=beside, reply=reply)
    if ink is None or c.reads(ink, beside if sc.blank(beside) else None, sc) is not True:
        return None
    if beside is not None and not sc.blank(beside):  # TB63 only: on a2 any reading is the paper's level here
        raise sensing.press_down(
            ["top-left"],
            f"blank paper {LOCATE_SPAN:g} mm right of the square's middle reads {beside}, like its ink ({ink})",
        )
    # On TB63 halfway between the paper and full ink (sensing.FULL), not the middle's own reading: a
    # middle near an edge of the square (the sheet up to 2.5 mm off) reads dim, and halfway to that would
    # put the other edge up to 0.3 mm out; the paper is the palest read beside the square so far. On a2
    # halfway between the middle and the paper beside it, both read here: no level read elsewhere, nor
    # a full ink measured on another sheet, lies between a square's ink and its paper on every load (glare
    # put Kelsien's at 335 and 616). This only places the survey's first looks, which measures the square
    # again wherever they land.
    pale = [sc.nominal_paper if beside is None else beside]

    def edge(axis: str, n: int) -> float | None:
        lo, hi = 0.0, LOCATE_SPAN  # offsets from the middle: ink at lo, paper at hi
        levels = []
        for _ in range(n):
            mid = (lo + hi) / 2
            pt = replace(c, x=c.x + mid) if axis == "x" else replace(c, y=c.y + mid)
            level, reply = read_loaded(s, frame, pt)
            log("locate", edge=axis, x=pt.x, y=pt.y, level=level, reply=reply)
            if level is None:  # unknown, neither paper nor ink: the hunt looks round it
                log.note(
                    f"no reading at the square's edge {'right of' if axis == 'x' else 'below'} its middle"
                )
                return None
            levels.append(str(level))
            if sc.follows_paper:
                pale[0] = sc.paler(pale[0], level)
            if sc.inkward(level, sc.cut(pale[0], ink)):
                lo = mid
            else:
                hi = mid
        if (lo + hi) / 2 > proof.SQUARE + LIFTED_EDGE:
            # Ink past where a square with ink under its middle can end: the middle reading caught the
            # square's near edge, the sheet 2.5 mm or more off (2026-11-01: 255 out to 5.2 mm, paper
            # past it at 141), or blank paper reading like ink. Either way the hunt looks round it. On
            # TB63 paper that reads like ink then stops the run at the flatness check; on a2 nothing read
            # before the survey stops it but a reading with no number (``sensing.Flatness.stop``).
            log.note(
                f"the square's edge {'right of' if axis == 'x' else 'below'} its middle reads {', '.join(levels)} "
                f"out to {lo:.1f} mm: looking round it"
            )
            return None
        return (lo + hi) / 2

    ex = edge("x", halvings[0])
    ey = None if ex is None else edge("y", halvings[1])
    if ex is None or ey is None:
        return None
    return round(c.x + ex - proof.SQUARE - frame.inset, 2), round(c.y + ey - proof.SQUARE - frame.top, 2)


def read_flat(s: Session, frame: Frame, log: SessionLog) -> sensing.Flatness:
    """Blank paper beside each mark and in the middle of the top margin, in the loaded mat's frame
    (``read_loaded``, as the placement reading). The square's point first, then the reference on
    the way to the top-right L, then the bottom-left: one pass along the top."""
    first, *ls = sensing.quiet(frame)
    readings = []
    for c in (first, sensing.reference(frame), *ls):
        level, reply = read_loaded(s, frame, c)
        log("quiet", mark=c.mark, what=c.what, x=c.x, y=c.y, level=level, reply=reply)
        readings.append((c, level))
    (_, mid), rest = readings[1], [readings[0], *readings[2:]]
    return sensing.Flatness(tuple(rest), mid, scale_of(s))


def check_flat(s: Session, frame: Frame, log: SessionLog) -> sensing.Flatness:
    """Before the scan, where the placement found the sheet: blank paper beside every mark. On TB63 it
    reads as paper, or the sheet lifts off the mat at that corner (``sensing.Flatness``) and nothing is
    scanned; paper that only just reads as paper is a warning: the scan may misread there, and the
    check after it catches that. On a2 the readings are logged, and stop the run only where one came
    back as no number (``sensing.no_reading``)."""
    flat = read_flat(s, frame, log)
    stop = flat.stop()
    if stop:
        raise stop
    for msg, detail in flat.warnings():
        log.warn(msg, detail)
    return flat


def top_margin(s: Session, frame: Frame, log: SessionLog) -> int | None:
    """What blank paper in the middle of the top margin reads on TB63, after the scan, through the
    registered frame: the reference ``sensing.lifts_by_square`` judges the readings beside the
    square against, which the flatness check read on a2 can't give (another scale). The cutting area
    opens first to hold the point, which lies above the square's check points."""
    c = sensing.reference(frame)
    y, x = sensing.registered(frame, c)
    s.send(*protocol.cutting_area(*far_corner(frame), min(0.0, y - 0.5), 0.0))
    level = s.sense(y, x, SENSE_SLOT)[0]
    log("top_margin", x=c.x, y=c.y, level=level)
    return level


def check_marks(
    s: Session,
    frame: Frame,
    log: SessionLog,
    flat: sensing.Flatness,
    checks: list[sensing.Check] | None = None,
    seen: dict[tuple[str, str], int | None] | None = None,
) -> list[str]:
    """After the scan, every ``sensing.checks`` reading (or ``checks``) through the registered frame:
    what failed, one line each, or nothing when the print agrees with the frame; each reading goes
    into ``seen`` by (mark, what). A leg's centre line that isn't ink is read NUDGE either side, then,
    still not ink, SIDE either side: it passes as a faint leg when its darkest reading stands out
    from the paper on both sides (``faint_line``). Ink counts only on a mark whose blank paper read
    as paper: before the scan, when ``flat`` was read on TB63 too, and otherwise among the mark's own
    paper points read here first (``flat`` read on a2, the debug sensor open on the scan path, judges
    nothing on TB63's scale): where paper reads like ink, so does every spot, and an ink reading proves
    nothing. Every leg also has blank paper read either side of it (``sensing.leg_paper_offset``). The
    readings are TB63's, through the registered frame: the scan's, or after the sensor's own fit on a2
    the fit, for the legs ``held`` reads after a proof cut or the scores (the fit itself is checked by
    ``check_a2``)."""
    scale = sensing.TB63
    failed = []
    local: dict[str, int] = {}  # the paper read beside each mark here, when ``flat`` has none on this scale

    def read(c: sensing.Check) -> int | None:
        return s.sense(*sensing.registered(frame, c), SENSE_SLOT)[0]

    todo = sensing.checks(frame) if checks is None else checks
    mine = flat.scale is scale  # ``flat``'s levels are on this scale
    if not mine:  # the paper beside a mark first: it sets what its ink reads as
        todo = sorted(todo, key=lambda c: c.ink)
    with_paper = {c.mark for c in todo if not c.ink}

    def proven(mark: str) -> bool:
        """Ink at ``mark`` means ink: blank paper beside it read as paper, before the scan on this scale
        (``flat``), or else round the mark here; a mark whose paper isn't read here (``held``'s legs) has
        nothing more to go by than the check before it."""
        if mine:
            return flat.paper_beside(mark)
        return mark in local or mark not in with_paper

    for c in todo:
        # dim ink is judged against its own paper (sensing.thresholds)
        paper = (flat.paper_here(c.mark) if mine else None) or local.get(c.mark)
        level = read(c)
        if not c.ink and scale.blank(level):
            local[c.mark] = scale.paler(level, local.get(c.mark, level))
        if seen is not None:
            seen[(c.mark, c.what)] = level
        seen_as, nudged, sides = c.reads(level, paper, scale), [], []
        if c.ink and seen_as is not True and c.nudge:
            for k in (-1, 1):
                nl = read(c.nudged(k * sensing.NUDGE))
                nudged.append(nl)
                if c.reads(nl, paper, scale) is True:
                    seen_as = True
                    break
            if seen_as is not True and c.line:
                sides = [read(c.nudged(k * sensing.SIDE)) for k in (-1, 1)]
                got = [v for v in (level, *nudged) if v is not None]
                peak = scale.inkiest(got) if got else None
                if peak is not None and all(scale.faint_line(peak, v, paper) for v in sides):
                    seen_as = True
                    log.note(
                        f"check: {c.mark}, {c.what} reads faint ({peak}) against paper at {sides[0]}/{sides[1]}"
                    )
        unproven = c.ink and seen_as is True and not proven(c.mark)
        ok = seen_as is c.ink and not unproven
        log(
            "check",
            mark=c.mark,
            what=c.what,
            x=c.x,
            y=c.y,
            ink=c.ink,
            level=level,
            nudged=nudged,
            sides=sides,
            ok=ok,
            unproven=unproven,
        )
        if unproven:
            failed.append(f"{c.mark}, {c.what}: reads ink, but the paper beside it didn't read as paper")
        elif not ok:
            want = "ink" if c.ink else "paper"
            got = (
                "nothing"
                if level is None
                else f"{level} ({'ink' if seen_as else 'paper' if seen_as is False else 'between'})"
            )
            failed.append(f"{c.mark}, {c.what}: read {got} where {want} should be")
    return failed


@dataclass
class Checked:
    """What ``check_a2`` found: why it refuses the fit (``refused``, empty when it passes), and each mark's
    measures, (mark, what) → each place's middle less the fit's there (``offs``, mm along the axis read)."""

    refused: list[Refusal]
    offs: dict[tuple[str, str], list[float]]


# The marks in the order the check visits them: from the top-right L, where the survey ends, to the square
# and on to the bottom-left L, two long moves where the order of ``sensing.measures`` (the square first)
# took three. In the logs a move of 200 mm took 1.0 s, one of 340 mm 1.4 s.
VISIT = ("top-right", "top-left", "bottom-left")
# mm: a reading another place took within this of a point is that point's. The square's ink corners lie
# PLATEAU inside its edges on each row the check reads it across and on each column it reads it down
# (``sensing.CHECK_ROWS``), so each is read once for two places, the points 0.01-0.03 mm apart on a sheet
# turned up to 1°: the head lands within 0.06 mm of where it is sent (``reading.G9_ALONG``).
SHARE = 0.05


def check_a2(s: Session, frame: Frame, log: SessionLog) -> Checked:
    """The check after the sensor's fit on the debug sensor (a2): every mark measured again with the
    survey's own method (``survey.own_square_edges``, ``own_line``) at two places along it away from where
    the survey measured it (``sensing.measures``: the square across through rows above and below its middle
    and down through columns either side, each leg near its corner and near its free end), each where the
    fit puts the mark there. The fit has six numbers and three marks give it six, so it goes through
    whatever the survey measured: a mark the survey misfound shows only here. Each place's middle must lie
    within ``sensing.A2_CHECK_TOL`` of the fit's, and the two places within it of each other. A place
    where nothing measures (glare rising across a leg by more than its depth, which the survey's rules
    won't measure through) leaves the mark to the other: a fit off at one place along a straight mark is
    as far off at the other, and a fit through something that isn't the mark finds it at neither. Each
    measure starts from where the fit puts the mark, not where the survey started, and measures again until
    its readings sit on the mark's ink and paper. Each leg must also end where the print says: past its
    free end, on its centre line, no line as deep as the leg at both of two places (``sensing.LEG_END``),
    where the paper's edge, the pouch's sealed border or a card's print run on. And an L's two legs, printed
    alike, measure alike in width (the narrowest at least survey.LEGS_ALIKE of the widest): glare with a
    sharp edge along a faint leg leaves a sliver of it that measures as a line 0.5-0.8 mm wide, its middle
    0.3-0.55 mm off (a review's simulator, 2026-12-14), where the logged loads' legs measured 0.76-1.5 mm
    and an L's narrower leg at least 0.78 of its wider.

    The check knows where each edge should lie, so it reads there first (``survey.verify_line``,
    ``verify_square_edges``): each place in one sweep across the mark, its ink and paper and the places the
    halving to each edge reads on a right fit, skipping the square's halvings that only find which way its
    edge lies, and it halves on from them only where an edge lies elsewhere. The square's ink corners serve
    the row and the column through them (SHARE), the second place past a leg's end is read only where the
    first has a line, and the marks are visited in the order the head reaches them (VISIT). A right fit
    took 120 readings; it takes 96 on the replayed logs' loads, about 100 in the reviewer's model, whose
    squares measure narrower.

    Until 2026-12-14 (e54e8f0) this read the square's middle and each leg's centre line where the fit put
    them, and blank paper round each, and passed a mark whose ink read darker than its paper by a share:
    a frame 1-1.25 mm off passed on a patchy sheet, and a single mark misfound a millimetre passed under
    every condition the simulator had. Then until a review the same day it measured each mark again at
    the one place the survey had: a speck of print 2.2 mm beside the bottom-left upright, taken for it,
    measured the same there and passed, the fit's corners 2.2 mm off (docs/lessons.md)."""
    sensor = s.sensor
    assert sensor is not None
    offsets: dict[tuple[str, str], list[float]] = {}
    widths: dict[str, list[float]] = {}  # each L's legs, every place
    blank = [0]
    spots: list[tuple[float, float, str, int]] = []  # every reading with a number: (x, y, its place, level)

    def at(m: sensing.Measure, fixed: float, place: str) -> Callable[[float], int | None]:
        here = f"{m.mark}, {m.what} {place}"

        def read(t: float) -> int | None:
            y, x = (fixed, t) if m.axis == "x" else (t, fixed)
            if not sensor.reaches(x):  # past the head's reach: unknown, and not the sensor's failing
                log(
                    "check_read",
                    mark=m.mark,
                    what=m.what,
                    place=place,
                    x=round(x, 3),
                    y=round(y, 3),
                    beyond=True,
                )
                return None
            for sx, sy, there, level in spots:
                if there != here and abs(sx - x) <= SHARE and abs(sy - y) <= SHARE:
                    log(
                        "check_read",
                        mark=m.mark,
                        what=m.what,
                        place=place,
                        x=round(x, 3),
                        y=round(y, 3),
                        level=level,
                        shared=there,
                    )
                    return level
            level = sensor.sense(y, x)[0]
            if level is None:
                blank[0] += 1
            else:
                spots.append((x, y, here, level))
            log(
                "check_read", mark=m.mark, what=m.what, place=place, x=round(x, 3), y=round(y, 3), level=level
            )
            return level

        return read

    def along(m: sensing.Measure, x: float, y: float) -> tuple[float, float]:
        """Page point (x, y) through the fit: (the row or column read along, the place along it)."""
        my, mx = frame.machine(x, y)
        return (my, mx) if m.axis == "x" else (mx, my)

    way = {"x": ("right of", "left of"), "y": ("below", "above")}
    measures = sensing.measures(frame)
    refusals: dict[int, list[Refusal]] = {}
    for i in sorted(range(len(measures)), key=lambda i: VISIT.index(measures[i].mark)):
        m = measures[i]
        refuse: list[tuple[str, str]] = []  # (kind, why)
        offs: list[float] = []
        unmeasured: list[str] = []  # places nothing measured at: glare rising across the mark there, say
        last: survey.Line | None = None
        for (x, y), place in zip(m.at, m.places, strict=True):
            fixed, fitted = along(m, x, y)
            row = survey.Row(at(m, fixed, place))
            blank0 = blank[0]
            line: survey.Line | None = None
            if not m.end:
                edges = survey.verify_square_edges(row, fitted)
                measured = None if edges is None else (edges[0] + edges[1]) / 2
            else:
                line = survey.verify_line(row, fitted) or survey.own_search(
                    row, fitted, sensing.A2_CHECK_REACH, survey.LEG_WIDTH, survey.LEG_EDGE, survey.A2_MODE
                )
                measured = None if line is None else line.centre
                last = line or last
                if line is not None and not line.clipped:  # paper clipped either side measures it narrower
                    widths.setdefault(m.mark, []).append(line.width)
            if measured is None:
                if blank[0] > blank0:
                    refuse.append(("no reading", f"a reading {place} gave no number"))
                elif m.end:
                    unmeasured.append(
                        f"no leg within {sensing.A2_CHECK_REACH:g} mm of where the fit puts it {place}"
                    )
                else:
                    unmeasured.append(f"no square measures where the fit puts it {place}")
            else:
                off = measured - fitted
                offs.append(off)
                if abs(off) > sensing.A2_CHECK_TOL:
                    refuse.append(
                        (
                            "off",
                            f"measures {abs(off):.2f} mm {way[m.axis][0 if off > 0 else 1]} where the fit puts "
                            f"it {place} ({sensing.A2_CHECK_TOL:g} mm passes)",
                        )
                    )
            log(
                "check_a2",
                mark=m.mark,
                what=m.what,
                axis=m.axis,
                place=place,
                x=round(x, 3),
                y=round(y, 3),
                fitted=round(fitted, 3),
                measured=None if measured is None else round(measured, 3),
                width=None if line is None else round(line.width, 3),
            )
        if not offs:  # neither place measured: nothing there is the mark where the fit puts it
            refuse += [("off", why) for why in unmeasured]
        if not refuse and max(offs) - min(offs) > sensing.A2_CHECK_TOL:
            refuse.append(
                (
                    "off",
                    f"measures {max(offs) - min(offs):.2f} mm apart at two places along it "
                    f"({sensing.A2_CHECK_TOL:g} mm passes)",
                )
            )
        depths: list[float] = []
        if not refuse and m.end:
            assert last is not None and last.ink is not None and last.paper is not None
            depth = last.paper - last.ink  # the leg's own, near its end
            least = max(sensing.A2_CONTRAST, sensing.END_DEPTH * depth)
            dips, seen = [], []
            for x, y in m.end:
                efixed, et = along(m, x, y)
                past = at(m, efixed, "past its end")
                a, mid, b = (past(u) for u in (et - sensing.SIDE, et, et + sensing.SIDE))  # one sweep
                if a is None or mid is None or b is None:
                    refuse.append(("no reading", "a reading past its end gave no number"))
                    break
                dips.append((a + b) / 2 - mid)
                seen.append(f"{mid} between {a} and {b}")
                if dips[-1] <= least:  # no line here, so none runs on at both: the next place can't refuse
                    break
            depths = [round(d / depth, 3) for d in dips]
            if len(dips) == len(m.end) and all(d > least for d in dips):
                refuse.append(
                    (
                        "runs on",
                        f"a line runs on {sensing.LEG_END:g} and {sensing.LEG_END_AGAIN:g} mm past its end "
                        f"({'; '.join(seen)}: {', '.join(f'{d:.2f}' for d in depths)} of the leg's own depth)",
                    )
                )
        refusals[i] = [Refusal(m.mark, m.what, kind, why) for kind, why in refuse]
        offsets[(m.mark, m.what)] = offs
        log(
            "check_a2_mark",
            mark=m.mark,
            what=m.what,
            offs=[round(v, 3) for v in offs],
            end_depths=depths,
            ok=not refuse,
        )
    out = [r for i in range(len(measures)) for r in refusals[i]]  # in the order of sensing.measures
    for mark, ws in widths.items():
        if min(ws) < survey.LEGS_ALIKE * max(ws) and not any(r.mark == mark for r in out):
            out.append(
                Refusal(
                    mark,
                    "its legs",
                    "unsure",
                    f"they measure {min(ws):.2f} to {max(ws):.2f} mm wide (the narrowest {survey.LEGS_ALIKE:g} of the "
                    "widest passes): glare or a streak along one of them",
                )
            )
    return Checked(out, offsets)


def refined(f: Frame, fit: Fit, offs: dict[tuple[str, str], list[float]]) -> Fit:
    """The fit again with each mark where the middle of its three measures puts it: the survey's, which
    the fit goes through, and the check's two (``check_a2``'s ``offs``, each from the fit). One measure
    taken where glare or a streak sits on the mark, the survey's or one of the check's, then moves the fit
    none: a glare spot 2 mm across on the square's edge where the survey measured it put the fit 0.2-0.34
    mm off, and the check, measuring off that row, passed it (a review's simulator, 2026-12-14)."""

    def middle(mark: str, what: str) -> float:  # of two, where one place didn't measure: halfway
        return statistics.median([0.0, *offs[(mark, what)]])

    def at(px: float, py: float, dx: float = 0.0, dy: float = 0.0) -> tuple[float, float]:
        x, y = fit.at(px, py)
        return x + dx, y + dy

    h, a = proof.SQUARE / 2, f.length / 2
    return survey.fit_lines(
        f,
        at(f.inset, f.top + h, dx=middle("top-left", "the square across")),
        at(f.inset + h, f.top, dy=middle("top-left", "the square down")),
        at(f.inset, f.top + f.height - a, dx=middle("bottom-left", "the vertical leg")),
        at(f.inset + a, f.top + f.height, dy=middle("bottom-left", "the horizontal leg")),
        at(f.inset + f.width - a, f.top, dy=middle("top-right", "the horizontal leg")),
        at(f.inset + f.width, f.top + a, dx=middle("top-right", "the vertical leg")),
    )


def prove(
    s: Session,
    job: Job,
    log: SessionLog,
    confirm: Confirm,
    target: proof.Target,
    round_: int,
    rescan: bool,
    verify: Callable[[], list[str]] | None = None,
    low: tuple[float, float] = (0.0, 0.0),
    blade: protocol.Blade = proof.BLADE,
    on_target: Callable[[proof.Target], None] | None = None,
) -> bool:
    """Trace round ``round_``'s proof target along its edge and across it (``Target.cuts``) in one pass with ``blade``, set the job's
    own blade again (the same cutting area, back to ``low``), park the head out of the way and ask.
    True: cut the job; False: rescan. Anything but y or r stops the job (CutError). With ``verify``
    (``held``), the marks are read again after the proof cut, before anyone is asked: a machine
    that lost its place cutting it stops the job there."""
    s.setup(blade, job.frame, low)
    s.cut(replace(job, lines=list(target.cuts())))
    if on_target:
        on_target(target)
    of = max(tg.number for tg in job.frame.targets)
    log.say(
        f"Proof cut on target {target.number}",
        f"proof: {target.name(of)} cut, one pass at force {blade.force}, speed {blade.speed}, depth {blade.depth}",
    )
    s.setup(job.blade, job.frame, low)  # the job's own blade, before anything else is cut
    if verify:
        lost = verify()
        if lost:
            raise CutError(
                "The Cameo lost its place cutting the proof square: the cards aren't cut.\nTry again.",
                f"after the proof cut the marks no longer read where the registration put them: {'; '.join(lost)}",
            )
    f = job.frame  # the head to the top edge's middle, off every corner
    s.send(protocol.move(*f.machine(f.inset + f.width / 2, f.top)))
    s.wait_ready(60)
    log("proof", round=round_, target=target.number, x=target.x, y=target.y, size=target.size)
    answer, went_out = ask(s, confirm, round_ - 1, rescan)
    log("proof_answer", round=round_, answer=answer, mat_went_out=went_out)
    if went_out and answer in ("y", "r"):
        # The fit belongs to the mat as it lay: reloaded, the sheet sits elsewhere, and y would cut the
        # job where it was. On 2026-11-15 the foil sheet was unloaded to peel its proof square and
        # reloaded 0.74 mm off, and y was nearly answered.
        raise CutError(
            "The mat went out while the proof cut waited, so the sheet no longer lies where the marks were "
            "read: nothing else was cut.\nTry again to find the marks afresh.",
            f"proof targets cut so far: {target.number}; --proof-from {target.number} for another proof, or "
            "no --proof when this one looked right",
        )
    if answer == "y":
        return True
    if answer == "r" and rescan:
        log.say(f"Finding the marks again (proof round {round_ + 1}); its proof cut goes on the next target")
        return False
    raise CutError("Stopped at the proof cut: nothing else was cut.")


def ask(s: Session, confirm: Confirm, attempt: int, rescan: bool) -> tuple[str, bool]:
    """The operator's answer, and whether the mat went out meanwhile. The status poll ``confirm``
    calls while it waits (tick) keeps the machine hearing from us while they look and catches an
    unload (status "unloaded") even when the mat is back in by the time they answer; the status is
    read once more after the answer. No answer (stdin closed) means stop. A Cameo that goes off while
    they look raises the TransportError from the poll; the wait ran on this thread, so nothing is left
    reading the terminal (until 2026-12-13 a thread did, and kept reading it after the run stopped)."""
    went_out = False

    def tick() -> None:
        nonlocal went_out
        went_out |= s.status() == "unloaded"

    try:
        answer = confirm(attempt, rescan, tick)
    except EOFError:  # stdin closed: treated as q
        answer = "q"
    tick()
    return answer, went_out


def probe(frame: Frame, t: Transport, log: SessionLog, starts: list[tuple[float, float]]) -> dict:
    """Scan without cutting; every probe query's reply before and after the scan."""
    s = Session(t, log)
    replies: dict[str, list[str | None]] = {}
    try:
        firmware = s.preflight()
        connected(log, firmware, t)
        s.prepare()

        def ask(phase: int) -> None:
            for q in PROBE_QUERIES:
                r = s.query(protocol.cmd(q), timeout=2.0)
                text = r.decode("latin1").rstrip("\x03") if r is not None else None
                replies.setdefault(q, [None, None])[phase] = text
                log("probe", query=q, phase=("before", "after")[phase], reply=text)

        ask(0)
        start = s.register(frame, starts)
        ask(1)
        return {"firmware": firmware, "start": start, "replies": replies}
    finally:
        wrap_up(s, t, log)


SENSE_SLOT = 4  # the light slot TB63 overwrites: one the scan never restores from (it uses slot 0)


def sense(
    frame: Frame,
    t: Transport,
    log: SessionLog,
    starts: list[tuple[float, float]],
    points: list[sensing.Point],
) -> dict:
    """Scan the marks, then read the spot under each point (page mm) through the registered frame.
    Cuts nothing. Refuses when the scan's own light slot is the one TB63 would overwrite."""
    s = Session(t, log)
    try:
        firmware = s.preflight()
        connected(log, firmware, t)
        slot = check_light_slot(s, log)
        s.prepare()
        start = s.register(frame, starts)
        where = [sensing.registered(frame, pt) for pt in points]
        low = (min(0.0, min(y for y, _ in where) - 0.5), min(0.0, min(x for _, x in where) - 0.5))
        s.send(*protocol.cutting_area(*far_corner(frame), *low))
        readings = []
        for pt, (y, x) in zip(points, where, strict=True):
            level, reply = s.sense(y, x, SENSE_SLOT)
            log("sense", profile=pt.profile, offset=pt.offset, x=pt.x, y=pt.y, level=level, reply=reply)
            readings.append((pt, level))
        s.send(protocol.select_light(slot))  # the next scan starts with the light as it finds it
        return {"firmware": firmware, "start": start, "slot": slot, "readings": readings}
    finally:
        wrap_up(s, t, log)


def diagnose(frame: Frame, t: Transport, log: SessionLog) -> tuple[list[sensing.Seen], sensing.Flatness]:
    """Before any scan, rows of readings across every mark in the loaded mat's frame
    (``read_loaded``): the square first (``sensing.square_rows``), then each leg
    (``sensing.leg_rows``) centred on where the square says the sheet sits, then the blank paper a
    cut reads beside each mark (``read_flat``), also where the square says, as a cut reads it. Where
    each mark really is and how it reads. Read with the sensor's fast reading (a2) where the Cameo has
    it, as a cut finds the marks (a minute or so), else with TB63 (about 4 minutes); until 2026-12-14
    always TB63, judged by TB63's levels, while every cut registered on a2. A place the sensor can't be
    put over reads as nothing. Cuts nothing and scans nothing, so it works on a sheet the scan can't
    register."""
    s = Session(t, log)
    seen: list[sensing.Seen] = []
    try:
        firmware = s.preflight()
        connected(log, firmware, t)
        slot = check_light_slot(s, log)
        s.prepare()
        try:
            s.sensor = DebugSensor.open(s, firmware)
        except Unavailable as e:
            log.note(f"diagnose reads with TB63, the slow reading: {e}")
        sc = scale_of(s)

        def read(rows: list[sensing.Row]) -> None:
            for row in rows:
                levels = []
                for pt in row.points:
                    level, reply = read_loaded(s, frame, pt) if reaches(s, frame, pt) else (None, None)
                    log("diagnose", mark=row.mark, what=row.what, offset=pt.offset, level=level, reply=reply)
                    levels.append(level)
                seen.append(sensing.see(row, levels, sc))

        read(sensing.square_rows(frame))
        dx, dy = (v.shift or 0.0 for v in seen)  # the legs' rows follow the square
        read(sensing.leg_rows(frame, dx, dy))
        flat = read_flat(s, moved(frame, (dx, dy)), log)
        lights_back(s, slot)
        return seen, flat
    finally:
        wrap_up(s, t, log)


def wait_for_reload(
    t: Transport,
    log: SessionLog,
    interrupted: Callable[[float], bool],
    poll_s: float = 0.5,
    seen: Callable[[str], None] | None = None,
) -> bool:
    """Poll the status until the mat has gone out ("unloaded") and come back in ("ready"): True.
    ``interrupted(poll_s)`` waits between polls and returns True to give up (False is returned).
    ``seen`` hears each status as it changes, the first one too, until the reload. Only the status query is sent, so
    nothing moves and nothing needs undoing. A Cameo switched off and on counts: it comes back
    with the mat out.

    On the machine (2026-10-20) a reload reads unloaded → CONTROL "0" → ready, with no "moving"
    in between at this poll rate."""
    s = Session(t, log)
    gone = False
    last = None
    while True:
        state = s.status()
        if state == "unloaded":
            gone = True
        elif state == "ready" and gone:
            log("reloaded")
            return True
        if seen and state != last:
            seen(state)
        last = state
        if interrupted(poll_s):
            return False


def wrap_up(s: Session, t: Transport, log: SessionLog) -> None:
    """Back to the origin if anything moved, then disconnect. A failure here is reported but
    never replaces the error that got us here. A link that is gone is only logged: the stop that
    lost it says what to do (cutting.run_cut)."""
    try:
        if s.touched:
            s.finish()
            if s.wait_ready(60, out_pause=False) == "paused":
                log.warn(
                    "The Cameo is paused with the job's last commands in it: switch it off and on to drop "
                    "them (pressing pause carries them out, then goes home)"
                )
    except TransportError as e:
        log.note(f"couldn't send the Cameo home, the link is gone: {e}")
    except Exception as e:
        log.warn("Couldn't send the Cameo home: switch it off and on before the next job", str(e))
    finally:
        t.close()
