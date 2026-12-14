"""Replay every logged a2 survey, and the check after it, on profiles fitted to what that load read.

Each row or column the survey read across a mark (the square across and down, each leg) is fitted with
the sensor's own model of a printed mark: blank paper whose level runs in a line along the row, ink the
same share of it, and between them the mark's cover, a band from e1 to e2 seen through a Gaussian spot
(sigma). The ink and paper lines are fitted by least squares for each (e1, e2, sigma), and those by a
coarse-to-fine search. Every reading that load logged on or within OFF of the row goes into its fit: the
survey's own, the check's after the fit (through the logged fit), the placement's, the quiet points.
Readings at the ADC's top (614 and up) only say the model reads at least that.

A reading is answered from the fitted profile of the row nearest the point asked for (within OFF of
it). Where no row lies that near (the check's measures away from the survey's rows, and past each leg's
end), the mark is taken to be straight: the nearest row's profile, slid along the mark in the logged
fit's direction, within the mark's extent; past a leg's free end, that profile's paper. The logs hold
nothing there, so what the check finds at those places is the model's, not the load's.

Control: ``--code`` at the code that ran on each load reproduces the fit it logged (2026-12-14:
0.017 mm, median).

usage: python tools/replay/model_replay.py [--code SRC_ROOT] [--runs a,b] [--json out] [--check]"""

import argparse
import math
import os
import sys
from functools import partial
from math import erf, sqrt

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import logload  # noqa: E402

CLIP = 614


def phi(v):
    return 0.5 * (1 + np.vectorize(erf)(v / sqrt(2)))


class Profile:
    """One row's fitted profile: paper whose level runs in a line along the row (g0 + g1 u), the mark's
    ink the same share rho of it, the mark a band from e1 to e2 seen through a Gaussian spot (sig).
    ``t`` along the row, ``fixed`` its other coordinate, axis 0 (along x) or 1."""

    def __init__(self, axis, fixed, t, v, e1, e2, lo, hi, widths, mark, what):
        self.axis, self.fixed, self.lo, self.hi, self.widths = axis, fixed, lo, hi, widths
        self.mark, self.what = mark, what
        self.slope, self.extent = 0.0, None  # set by ``extend``
        self.tm = (e1 + e2) / 2
        t, v = np.asarray(t, float), np.asarray(v, float)
        best = None
        for sig in (0.3, 0.38, 0.45, 0.55, 0.7):
            for rho in (0.08, 0.15, 0.22, 0.3, 0.4, 0.5, 0.6):
                for d1 in np.linspace(-0.6, 0.6, 9):
                    for d2 in np.linspace(-0.6, 0.6, 9):
                        r = self._solve(t, v, e1 + d1, e2 + d2, sig, rho)
                        if r and (best is None or r[0] < best[0]):
                            best = r
        for step in (0.06, 0.02, 0.006):
            for _ in range(3):
                _, a, b, s, rho, coef = best
                for da in (-step, 0, step):
                    for db in (-step, 0, step):
                        for ds in (-step, 0, step):
                            for dr in (-step, 0, step):
                                r = self._solve(
                                    t, v, a + da, b + db, max(0.15, s + ds), min(0.95, max(0.02, rho + dr))
                                )
                                if r and r[0] < best[0]:
                                    best = r
        self.rms = math.sqrt(best[0] / len(t))
        _, self.e1, self.e2, self.sig, self.rho, self.coef = best
        self.n = len(t)

    def _basis(self, t, e1, e2, sig, rho):
        c = phi((e2 - t) / sig) - phi((e1 - t) / sig)
        k = 1 - (1 - rho) * c
        return np.stack([k, (t - self.tm) * k], axis=1)

    def _solve(self, t, v, e1, e2, sig, rho):
        if not self.widths[0] <= e2 - e1 <= self.widths[1]:
            return None
        A = self._basis(t, e1, e2, sig, rho)
        free = v < CLIP
        if free.sum() < 3:
            return None
        coef, *_ = np.linalg.lstsq(A[free], v[free], rcond=None)
        m = A @ coef
        res = np.where(free, m - v, np.minimum(0, m - v))  # a clipped reading: the model must reach it
        return float((res**2).sum()), e1, e2, sig, rho, coef

    def __call__(self, t):
        t = min(max(t, self.lo), self.hi)  # the paper's line held past the readings
        m = float((self._basis(np.array([t]), self.e1, self.e2, self.sig, self.rho) @ self.coef)[0])
        return int(round(min(616, max(0, m))))

    def paper(self, t):
        """The row's paper where nothing is printed: past a leg's free end."""
        t = min(max(t, self.lo), self.hi)
        return int(round(min(616, max(0, self.coef[0] + self.coef[1] * (t - self.tm)))))


