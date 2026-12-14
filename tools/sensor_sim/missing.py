import sys, collections
sys.dont_write_bytecode=True
import sim, harness as H
res=collections.Counter(); bad=[]
for kind in ("box","3x3"):
    g = sim.BOX_G if kind=="box" else sim.G3X3
    F = H.BOX if kind=="box" else H.F3X3
    X0, Y0 = (6.0, 3.0) if kind=="box" else (5.0, 0.0)
    sh0=sim.Sheet.__new__(sim.Sheet); sh0.g=g; sh0.spread=0.06
    rects={ (n,p):r for n,p,r in sim.Sheet.mark_rects(sh0)}
    for miss in [("top-left","square"),("top-right","upright"),("top-right","level"),("bottom-left","upright"),("bottom-left","level"),("top-right","both"),("bottom-left","both")]:
        er=[]
        for (n,p),r in rects.items():
            if n==miss[0] and (miss[1]=="both" or p==miss[1]): er.append(r)
        # erase only the leg's free part (not the corner shared with the other leg)
        for pouch in ("border","band"):
            for turn in (-0.6,-0.3,0.0,0.3,0.6):
                for shear in (0.05,0.2,0.35):
                    sh=sim.Sheet(g,X0=X0,Y0=Y0,theta=turn+shear,shear=shear,pouch=pouch,erase=er,seed=2)
                    r=H.survey_only(sh,F,(X0,Y0))
                    res[(r["outcome"])]+=1
                    if r["outcome"]!="refused": bad.append((kind,miss,pouch,turn,shear,r["outcome"],r["err"],r["marks"],r["msg"]))
print(res)
for b in bad: print(b)
