"""Stage-3 loss: Policy2 reference (no dependency awareness) vs delivered. Usage: measure3.py [--largest] [--profile P] [--base-url URL] seeds..."""
import sys
sys.path.insert(0, "/workspace/dark-factory-work/harness/challenges/exposure/test")
sys.path.insert(0, "/workspace/dark-factory-work/exposure-submission/evidence/reference")
import world_3 as sim
from policy2_service import Policy2
a = sys.argv[1:]
url = a[a.index("--base-url") + 1] if "--base-url" in a else None
prof = a[a.index("--profile") + 1] if "--profile" in a else "standard"
sizes = sim.largest(prof) if "--largest" in a else {}
for s in [int(x) for x in a if x.isdigit()] or [1]:
    q = sim.make_quarter(s, profile=prof, **sizes)
    out = {}
    for name, svc in (("ref", Policy2()),) + ((("delivered", sim.Http(url)),) if url else ()):
        try:
            w = sim.World(q, svc, 3); w.play(); sim.audit(w)
            out[name] = (w.result.loss, round(getattr(svc, "slowest", 0), 2))
        except Exception as e:
            out[name] = f"BROKE {type(e).__name__}: {str(e)[:200]}"
    print(prof, s, out, flush=True)
