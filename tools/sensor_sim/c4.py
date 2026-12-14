"""C4: glare over the square. (a) a glare patch over the square ending d mm past it, survey only and
with the placement; (b) a sharp glare edge across the square's middle."""
import sys, collections
sys.dont_write_bytecode = True
import sim, harness as H
res = collections.Counter(); bad = []
for kind in ("box", "3x3"):
    g = sim.BOX_G if kind == "box" else sim.G3X3
    F = H.BOX if kind == "box" else H.F3X3
    X0, Y0 = (6.0, 3.0) if kind == "box" else (5.0, 0.0)
    mx, my = g.inset + 2.5, g.top + 2.5
    for d in (1.0, 1.5, 2.0, 2.5, 3.0, 3.5):
        for amp in (200, 300):
            for gain in (0.45, 0.6):
                o = sim.disc(mx, my, 2.575 + d, amp, soft=0.3)
                for placement in (False, True):
                    sh = sim.Sheet(g, X0=X0, Y0=Y0, theta=0.2, shear=0.2, sigma=0.25, offset=o, gain=sim.const(gain), seed=7)
                    r = H.run(sh, F, expected_at=(X0, Y0)) if placement else H.survey_only(sh, F, (X0, Y0))
                    key = ("a", "placement" if placement else "survey", r["outcome"])
                    res[key] += 1
                    if r["outcome"] != "pass" or (r["err"] or 0) > 0.2:
                        bad.append((kind, "patch", d, amp, gain, placement, r["outcome"], r["err"], (r["msg"] or "")[:150]))
    for ax in ("x", "y"):
        for amp in (250, 350):
            for gain in (0.8, 1.0):
                for at in (2.0, 2.5, 3.0):
                    for flip in (False, True):
                        lo, hi = (amp, 0) if flip else (0, amp)
                        o = sim.step((g.inset if ax == "x" else g.top) + at, ax, lo, hi)
                        sh = sim.Sheet(g, X0=X0, Y0=Y0, theta=0.2, shear=0.2, sigma=0.25, offset=o, gain=sim.const(gain), seed=7)
                        r = H.survey_only(sh, F, (X0, Y0))
                        res[("b", r["outcome"])] += 1
                        if r["outcome"] != "pass" or (r["err"] or 0) > 0.2:
                            bad.append((kind, "edge", ax, at, amp, gain, flip, r["outcome"], r["err"], (r["msg"] or "")[:150]))
print(res)
for b in bad: print(b)
