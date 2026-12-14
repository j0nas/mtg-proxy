import sys, random, json, time
sys.dont_write_bytecode=True
import sim, harness as H, conds
GEN=sys.argv[3] if len(sys.argv)>3 else "spec_sheet"
N=int(sys.argv[1]); start=int(sys.argv[2]) if len(sys.argv)>2 else 0
import os
out=open(os.path.join(os.environ.get("OUT","."),f"sweep_{GEN}_{start}.jsonl"),"w")
t0=time.time()
for i in range(start,start+N):
    rng=random.Random(i)
    kind="box" if i%2==0 else "3x3"
    g,sh,ex=getattr(conds,GEN)(rng,kind,i)
    F=H.BOX if kind=="box" else H.F3X3
    r=H.run(sh,F,expected_at=ex)
    rec={"i":i,"kind":kind,"outcome":r["outcome"],"stage":r["stage"],"err":r["err"],"marks":r["marks"],"msg":r["msg"],"reads":r["reads"],
         "X0":round(sh.X0,2),"Y0":round(sh.Y0,2),"theta":round(sh.theta,2),"pouch":sh.pouch,"faint":sh.faint,"shear":round(sh.shear,3)}
    if r["outcome"]=="crash": rec["tb"]=r["tb"]
    out.write(json.dumps(rec)+"\n"); out.flush()
print("done",N,time.time()-t0)
