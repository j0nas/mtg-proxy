"""Summarise a sweep directory: passes, refusals, crashes, error stats of passes, wrong passes."""
import json, glob, collections, sys, statistics as st
d = sys.argv[1]
R = [json.loads(l) for f in sorted(glob.glob(d + "/sweep_spec_sheet_*.jsonl")) for l in open(f)]
print(len(R), "sheets", dict(collections.Counter(r["outcome"] for r in R)), dict(collections.Counter((r["kind"], r["outcome"]) for r in R)))
errs = sorted(r["err"] for r in R if r["outcome"] == "pass" and r["err"] is not None)
if errs:
    q = lambda p: errs[min(len(errs) - 1, int(p * len(errs)))]
    print(f"pass err (max over frame) median {st.median(errs):.3f} p90 {q(0.9):.3f} worst {errs[-1]:.3f}; >0.2: {sum(e>0.2 for e in errs)} >0.35: {sum(e>0.35 for e in errs)} >0.5: {sum(e>0.5 for e in errs)}")
reads = sorted(r["reads"] for r in R if r["outcome"] == "pass")
if reads: print("reads per passing sheet median", st.median(reads), "p90", reads[int(0.9*len(reads))], "max", reads[-1])
msgs = collections.Counter()
for r in R:
    if r["outcome"] == "refused":
        msgs[(r["kind"], r["stage"], (r["msg"] or "").split("|")[0][:90])] += 1
for k, v in msgs.most_common(): print(v, k)
for r in R:
    if r["outcome"] == "pass" and (r["err"] or 0) > 0.35: print("PASS-OFF", r["i"], r["kind"], r["err"], r["marks"])
    if r["outcome"] == "crash": print("CRASH", r["i"], r["msg"])
