"""Summarise a model_replay.py --json file: how far each replayed fit moved from the one the load logged
(the survey's, and with --check the one that would cut: through each mark's middle measure), the
check's verdicts, the readings, and with a second file the change between the two replays.

usage: python tools/replay/summary.py new.json [old.json]"""
import json, math, sys, statistics as st, collections
A = json.load(open(sys.argv[1]))
B = {r["run"]: r for r in json.load(open(sys.argv[2]))} if len(sys.argv) > 2 else None
cut = [r for r in A if r["cut"]]
print(len(A), "runs,", len(cut), "cut")
def q(v, p): v = sorted(v); return v[min(len(v) - 1, int(p * len(v)))]
for name, rs in (("cut", cut), ("not cut", [r for r in A if not r["cut"]])):
    fit = [r for r in rs if r.get("new")]
    chk = collections.Counter("no fit" if not r.get("new") else ("check passes" if not r.get("check") else "check refuses") for r in rs)
    print(name, len(rs), dict(chk))
    mv = [max(r["moved"]) for r in fit]
    if mv: print("  survey fit's corners moved vs logged fit: median %.3f p90 %.3f max %.3f" % (st.median(mv), q(mv, .9), max(mv)))
    rf = [max(r["refit_moved"]) for r in fit if r.get("refit_moved")]
    if rf: print("  cut fit's corners moved vs logged fit:    median %.3f p90 %.3f max %.3f" % (st.median(rf), q(rf, .9), max(rf)))
    d = sorted((round(max(r["refit_moved"]) - max(r["moved"]), 3), r["run"]) for r in fit if r.get("refit_moved"))
    if d: print("  cut fit less survey fit, largest:", d[-3:], "smallest:", d[:3])
    for r in rs:
        if not r.get("new"): print("   NOFIT", r["run"], (r["err"] or "")[:160])
        elif r.get("check"): print("   REFUSED", r["run"], r["check"][:3])
reads = [r["survey_reads"] for r in A if r.get("survey_reads")]
print("survey readings median", st.median(reads), "p90", q(reads, .9), "max", max(reads))
cr = [sum(r["check_reads"].values()) for r in A if r.get("check_reads")]
if cr: print("check readings median", st.median(cr), "p90", q(cr, .9), "max", max(cr))
if B:
    d = []
    for r in A:
        o = B.get(r["run"])
        if r.get("new") and o and o.get("new"):
            d.append((max(abs(r["new"]["width"] - o["new"]["width"]), abs(r["new"]["height"] - o["new"]["height"])), max(r["moved"]), max(o["moved"]), r["run"], r["cut"]))
    dd = [x[0] for x in d]
    c = sorted((max(math.dist(p, q) for p, q in zip(r["refit"]["corners"], B[r["run"]]["refit"]["corners"])), r["run"], r["cut"])
               for r in A if r.get("refit", {}).get("corners") and B.get(r["run"], {}).get("refit", {}).get("corners"))
    if c:
        cc = [x[0] for x in c]
        print("cut fit's corners vs other replay's (%d runs): median %.3f p90 %.3f max %.3f" % (len(c), st.median(cc), q(cc, .9), max(cc)))
        cut_c = [x[0] for x in c if x[2]]
        if cut_c: print("  runs that cut (%d): max %.3f" % (len(cut_c), max(cut_c)), "largest:", c[-3:])
    print("width/height change vs other replay: median %.3f p90 %.3f max %.3f" % (st.median(dd), q(dd, .9), max(dd)))
    for x in sorted(d, reverse=True)[:12]: print("  ", x)
