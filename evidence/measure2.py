"""Stage-2 loss: Policy2 reference vs optional delivered service. Usage: measure2.py [--largest] [--base-url URL] seeds..."""
import sys
sys.path.insert(0, "/workspace/dark-factory-work/harness/challenges/exposure/test")
sys.path.insert(0, "/workspace/dark-factory-work/exposure-submission/evidence/reference")
import world_2 as sim
from policy2_service import Policy2
LARGEST = dict(deployments=300, teams=20, packages=100, advisories=600, days=180)
args = sys.argv[1:]
url = args[args.index("--base-url") + 1] if "--base-url" in args else None
seeds = [int(a) for a in args if a.isdigit()] or [1, 2, 3]
sizes = LARGEST if "--largest" in args else {}
for s in seeds:
    q = sim.make_quarter(s, **sizes)
    out = {}
    for name, svc in (("ref", Policy2()),) + ((("delivered", sim.Http(url)),) if url else ()):
        try:
            w = sim.World(q, svc, 2); w.play(); sim.audit(w); out[name] = w.result.loss
        except Exception as e:
            out[name] = f"BROKE {type(e).__name__}: {str(e)[:200]}"
    print(s, out, flush=True)
