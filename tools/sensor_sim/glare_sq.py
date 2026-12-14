import sys
sys.dont_write_bytecode=True
import sim, harness as H
stats=[]
for kind in ("box","3x3"):
  g = sim.BOX_G if kind=="box" else sim.G3X3
  F = H.BOX if kind=="box" else H.F3X3
  X0, Y0 = (6.0, 3.0) if kind=="box" else (5.0, 0.0)
  for amp in (200,250,300):
    for rad in (0.8,1.0,1.2):
      for cx_off in (4.7,5.0,5.3):
        o=sim.disc(g.inset+cx_off, g.top+2.5, rad, amp, soft=0.15)
        for gain in (0.6,1.0):
          sh=sim.Sheet(g,X0=X0,Y0=Y0,theta=0.2,shear=0.2,sigma=0.25,offset=o,gain=sim.const(gain),seed=7)
          r=H.survey_only(sh,F,(X0,Y0))
          stats.append((r["outcome"], r["err"]))
          if r["outcome"]=="pass" and abs(r["marks"]["sq_x"])>0.2:
              print(kind,"glare +%d r=%.1f at x0+%.1f gain %.1f"%(amp,rad,cx_off,gain),"sq_x",r["marks"]["sq_x"],"fit err",r["err"],"survey err",r.get("err_survey"))

import collections
print(collections.Counter(o for o, _ in stats), "worst passing err", max((e for o, e in stats if o == "pass"), default=None))