def profiles(ev, pts, off):
    """Fitted profiles for every row the logged survey read across a mark."""
    sv = next(e for e in ev if e.get("event") == "surveyed")
    rows = {}
    for e in ev:
        if e.get("event") != "survey":
            continue
        w = e["what"]
        axis = 0 if (w in ("the square", "the square across", "upright leg")) else 1
        fixed = round(e["y"] if axis == 0 else e["x"], 2)
        rows.setdefault((e["mark"], "square" if "square" in w else w, axis, fixed), []).append(e)
    out = []
    for (mark, what, axis, fixed), es in rows.items():
        if what == "square":
            c = sv["square"][axis]
            e1, e2, span, widths = c - 2.5, c + 2.5, 7.5, (4.6, 5.8)
        else:
            key = {
                ("bottom-left", "upright leg"): ("upright_bl", 0),
                ("bottom-left", "level leg"): ("level_bl", 1),
                ("top-right", "level leg"): ("level_tr", 1),
                ("top-right", "upright leg"): ("upright_tr", 0),
            }[(mark, what)]
            c = sv[key[0]][key[1]]
            along = [e["x"] if axis == 0 else e["y"] for e in es]
            if min(abs(a - c) for a in along) > 3.0:
                continue  # a row that didn't find this leg (a lost search): no profile
            e1, e2, span, widths = c - 0.55, c + 0.55, 2.6, (0.6, 1.8)
        lo = e1 - span + (2.5 if what == "square" else 0.55)
        hi = e2 + span - (2.5 if what == "square" else 0.55)
        sel = [
            ((px, py)[axis], v)
            for px, py, v in pts
            if abs((py, px)[axis] - fixed) <= off and lo - 0.5 <= (px, py)[axis] <= hi + 0.5
        ]
        if len(sel) < 5:
            continue
        t, v = zip(*sel)
        out.append(Profile(axis, fixed, t, v, e1, e2, min(t), max(t), widths, mark, what))
    return out


def extend(profs, fit, frame, proof):
    """Each profile's mark taken to be straight, in the logged fit's direction, over its extent (mat mm
    along the row's other axis): the square's middle 4 mm, a leg from its corner to its free end."""
    for p in profs:
        d = fit.down if p.axis == 0 else fit.across  # the mark runs along this
        p.slope = d[0] / d[1] if p.axis == 0 else d[1] / d[0]
        if p.what == "square":  # its middle 4 mm, about the square's middle by the fit
            mx, my = fit.at(frame.inset + proof.SQUARE / 2, frame.top + proof.SQUARE / 2)
            m = my if p.axis == 0 else mx
            p.extent = (m - 2.0, m + 2.0)
            continue
        name, (i, j), (sx, sy) = next(m for m in proof.L_MARKS if m[0] == p.mark)
        cx, cy = frame.inset + i * frame.width, frame.top + j * frame.height
        if p.axis == 0:  # an upright leg, read across x
            ends = [fit.at(cx, cy + sy * 0.6)[1], fit.at(cx, cy + sy * (frame.length + 0.07))[1]]
        else:
            ends = [fit.at(cx + sx * 0.6, cy)[0], fit.at(cx + sx * (frame.length + 0.07), cy)[0]]
        p.extent = (min(ends), max(ends))


class Reader:
    """Answers a2 readings from the profiles (counted: ``n``)."""

    def __init__(self, profs, off):
        self.profs, self.off = profs, off
        self.n = dict(model=0, along=0, past=0, missing=0)

    def __call__(self, y, x):
        best = None
        for p in self.profs:
            t, f = (x, y) if p.axis == 0 else (y, x)
            d = abs(f - p.fixed)
            if d <= self.off and p.lo - 3.5 <= t <= p.hi + 3.5:
                if best is None or d < best[0]:
                    best = (d, p, t)
        if best is not None:
            self.n["model"] += 1
            return best[1](best[2])
        along = None  # the mark taken to be straight
        for p in self.profs:
            if p.extent is None:
                continue
            t, f = (x, y) if p.axis == 0 else (y, x)
            ts = t - p.slope * (f - p.fixed)
            lo, hi = p.extent
            if not (p.lo - 3.5 <= ts <= p.hi + 3.5 and lo - 3.5 <= f <= hi + 3.5):
                continue
            d = abs(f - p.fixed)
            if along is None or d < along[0]:
                along = (d, p, ts, lo <= f <= hi)
        if along is None:
            self.n["missing"] += 1
            return None
        _, p, ts, inside = along
        if inside:
            self.n["along"] += 1
            return p(ts)
        if p.what == "square":
            self.n["missing"] += 1
            return None
        self.n["past"] += 1
        return p.paper(ts)


class Sensor:
    def __init__(self, reader):
        self.reader, self.reads = reader, 0

    def reaches(self, x):
        return x - 19.2 >= -17.5  # reading.SENSOR_RIGHT, HEAD_LEFT_LIMIT

    def sense(self, y, x):
        self.reads += 1
        v = self.reader(y, x)
        return v, None if v is None else f"{v:5d}"


