import sys
sys.dont_write_bytecode=True
import numpy as np
import sim, harness as H
for kind in ("3x3","box"):
    g = sim.BOX_G if kind=="box" else sim.G3X3
    F = H.BOX if kind=="box" else H.F3X3
    X0, Y0 = (6.0, 3.0) if kind=="box" else (5.0, 0.0)
    for pouch in ("border","band"):
        line=[]
        for turn in np.arange(-1.0,1.01,0.1):
            shear=0.2
            theta=turn+shear  # Fit.turn() = theta - shear (the down vector's angle)
            sh=sim.Sheet(g,X0=X0,Y0=Y0,theta=theta,shear=shear,pouch=pouch,pouch_margin=3.0,edge_line=(1.0,0.3),seed=1)
            r=H.survey_only(sh,F,(X0,Y0))
            ft=r.get("surveyed",{}).get("turn")
            line.append(f"{turn:+.1f}:{'P' if r['outcome']=='pass' else 'R'}{'' if ft is None else ''}")
        print(kind,pouch," ".join(line))
