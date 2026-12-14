"""Replay every logged a2 survey through a survey (this checkout's by default, or another with --code):
its readings answered from every reading that load logged (survey, check, placement, hunt, measure,
locate, quiet, all in the mat's frame), exactly where one was logged (0.006 mm), else interpolated between
two logged readings up to GAP apart on a line along the reading's axis lying within OFF of it (a mark's
profile doesn't change along the mark that close). Points no pair covers read None, and are counted.
Compared with the fit the run logged. The code that ran on each load reproduces its fit exactly here;
code that reads elsewhere reads mostly None, which is what model_replay.py is for.

usage: python tools/replay/survey_all.py [--code SRC_ROOT] [--off 0.6] [--gap 0.9] [--runs a,b] [--json out]"""

import argparse
import json
import math
import os
import sys
from functools import partial

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import logload  # noqa: E402


class Reader:
    """Answers a reading from the load's logged readings, in tiers (each counted):
    exact: a reading logged within 0.006 mm;
    line: between two readings up to GAP apart on a line along the reading's axis within OFF of it;
    plateau: between two readings up to PLATEAU_GAP apart on such a line that both read like ink (under
      INKISH of the palest reading within 6 mm on that line) or both like blank paper (at least PAPERISH
      of it): the inside of the 5 mm square, or the blank paper past it;
    held: past the last reading on such a line, within HOLD of it, that reads at least PAPERISH of the
      line's palest: blank paper past a mark's far side, held at that level;
    missing: none of these (None)."""

    PLATEAU_GAP, HOLD, INKISH, PAPERISH = 3.0, 3.5, 0.45, 0.9

    def __init__(self, pts, off, gap):
        self.pts, self.off, self.gap = pts, off, gap
        self.n = dict(exact=0, line=0, plateau=0, held=0, missing=0)

    def __call__(self, y, x):
        for px, py, v in self.pts:
            if abs(px - x) < 0.006 and abs(py - y) < 0.006:
                self.n["exact"] += 1
                return v
        best = None
        lines = []
        for axis in (0, 1):
            t, f = (x, y) if axis == 0 else (y, x)
            line = sorted(
                ((px, py)[axis], (py, px)[axis], v)
                for px, py, v in self.pts
                if abs((py, px)[axis] - f) <= self.off and abs((px, py)[axis] - t) <= 8.0
            )
            lines.append((len(line), axis, t, f, line))
        _, axis, t, f, line = max(lines)  # the reading's own axis: the line the survey read along
        if line:
            near = [p for p in line if abs(p[0] - t) <= 6.0]
            palest = max((p[2] for p in near), default=None)
            lo = [p for p in line if p[0] <= t]
            hi = [p for p in line if p[0] >= t]
            for a in lo[-6:]:
                for b in hi[:6]:
                    span = b[0] - a[0]
                    if span <= 0:
                        continue
                    off = max(abs(a[1] - f), abs(b[1] - f))
                    if span <= self.gap:
                        tier = "line"
                    elif (
                        span <= self.PLATEAU_GAP
                        and palest
                        and (max(a[2], b[2]) <= self.INKISH * palest or min(a[2], b[2]) >= self.PAPERISH * palest)
                    ):
                        tier = "plateau"
                    else:
                        continue
                    score = (tier != "line", off, span)
                    if best is None or score < best[0]:
                        best = (score, tier, round(a[2] + (b[2] - a[2]) * (t - a[0]) / span))
            if best is None and palest:
                for end, beyond in ((lo[-1] if lo else None, not hi), (hi[0] if hi else None, not lo)):
                    if end is not None and beyond and abs(end[0] - t) <= self.HOLD and end[2] >= self.PAPERISH * palest:
                        best = ((True, 9.0, abs(end[0] - t)), "held", end[2])
        if best is None:
            self.n["missing"] += 1
            return None
        self.n[best[1]] += 1
        return best[2]


def replay(run, mods, off, gap):
    driver, sensing, session, survey = mods
    ev = logload.events(logload.OUT + run + ".session.jsonl")
    fitev = next((e for e in ev if e.get("event") == "sensor_fit"), None)
    if fitev is None:
        return None
    pts, at = logload.points(ev, session, sensing)
    box, sheet = logload.frames(session)
    frame = box if fitev["printed"][0] == 287.0 else sheet
    frame = session.Frame(**{**frame.__dict__, "paper_at": at})
    reader = Reader(pts, off, gap)
    log = logload.Log()
    try:
        fit = survey.survey(frame, reader, partial(driver._on_mat, frame), log, mode=survey.A2_MODE)
        err = None
    except session.CutError as e:
        fit, err = None, (str(e).split("\n")[0] + " | " + (e.detail or ""))[:150]
    out = dict(
        run=run,
        logged=dict(width=fitev["width"], height=fitev["height"], origin=fitev["origin"], turn=fitev["turn"]),
        reads=dict(reader.n),
        missing=reader.n["missing"],
        err=err,
    )
    if fit is not None:
        sv = next(e for e in ev if e.get("event") == "surveyed")
        out["new"] = dict(
            width=round(math.hypot(*fit.across) * frame.width, 3),
            height=round(math.hypot(*fit.down) * frame.height, 3),
            origin=[round(v, 3) for v in fit.origin],
            turn=round(fit.turn(), 3),
        )
        lf = session.Fit((frame.inset, frame.top), tuple(fitev["origin"]), tuple(sv["across"]), tuple(sv["down"]))
        corners = [(frame.inset, frame.top), (frame.inset + frame.width, frame.top), (frame.inset, frame.top + frame.height)]
        out["moved"] = [round(math.dist(fit.at(*p), lf.at(*p)), 3) for p in corners]
    out["cut"] = any(e.get("event") == "cut_done" for e in ev)
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--code", default=logload.REPO)
    ap.add_argument("--off", type=float, default=0.6)
    ap.add_argument("--gap", type=float, default=0.9)
    ap.add_argument("--runs", default="")
    ap.add_argument("--json", default="")
    args = ap.parse_args()
    mods = logload.use(args.code)
    want = [w for w in args.runs.split(",") if w]
    results = []
    for run in logload.runs():
        if want and not any(w in run for w in want):
            continue
        r = replay(run, mods, args.off, args.gap)
        if r is None:
            continue
        results.append(r)
        if want:
            n = r.get("new")
            print(run, "CUT" if r["cut"] else "", r["logged"], n, "moved", r.get("moved"), r["reads"], r["err"] or "")
    if args.json:
        json.dump(results, open(args.json, "w"), indent=1)
    print(len(results), "replayed")


if __name__ == "__main__":
    main()
