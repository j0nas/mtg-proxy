import sys, collections
sys.dont_write_bytecode=True
import sim, harness as H
worst=[]; cnt=collections.Counter()
for kind in ("box","3x3"):
    g = sim.BOX_G if kind=="box" else sim.G3X3
    F = H.BOX if kind=="box" else H.F3X3
    X0, Y0 = (6.0, 3.0) if kind=="box" else (5.0, 0.0)
    x0,y0=g.inset,g.top
    cases=[]
    for d in (0.2,0.4,0.6,0.8,1.0,1.25,1.5):
        for w in (0.1,0.2,0.35):
            for R in (0.6,0.9):
                cases.append(("sq-right",[(x0+5-d-w/2,y0,x0+5-d+w/2,y0+5,R)]))
                cases.append(("sq-left",[(x0+d-w/2,y0,x0+d+w/2,y0+5,R)]))
                cases.append(("sq-bottom",[(x0,y0+5-d-w/2,x0+5,y0+5-d+w/2,R)]))
    cx,cy=x0+g.width,y0
    for off in (-0.4,-0.25,-0.1,0.0,0.1,0.25,0.4):
        for w in (0.1,0.2,0.35):
            for R in (0.6,0.9):
                cases.append(("tr-upright",[(cx+off-w/2,cy,cx+off+w/2,cy+g.length,R)]))
                cases.append(("tr-level",[(cx-g.length,cy+off-w/2,cx,cy+off+w/2,R)]))
    for name,ex in cases:
        for sig in (0.15,0.3):
            sh=sim.Sheet(g,X0=X0,Y0=Y0,theta=0.25,shear=0.2,sigma=sig,extra=ex,seed=4)
            r=H.survey_only(sh,F,(X0,Y0))
            cnt[(kind,name,r["outcome"])]+=1
            if r["outcome"]=="pass":
                m=max(abs(v) for v in r["marks"].values())
                worst.append((round(m,3),kind,name,ex[0][4],sig,[round(v,2) for v in ex[0][:4]],r["marks"]))
worst.sort(reverse=True)
for w in worst[:12]: print(w)
for k,v in sorted(cnt.items()): print(k,v)
