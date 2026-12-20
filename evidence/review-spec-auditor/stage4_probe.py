"""Spec-Auditor probes for stage-4 (stage-4.md). Run: python3 stage4_probe.py <app.py path>"""
import json, os, subprocess, sys, tempfile, time, urllib.request, urllib.error
APP = sys.argv[1]
tmp = tempfile.mkdtemp(); port = 19100 + os.getpid() % 300
env = dict(os.environ, PORT=str(port), STATE_PATH=tmp+"/s.json", IDEM_PATH=tmp+"/i.jsonl")
srv = subprocess.Popen([sys.executable, APP], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
K = [0]
def call(m, p, b=None, tok="O"):
    K[0] += 1
    h = {"Authorization": "Bearer "+tok, "Content-Type": "application/json", "Idempotency-Key": "p%d" % K[0]}
    req = urllib.request.Request("http://127.0.0.1:%d%s" % (port, p), method=m,
          data=None if b is None else json.dumps(b).encode(), headers=h)
    try:
        with urllib.request.urlopen(req) as r:
            raw = r.read(); return r.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")
try:
    for _ in range(100):
        try: urllib.request.urlopen("http://127.0.0.1:%d/health" % port); break
        except Exception: time.sleep(0.1)
    deps = [{"deployment_id": "d%d" % i, "team_id": "t1", "criticality": 3, "windows": [0,1,2,3,4,5,6]} for i in range(2)]
    assert call("POST", "/_test/reset", {"teams": [{"team_id": "t1", "token": "T1"}], "deployments": deps,
                "feed_token": "F", "scanner_token": "S", "ops_token": "O"})[0] == 204
    for v in ("1.0.0", "1.1.0", "2.0.0"):
        call("POST", "/releases", {"package": "lib", "version": v, "day": 0}, "F")
    print("publish A1 day2:", call("POST", "/advisories", {"advisory_id": "A1", "package": "lib",
          "ranges": [{"introduced": "1.0.0", "fixed": "1.1.0"}], "severity": 50, "likelihood": 10, "day": 2}, "F")[0])
    print("scan d0 day3 1.0.0:", call("POST", "/deployments/d0/scans", {"day": 3, "packages": [{"package": "lib", "version": "1.0.0"}]}, "S")[0])
    print("scan d1 day3 1.0.0:", call("POST", "/deployments/d1/scans", {"day": 3, "packages": [{"package": "lib", "version": "1.0.0"}]}, "S")[0])
    # exploited: since validation (spec: integer 0..day, else 422)
    for body in ({"day": 5, "since": -1}, {"day": 5, "since": 6}, {"day": 5, "since": "2"}, {"day": 5, "since": 1.5}):
        print("exploited", body, "->", call("POST", "/advisories/A1/exploited", body, "F")[0], "(want 422)")
    print("exploited since 1 before publication 2 ->", call("POST", "/advisories/A1/exploited", {"day": 5, "since": 1}, "F")[0], "(want 409)")
    print("exploited since 2 ->", call("POST", "/advisories/A1/exploited", {"day": 5, "since": 2}, "F")[0], "(want 200)")
    print("exploited again ->", call("POST", "/advisories/A1/exploited", {"day": 6}, "F")[0], "(want 409 already_exploited)")
    # acceptance
    print("accept until<day ->", call("POST", "/acceptances", {"deployment_id": "d0", "advisory_id": "A1", "until": 4, "day": 6}, "O")[0], "(want 422)")
    print("accept unknown adv ->", call("POST", "/acceptances", {"deployment_id": "d0", "advisory_id": "ZZ", "until": 9, "day": 6}, "O")[0], "(want 409 not_exposed)")
    print("accept unknown dep ->", call("POST", "/acceptances", {"deployment_id": "dX", "advisory_id": "A1", "until": 9, "day": 6}, "O")[0], "(want 404)")
    print("accept by other team ->", call("POST", "/acceptances", {"deployment_id": "d0", "advisory_id": "A1", "until": 9, "day": 6}, "T1")[0], "(want 404 unless t1 owns d0)")
    print("accept ok ->", call("POST", "/acceptances", {"deployment_id": "d0", "advisory_id": "A1", "until": 9, "day": 6}, "O")[0], "(want 201)")
    # withdrawal and withdrawn errors
    print("withdraw ->", call("POST", "/advisories/A1/withdrawal", {"day": 8}, "F")[0], "(want 200)")
    print("amend withdrawn ->", call("POST", "/advisories/A1/amendments", {"day": 9, "severity": 70}, "F")[0], "(want 409 withdrawn)")
    print("exploited withdrawn ->", call("POST", "/advisories/A1/exploited", {"day": 9}, "F")[0], "(want 409 withdrawn)")
    # known validation
    print("known without as_of ->", call("GET", "/exposures?known=5")[0], "(want 422)")
    print("known > accepted ->", call("GET", "/exposures?as_of=6&known=99")[0], "(want 422)")
    print("known < as_of ->", call("GET", "/exposures?as_of=6&known=5")[0], "(want 422)")
    print("known ok ->", call("GET", "/exposures?as_of=6&known=8")[0], "(want 200)")
    print("summary known ok ->", call("GET", "/summary?as_of=6&known=8")[0], "(want 200)")
    # late scan window
    print("scan d1 day 20 ->", call("POST", "/deployments/d1/scans", {"day": 20, "packages": [{"package": "lib", "version": "1.0.0"}]}, "S")[0])
    print("late scan day 6 (accepted 20, window 14) ->", call("POST", "/deployments/d0/scans", {"day": 6, "packages": [{"package": "lib", "version": "1.0.0"}]}, "S")[0], "(want 200)")
    print("late scan day 5 ->", call("POST", "/deployments/d0/scans", {"day": 5, "packages": [{"package": "lib", "version": "1.0.0"}]}, "S")[0], "(want 409 stale_time)")
finally:
    srv.kill()
