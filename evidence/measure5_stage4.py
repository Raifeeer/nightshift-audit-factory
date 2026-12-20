"""Stage-4 check: delivered service vs world_4 simulator (rules via world_4.audit, loss, slowest request).
Usage: measure5_stage4.py --base-url URL --profile P [--largest] SEED..."""
import sys
sys.path.insert(0, "/workspace/dark-factory-work/harness/challenges/exposure/test")
import world_3
import world_4 as sim
a = sys.argv[1:]
url = a[a.index("--base-url") + 1]
prof = a[a.index("--profile") + 1]
sizes = sim.largest(prof) if "--largest" in a else {}
for s in [int(x) for x in a if x.isdigit()]:
    q = sim.make_quarter(s, profile=prof, **sizes)
    svc = world_3.Http(url)
    try:
        w = sim.World(q, svc, 4); w.play(); sim.audit(w)
        out = (w.result.loss, round(getattr(svc, "slowest", 0), 3))
    except Exception as e:
        out = f"BROKE {type(e).__name__}: {str(e)[:300]}"
    print(prof, s, out, flush=True)
