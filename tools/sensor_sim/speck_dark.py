"""C1 extended: a speck of print beside each leg, dark or pale, on its survey row, at 1.6-2.6 mm from the
leg, both sides; the outcome must never be a pass more than 0.35 mm off."""
import sys, collections
sys.dont_write_bytecode = True
import sim, harness as H
res = collections.Counter(); worst = []
for kind in ("3x3", "box"):
    g = sim.BOX_G if kind == "box" else sim.G3X3
    F = H.BOX if kind == "box" else H.F3X3
    X0, Y0 = (6.0, 3.0) if kind == "box" else (5.0, 0.0)
    L = g.length / 2
    legs = {
        "bl-upright": lambda d: (g.inset + d, g.top + g.height - L),
        "bl-level": lambda d: (g.inset + L, g.top + g.height + d),
        "tr-upright": lambda d: (g.inset + g.width + d, g.top + L),
        "tr-level": lambda d: (g.inset + g.width - L, g.top + d),
    }
    for leg, pos in legs.items():
        for d in (-2.6, -2.2, -1.8, 1.8, 2.2, 2.6):
            for R in (0.12, 0.3, 0.6):
                for theta in (-0.5, 0.3):
                    bx, by = pos(d)
                    r = 0.4
                    sh = sim.Sheet(g, X0=X0, Y0=Y0, theta=theta, shear=0.05, stretch=(0.0, 0.0013), sigma=0.25,
                                   extra=[(bx - r, by - r, bx + r, by + r, R)], seed=5)
                    out = H.survey_only(sh, F, (X0, Y0))
                    bad = out["outcome"] == "pass" and (out["err"] or 0) > 0.35
                    res[(kind, out["outcome"], "WRONG" if bad else "")] += 1
                    if bad or out["outcome"] == "crash":
                        worst.append((kind, leg, d, R, theta, out["outcome"], out["err"], out["marks"], (out["msg"] or "")[:160]))
print(res)
for w in worst: print(w)
