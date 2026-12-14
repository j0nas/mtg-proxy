import sys
sys.dont_write_bytecode=True
import numpy as np
import sim, harness as H
best={}
for kind,mark,part in (("3x3","bottom-left","level"),("box","top-right","upright")):
    g = sim.BOX_G if kind=="box" else sim.G3X3
    F = H.BOX if kind=="box" else H.F3X3
    X0, Y0 = (6.0, 3.0) if kind=="box" else (5.0, 0.0)
    cx,cy=sim.corners(g)[mark]
    k={"level":"lbl","upright":"ubl"}[part] if mark=="bottom-left" else {"level":"ltr","upright":"utr"}[part]
    for faint in (0.55,0.65,0.7):
      for gainv in (0.6,1.0):
        for amp in (200,300):
          for off in np.arange(-0.6,0.01,0.05):
            o = sim.step(cy+off,"y",0,amp) if part=="level" else sim.step(cx+off,"x",0,amp)
            sh=sim.Sheet(g,X0=X0,Y0=Y0,theta=0.2,shear=0.2,sigma=0.25,offset=o,gain=sim.const(gainv),faint={mark:faint},seed=7)
            r=H.survey_only(sh,F,(X0,Y0))
            e=None if not r["marks"] else r["marks"][k]
            if r["outcome"]=="pass":
                key=(kind,faint,gainv,amp)
                if key not in best or abs(e)>abs(best[key][0]): best[key]=(e,round(off,2),r["err"])
for key,v in sorted(best.items()): print(key,"worst passing leg error",round(v[0],3),"glare edge at",v[1],"fit err",v[2])