class Machine:
    def __init__(self, reader):
        self.sensor = Sensor(reader)


def replay(run, mods, off=0.6, check=False):
    driver, sensing, session, survey = mods
    from mtgproxy.cameo import proof

    ev = logload.events(logload.OUT + run + ".session.jsonl")
    fitev = next((e for e in ev if e.get("event") == "sensor_fit"), None)
    if fitev is None:
        return None
    pts, at = logload.points(ev, session, sensing)
    profs = profiles(ev, pts, off)
    box, sheet = logload.frames(session)
    base = box if fitev["printed"][0] == 287.0 else sheet
    frame = session.Frame(**{**base.__dict__, "paper_at": at})
    sv = next(e for e in ev if e.get("event") == "surveyed")
    lf = session.Fit((frame.inset, frame.top), tuple(fitev["origin"]), tuple(sv["across"]), tuple(sv["down"]))
    extend(profs, lf, frame, proof)
    reader = Reader(profs, off)
    log = logload.Log()
    try:
        fit = survey.survey(frame, reader, partial(driver._on_mat, frame), log, mode=survey.A2_MODE)
        err = None
    except session.CutError as e:
        fit, err = None, (str(e).split("\n")[0] + " | " + (e.detail or ""))[:200]
    out = dict(
        run=run,
        cut=any(e.get("event") == "cut_done" for e in ev),
        reads=dict(reader.n),
        err=err,
        rms=[round(p.rms, 1) for p in profs],
        logged=dict(width=fitev["width"], height=fitev["height"]),
        checked=next((e["failed"] for e in ev if e.get("event") == "sensor_check"), None),
    )
    if fit is not None:
        corners = [
            (frame.inset, frame.top),
            (frame.inset + frame.width, frame.top),
            (frame.inset, frame.top + frame.height),
        ]
        out["moved"] = [round(math.dist(fit.at(*p), lf.at(*p)), 3) for p in corners]
        out["new"] = dict(
            width=round(math.hypot(*fit.across) * frame.width, 3),
            height=round(math.hypot(*fit.down) * frame.height, 3),
            turn=round(fit.turn(), 3),
        )
        s = next(f for e, f in log.ev if e == "surveyed")
        out["square"] = [round(s["square"][0] - sv["square"][0], 3), round(s["square"][1] - sv["square"][1], 3)]
        out["legs"] = [
            round(s[k][i] - sv[k][i], 3)
            for k, i in (("upright_bl", 0), ("level_bl", 1), ("level_tr", 1), ("upright_tr", 0))
        ]
        out["survey_reads"] = s.get("readings")
        if check:
            n0 = dict(reader.n)
            clog = logload.Log()
            checked = driver.check_a2(Machine(reader), _with_fit(frame, fit), clog)
            failed = checked if isinstance(checked, list) else checked.refused  # the code before 2026-12-14
            out["check"] = [str(f) for f in failed]
            out["check_events"] = [f for e, f in clog.ev if e in ("check", "check_a2")]
            out["check_reads"] = {k: reader.n[k] - n0[k] for k in reader.n}
            if not failed and hasattr(driver, "refined"):  # the fit that cuts: through each mark's middle measure
                cut_fit = driver.refined(frame, fit, checked.offs)
                out["refit_moved"] = [round(math.dist(cut_fit.at(*p), lf.at(*p)), 3) for p in corners]
                out["refit"] = dict(
                    width=round(math.hypot(*cut_fit.across) * frame.width, 3),
                    height=round(math.hypot(*cut_fit.down) * frame.height, 3),
                    corners=[[round(v, 4) for v in cut_fit.at(*p)] for p in corners],
                )
    return out


def _with_fit(frame, fit):
    from dataclasses import replace

    return replace(frame, fit=fit)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--code", default=logload.REPO, help="the checkout whose survey replays (default: this one)")
    ap.add_argument("--runs", default="", help="only runs whose name holds one of these, comma-separated")
    ap.add_argument("--json", default="", help="write every result here")
    ap.add_argument("--off", type=float, default=0.6, help="mm a reading may lie off a fitted row")
    ap.add_argument("--check", action="store_true", help="also run the check after the fit (driver.check_a2)")
    args = ap.parse_args()
    mods = logload.use(args.code)
    want = [w for w in args.runs.split(",") if w]
    res = []
    for run in logload.runs():
        if want and not any(w in run for w in want):
            continue
        r = replay(run, mods, args.off, args.check)
        if r is None:
            continue
        res.append(r)
        if want:
            print(run, "CUT" if r["cut"] else "", r["logged"], r.get("new"), "moved", r.get("moved"),
                  "square", r.get("square"), "legs", r.get("legs"), r["reads"], "rms", r["rms"], r["err"] or "",
                  r.get("check", ""))  # fmt: skip
    if args.json:
        import json

        json.dump(res, open(args.json, "w"), indent=1)
    print(len(res), "replayed")


if __name__ == "__main__":
    main()
