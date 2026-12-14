"""Drive the real placement, flatness, survey, judge and check_a2 code through sim.Sheet."""

from __future__ import annotations

import math
import sys
import traceback
from dataclasses import replace
from functools import partial

sys.dont_write_bytecode = True

from mtgproxy.cameo import driver, reading, sensing, survey  # noqa: E402
from mtgproxy.cameo.session import CutError, Fit, Frame, Job  # noqa: E402
from mtgproxy.cameo import protocol  # noqa: E402

import sim  # noqa: E402

BOX = Frame(page_w=297, page_h=210, inset=5, width=287, height=200, length=9.4)
F3X3 = Frame(page_w=210, page_h=297, inset=3.5, width=203, height=279, length=6.0, inset_y=9.0)


class FakeLog:
    def __init__(self):
        self.events = []

    def __call__(self, event, **fields):
        self.events.append((event, fields))

    def say(self, msg, detail=None, warn=False):
        self.events.append(("note", {"msg": msg, "detail": detail}))

    def warn(self, msg, detail=None):
        self.say(msg, detail, True)

    def note(self, msg):
        self.events.append(("note", {"msg": msg}))


class FakeSensor:
    """reading.DebugSensor's surface over a sim.Sheet."""

    def __init__(self, sheet: sim.Sheet, budget: int = 5000):
        self.sheet = sheet
        self.reads = 0
        self.budget = budget

    def on(self):
        pass

    def off(self):
        pass

    def reaches(self, x_mm: float) -> bool:
        return x_mm - reading.SENSOR_RIGHT >= reading.HEAD_LEFT_LIMIT

    def sense(self, y_mm: float, x_mm: float):
        head = x_mm - reading.SENSOR_RIGHT
        if head < reading.HEAD_LEFT_LIMIT:
            raise CutError("too far left (fake)", f"x {x_mm}")
        self.reads += 1
        if self.reads > self.budget:
            raise RuntimeError("HANG: read budget exceeded")
        v = self.sheet.read(y_mm, x_mm)
        return v, None if v is None else f"  {v}"


class FakeSession:
    def __init__(self, sheet):
        self.sensor = FakeSensor(sheet)
        self.sent = []

    def send(self, *a):
        self.sent.append(a)

    def send_debug(self, *a):
        self.sent.append(a)


def truth_errors(sheet: sim.Sheet, fit: Fit, g: sim.Geometry):
    """Max distance (mm) between where the fit and the sheet put page points across the marks' frame."""
    pts = []
    for fx in (0, 0.25, 0.5, 0.75, 1.0):
        for fy in (0, 0.25, 0.5, 0.75, 1.0):
            pts.append((g.inset + fx * g.width, g.top + fy * g.height))
    worst = 0.0
    for p in pts:
        a = fit.at(*p)
        b = sheet.mat(*p)
        worst = max(worst, math.dist(a, b))
    return worst


def mark_errors(sheet: sim.Sheet, s: dict, g: sim.Geometry):
    """Per measured line, signed error in page mm against the true line."""
    out = {}
    px, py = sheet.page(*s["square"])
    out["sq_x"] = px - (g.inset + 2.5)
    out["sq_y"] = py - (g.top + 2.5)
    out["ubl"] = sheet.page(*s["upright_bl"])[0] - g.inset
    out["lbl"] = sheet.page(*s["level_bl"])[1] - (g.top + g.height)
    out["ltr"] = sheet.page(*s["level_tr"])[1] - g.top
    out["utr"] = sheet.page(*s["upright_tr"])[0] - (g.inset + g.width)
    return {k: round(v, 3) for k, v in out.items()}


def fit_marks(sheet: sim.Sheet, fit: Fit, g: sim.Geometry):
    """Per mark line, signed error in page mm of where ``fit`` puts it against the true line."""
    L = g.length / 2
    def off(px, py):
        x, y = sheet.page(*fit.at(px, py))
        return x - px, y - py
    out = {
        "sq_x": off(g.inset + 2.5, g.top + 2.5)[0],
        "sq_y": off(g.inset + 2.5, g.top + 2.5)[1],
        "ubl": off(g.inset, g.top + g.height - L)[0],
        "lbl": off(g.inset + L, g.top + g.height)[1],
        "ltr": off(g.inset + g.width - L, g.top)[1],
        "utr": off(g.inset + g.width, g.top + L)[0],
    }
    return {k: round(v, 3) for k, v in out.items()}


