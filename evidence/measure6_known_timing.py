"""Stage-4 timing: GET /exposures and GET /summary with `known`, 300 deployments.
Plays world_4 (standard, seed 2003) for N days on a fresh bare server, then times reads."""
import sys, time
sys.path.insert(0, "/workspace/dark-factory-work/harness/challenges/exposure/test")
import httpx, world_3
import world_4 as sim
url, days = sys.argv[1], int(sys.argv[2])
q = sim.make_quarter(2003, deployments=300, profile="standard")
svc = world_3.Http(url)
w = sim.World(q, svc, 4)
for _ in range(days):
    w.step()
tok = next(iter(w.team_tokens.values()))
ops = q["reset"]["ops_token"]
cur = w.day - 1
print(f"played {days} days, current as_of={cur}, deployments=300", flush=True)
cases = [("exposures", cur, None), ("exposures", cur, cur), ("exposures", cur - 10, cur - 5),
         ("summary", cur, None), ("summary", cur, cur), ("summary", cur - 10, cur - 5)]
c = httpx.Client(base_url=url, timeout=10)
for path, asof, known in cases:
    params = {"as_of": asof}
    if known is not None:
        params["known"] = known
    auth = ops if path == "summary" else tok
    t = time.monotonic(); r = c.get(f"/{path}", params=params, headers={"Authorization": f"Bearer {auth}"}); el = time.monotonic() - t
    print(f"GET /{path} as_of={asof} known={known} status={r.status_code} time={el:.3f}s", flush=True)
