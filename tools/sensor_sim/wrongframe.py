"""The wrong-frame suite on the independent model: the check after the fit (driver.check_a2) given the
right fit, one mark's line misfound by 0.75-2 mm on either axis, or the whole frame shifted, on in-spec
random sheets (conds.spec_sheet). A wrong frame must be refused (a single misfind naming that mark); the
right one must pass."""
import sys, random, collections
from dataclasses import replace
sys.dont_write_bytecode = True
import sim, harness as H, conds
from mtgproxy.cameo import driver, survey
from mtgproxy.cameo.session import Fit

N = int(sys.argv[1]) if len(sys.argv) > 1 else 40
LINES = {"square x": ("top-left", 0), "square y": ("top-left", 1), "bl x": ("bottom-left", 0), "bl y": ("bottom-left", 1),
         "tr x": ("top-right", 0), "tr y": ("top-right", 1)}

def points(sh, g):
    L = g.length / 2
    m = sh.mat
    return {"square x": list(m(g.inset, g.top + 2.5)), "square y": list(m(g.inset + 2.5, g.top)),
            "bl x": list(m(g.inset, g.top + g.height - L)), "bl y": list(m(g.inset + L, g.top + g.height)),
            "tr y": list(m(g.inset + g.width - L, g.top)), "tr x": list(m(g.inset + g.width, g.top + L))}

def fit_of(F, p):
    return survey.fit_lines(F, tuple(p["square x"]), tuple(p["square y"]), tuple(p["bl x"]), tuple(p["bl y"]), tuple(p["tr y"]), tuple(p["tr x"]))

def check(sh, F, fit):
    s = H.FakeSession(sh)
    log = H.FakeLog()
    from mtgproxy.cameo.session import CutError
    try:
        out = driver.check_a2(s, replace(F, fit=fit), log)
    except CutError as e:  # a reading past the head's reach stopped it (the code before 2026-12-14)
        return [f"stop: {e}"], log
    refused = out if isinstance(out, list) else out.refused
    return [str(r) for r in refused], log

res = collections.Counter(); bad = []
rng = random.Random(7)
for i in range(N):
    kind = "box" if i % 2 == 0 else "3x3"
    g, sh, ex = conds.spec_sheet(rng, kind, 9000 + i)
    F = H.BOX if kind == "box" else H.F3X3
    p0 = points(sh, g)
    failed, log = check(sh, F, fit_of(F, p0))
    res[("right fit", "pass" if not failed else "refused")] += 1
    if failed: bad.append((i, kind, "right fit refused", failed[:2]))
    for which, (mark, ax) in LINES.items():
        for d in (0.75, -0.75, 1.0, -1.0, 1.5, -1.5, 2.0, -2.0):
            p = {k: list(v) for k, v in p0.items()}
            p[which][ax] += d
            failed, _ = check(sh, F, fit_of(F, p))
            named = {f.split(",")[0] for f in failed} | ({mark} if any(f.startswith("stop") for f in failed) else set())
            ok = bool(failed) and mark in named
            res[("one misfound", "refused" if failed else "PASSED", "named" if mark in named else "")] += 1
            if not failed: bad.append((i, kind, which, d, "passed"))
    for dx, dy in ((0.75, 0), (-0.75, 0), (0, 0.75), (0, -0.75), (1, 1), (2, 0), (0, -2)):
        p = {k: [v[0] + dx, v[1] + dy] for k, v in p0.items()}
        failed, _ = check(sh, F, fit_of(F, p))
        res[("frame shifted", "refused" if failed else "PASSED")] += 1
        if not failed: bad.append((i, kind, "shift", dx, dy, "passed"))
for k, v in sorted(res.items()): print(k, v)
for b in bad[:30]: print(b)