def final(res, sheet, frame, fit):
    """The fit that cuts, when the registration passed: its error, replacing the survey's."""
    if fit is None:
        return
    res["err_survey"], res["marks_survey"] = res["err"], res["marks"]
    res["err"] = round(truth_errors(sheet, fit, sheet.g), 3)
    res["marks"] = fit_marks(sheet, fit, sheet.g)


def run(sheet: sim.Sheet, frame: Frame, placement: bool = True, expected_at=None, checks=None):
    """The registration as driver.cut runs it for --register sensor: placement, flatness, survey+fit+
    judge, check_a2. Returns a dict: outcome (pass | refused | crash), stage, err (max fit error),
    marks (per-line errors), msg."""
    log = FakeLog()
    s = FakeSession(sheet)
    g = sheet.g
    f = replace(frame, paper_at=expected_at if expected_at is not None else frame.paper_at)
    res = {"outcome": None, "stage": None, "err": None, "marks": None, "msg": None, "reads": 0}
    stage = "placement"
    try:
        if placement:
            f = driver.check_placement(s, f, log)
            stage = "flat"
            driver.check_flat(s, f, log)
        stage = "survey"
        job = Job([], f, protocol.Blade())
        # sensor_registered with lights_back: needs slot
        found = driver.sensor_registered(s, job, log, 0)
        res["outcome"] = "pass"
        fit = found.frame.fit
    except CutError as e:
        res["outcome"] = "refused"
        res["msg"] = (str(e).split("\n")[0] + " | " + str(e.detail))[:400]
        fit = None
    except Exception as e:  # noqa: BLE001
        res["outcome"] = "crash"
        res["msg"] = "".join(traceback.format_exception_only(type(e), e)).strip()[:400]
        res["tb"] = traceback.format_exc()
        fit = None
    res["stage"] = stage
    res["reads"] = s.sensor.reads
    sv = [fl for e, fl in log.events if e == "surveyed"]
    if sv:
        sv = sv[-1]
        fit2 = Fit((frame.inset, frame.top), tuple(sv["origin"]), tuple(sv["across"]), tuple(sv["down"]))
        res["err"] = round(truth_errors(sheet, fit2, g), 3)
        res["marks"] = mark_errors(sheet, sv, g)
        res["surveyed"] = sv
    final(res, sheet, frame, fit)
    res["checks"] = [fl for e, fl in log.events if e in ("check", "check_a2")]
    res["log"] = log
    res["located"] = [fl for e, fl in log.events if e == "located"]
    return res


def survey_only(sheet: sim.Sheet, frame: Frame, at):
    """survey.survey in A2_MODE from a frame placed at ``at`` (paper_at), and check_a2 on its fit."""
    log = FakeLog()
    s = FakeSession(sheet)
    f = replace(frame, paper_at=at)
    res = {"outcome": None, "err": None, "marks": None, "msg": None}
    fit = None
    try:
        job = Job([], f, protocol.Blade())
        found = driver.sensor_registered(s, job, log, 0)
        res["outcome"] = "pass"
        fit = found.frame.fit
    except CutError as e:
        res["outcome"] = "refused"
        res["msg"] = (str(e).split("\n")[0] + " | " + str(e.detail))[:400]
    except Exception as e:  # noqa: BLE001
        res["outcome"] = "crash"
        res["msg"] = "".join(traceback.format_exception_only(type(e), e)).strip()[:400]
        res["tb"] = traceback.format_exc()
    sv = [fl for e, fl in log.events if e == "surveyed"]
    if sv:
        sv = sv[-1]
        fit2 = Fit((frame.inset, frame.top), tuple(sv["origin"]), tuple(sv["across"]), tuple(sv["down"]))
        res["err"] = round(truth_errors(sheet, fit2, sheet.g), 3)
        res["marks"] = mark_errors(sheet, sv, sheet.g)
        res["surveyed"] = sv
    final(res, sheet, frame, fit)
    res["checks"] = [fl for e, fl in log.events if e in ("check", "check_a2")]
    res["log"] = log
    res["reads"] = s.sensor.reads
    return res
