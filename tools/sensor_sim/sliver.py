"""C2: what own_search measures across a faint leg with a sharp glare edge along it, and across a leg
with an unprinted streak: centre error and width."""
import sys
sys.dont_write_bytecode = True
import numpy as np
import sim
from mtgproxy.cameo import survey
g = sim.G3X3
cx, cy = sim.corners(g)["bottom-left"]
L = g.length / 2
rows = []
def run(sh, label):
    def read(t):  # across the level leg (y varies) at x = cx + L, page = mat (X0=Y0=0, theta 0)
        return sh.read(t, cx + L)
    got = survey.own_search(read, cy + 0.3, 2.0, survey.LEG_WIDTH, survey.LEG_EDGE)
    if got is None:
        rows.append((label, None, None)); return
    rows.append((label, round(got.centre - cy, 3), round(got.width, 3), round(got.paper - got.ink)))
for faint in (0.55, 0.65, 0.7, None):
    for amp in (200, 300):
        for off in np.arange(-0.6, 0.61, 0.05):
            o = sim.step(cy + off, "y", 0, amp)
            sh = sim.Sheet(g, X0=0, Y0=0, theta=0, shear=0, stretch=(0, 0), sigma=0.25, offset=o, faint={"bottom-left": faint} if faint else {}, seed=7, noise=0, jitter=0)
            run(sh, ("glare", faint, amp, round(off, 2)))
for d in (-0.4, -0.25, -0.1, 0.0, 0.1, 0.25, 0.4):
    for w in (0.1, 0.2, 0.35):
        for R in (0.6, 0.9):
            sh = sim.Sheet(g, X0=0, Y0=0, theta=0, shear=0, stretch=(0, 0), sigma=0.15, extra=[(cx, cy + d - w / 2, cx + g.length, cy + d + w / 2, R)], seed=7, noise=0, jitter=0)
            run(sh, ("streak", d, w, R))
bad = [r for r in rows if r[1] is not None and abs(r[1]) > 0.2]
print("measured, |err| > 0.2:", len(bad), "of", len(rows))
for r in sorted(rows, key=lambda r: -abs(r[1] or 0))[:40]: print(r)
ok = [r for r in rows if r[1] is not None and abs(r[1]) <= 0.1]
print("widths where |err| <= 0.1: min", min(r[2] for r in ok), "max", max(r[2] for r in ok))
print("widths where |err| > 0.25:", sorted(r[2] for r in rows if r[1] is not None and abs(r[1]) > 0.25))
