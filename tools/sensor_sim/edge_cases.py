import sys
sys.dont_write_bytecode=True
import sim, harness as H
g=sim.G3X3
for name,kw in (("all clipped",dict(gain=sim.const(3.0))),("all dark",dict(gain=sim.const(0.1))),("no marks",dict(marks_on=False))):
    sh=sim.Sheet(g,X0=5,Y0=0,**kw)
    r=H.run(sh,H.F3X3,expected_at=(5.0,-1.75)); print(name,r["outcome"],r["stage"],(r["msg"] or "")[:160])
for X0 in (0.0,-0.4,-0.7,-1.2):
    sh=sim.Sheet(g,X0=X0,Y0=0,theta=0.1)
    r=H.run(sh,H.F3X3,expected_at=(X0,0.0)); print("laid at",X0,r["outcome"],r["stage"],r["err"],(r["msg"] or "")[:220])
