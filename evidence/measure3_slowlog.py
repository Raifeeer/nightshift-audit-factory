"""Run delivered side only on the largest shared quarter, logging every request over 0.4 s. Usage: measure3_slowlog.py --base-url URL --profile P SEED"""
import sys, time
sys.path.insert(0, "/workspace/dark-factory-work/harness/challenges/exposure/test")
import world_3 as sim
a = sys.argv[1:]
url = a[a.index("--base-url")+1]; prof = a[a.index("--profile")+1]; seed = int(a[-1])
q = sim.make_quarter(seed, profile=prof, **sim.largest(prof))
svc = sim.Http(url)
orig = svc._timed
def timed(method, path, **kw):
    t = time.monotonic()
    try:
        return orig(method, path, **kw)
    finally:
        d = time.monotonic() - t
        if d > 0.4:
            body = kw.get("json") or {}
            print("SLOW", round(d, 3), method, path, "day", body.get("day"), "slots", body.get("slots"), flush=True)
svc._timed = timed
try:
    w = sim.World(q, svc, 3); w.play(); sim.audit(w)
    print("OK loss", w.result.loss, "slowest", round(svc.slowest, 3))
except Exception as e:
    print("BROKE", type(e).__name__, e, "slowest", round(svc.slowest, 3))
