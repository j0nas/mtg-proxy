"""Loading a logged a2 run: its events and every reading it took before its fit, in the mat's frame.
Imports the mtgproxy already on sys.path (the caller picks which checkout: ``use``)."""

import json
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
OUT = os.path.join(REPO, "output", "cut") + os.sep
SKIP = {"tx", "rx", "event"}


def use(code: str):
    """Put ``code``'s src first on sys.path and import the cameo package from it."""
    sys.path.insert(0, os.path.join(code, "src"))
    from mtgproxy.cameo import driver, sensing, session, survey

    assert survey.__file__.startswith(os.path.abspath(code)), (survey.__file__, code)
    return driver, sensing, session, survey


def frames(session):
    box = session.Frame(page_w=297, page_h=210, inset=5, width=287, height=200, length=9.4)
    sheet = session.Frame(page_w=210, page_h=297, inset=3.5, width=203, height=279, length=6.0, inset_y=9.0)
    return box, sheet


def events(path):
    out = []
    for line in open(path):
        try:
            e = json.loads(line)
        except Exception:
            continue
        if e.get("event") not in SKIP:
            out.append(e)
    return out


def runs(out=OUT):
    """Every logged run with an a2 fit: names without the .session.jsonl."""
    names = sorted(f[: -len(".session.jsonl")] for f in os.listdir(out) if f.endswith(".session.jsonl"))
    return [n for n in names if '"sensor_fit"' in open(out + n + ".session.jsonl").read()]


def points(ev, session, sensing):
    """Every logged reading of the load, (x, y, level) in the mat's frame, up to the check after the first
    fit, and where the placement put the paper (None without one)."""
    pts = []
    located = next((e for e in ev if e.get("event") == "located"), None)
    if located is None:
        return pts, None
    box, sheet = frames(session)
    at = tuple(located["paper_at"])
    init = (at[0] - located["dx"], at[1] - located["dy"])
    hunt_hit = (0.0, 0.0)
    fit = None
    surveyed = next((e for e in ev if e.get("event") == "surveyed"), None)
    for e in ev:
        k = e.get("event")
        lv = e.get("level")
        if k in ("placement", "placement paper", "locate", "hunt"):
            if k == "hunt" and not e.get("beside"):
                hunt_hit = (e["dx"], e["dy"])
            if lv is not None and "x" in e:
                pts.append((e["x"] + init[0], e["y"] + init[1], lv))
        elif k == "measure":
            if lv is not None:
                pts.append((e["x"] + init[0] + hunt_hit[0], e["y"] + init[1] + hunt_hit[1], lv))
        elif k == "quiet":
            if lv is not None:
                pts.append((e["x"] + at[0], e["y"] + at[1], lv))
        elif k in ("survey", "check_read"):
            if lv is not None:
                pts.append((e["x"], e["y"], lv))
        elif k == "sensor_fit" and surveyed is not None:
            frame = box if e["printed"][0] == 287.0 else sheet
            fit = session.Fit(
                (frame.inset, frame.top), tuple(e["origin"]), tuple(surveyed["across"]), tuple(surveyed["down"])
            )
        elif k == "check" and fit is not None and "nudged" in e:  # the TB63-shaped check of 2026-11 to 12-14

            def add(px, py, v):
                if v is not None:
                    mx, my = fit.at(px, py)
                    pts.append((mx, my, v))

            add(e["x"], e["y"], lv)
            vertical = e["what"] in ("the vertical leg", "the square")
            for k_, v in zip((-1, 1), e.get("nudged") or []):
                d = k_ * sensing.NUDGE
                add(e["x"] + d, e["y"], v) if vertical else add(e["x"], e["y"] + d, v)
            for k_, v in zip((-1, 1), e.get("sides") or []):
                d = k_ * sensing.SIDE
                add(e["x"] + d, e["y"], v) if vertical else add(e["x"], e["y"] + d, v)
        elif k == "sensor_check":
            break
    return pts, at


class Log:
    """A SessionLog stand-in that keeps every event."""

    def __init__(self):
        self.ev = []

    def __call__(self, event, **f):
        self.ev.append((event, f))

    def say(self, *a, **k):
        pass

    def warn(self, *a, **k):
        pass

    def note(self, *a, **k):
        pass
