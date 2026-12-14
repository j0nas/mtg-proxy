import sys, math
sys.dont_write_bytecode=True
import sim, harness as H
from mtgproxy.cameo import survey
res=[]
for theta in (0.25,0.3,0.39,0.45,0.52):
  for shear in (0.02,0.05,0.07,0.1):
    for dx in (2.1,2.2,2.4):
      for R in (0.6,0.75,0.85):
        g=sim.G3X3
        X0,Y0=5.0,0.0
        bx,by=g.inset+dx, g.top+g.height-g.length/2
        r=0.4
        sh=sim.Sheet(g,X0=X0,Y0=Y0,theta=theta,shear=shear,stretch=(0.0,0.0013),sigma=0.25,extra=[(bx-r,by-r,bx+r,by+r,R)],seed=5)
        out=H.survey_only(sh,H.F3X3,(X0,Y0))
        res.append((theta,shear,dx,R,out["outcome"],out["err"],out["marks"]))
        if out["outcome"]=="pass" and out["err"]>0.5:
            print("WRONG PASS theta",theta,"shear",shear,"speck +",dx,"mm R",R,"err",out["err"],out["marks"])
import collections
print(collections.Counter((o[4], (o[5] or 0)>0.5) for o in res))
