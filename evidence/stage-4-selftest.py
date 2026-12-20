"""Stage 4 self-test: start the service, exercise the new rules, and check that the
incrementally kept exposures equal a from-scratch rebuild after random requests.
Run: python3 evidence/stage-4-selftest.py"""
import json, os, random, subprocess, sys, tempfile, time, urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
tmp = tempfile.mkdtemp()
port = 18700 + os.getpid() % 200
env = dict(os.environ, PORT=str(port), STATE_PATH=tmp + "/s.json", IDEM_PATH=tmp + "/i.jsonl")
import atexit
srv = subprocess.Popen([sys.executable, ROOT + "/stage-4/app.py"], env=env,
                       stdout=subprocess.DEVNULL)
T = {"feed": "F", "scanner": "S", "ops": "O", "t1": "T1"}
n = [0]

import itertools
CNT = itertools.count()
LOG = []

def call(method, path, body=None, tok="O"):
    n[0] += 1
    h = {"Authorization": "Bearer " + tok, "Content-Type": "application/json",
         "Idempotency-Key": "k%d" % n[0]}
    req = urllib.request.Request("http://127.0.0.1:%d%s" % (port, path), method=method,
                                 data=None if body is None else json.dumps(body).encode(),
                                 headers=h)
    try:
        with urllib.request.urlopen(req) as r:
            raw = r.read()
            if method == "POST" and not path.startswith("/_test"):
                LOG.append((path, body, tok))
            return r.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())

atexit.register(lambda: srv.kill())
for _ in range(100):
    try:
        urllib.request.urlopen("http://127.0.0.1:%d/health" % port); break
    except Exception:
        time.sleep(0.1)

def reset(ndep=4):
    deps = [{"deployment_id": "d%d" % i, "team_id": "t1", "criticality": 3, "windows": [0, 1, 2, 3, 4, 5, 6]}
            for i in range(ndep)]
    s, _ = call("POST", "/_test/reset", {"teams": [{"team_id": "t1", "token": "T1"}],
                "deployments": deps, "feed_token": "F", "scanner_token": "S", "ops_token": "O"})
    assert s == 204

def ok(r, code, msg=""):
    assert r[0] == code, (msg, r)
    return r[1]

def exps(q=""):
    return ok(call("GET", "/exposures" + q), 200)["exposures"]

reset(2)
for v in ("1.0.0", "1.1.0", "1.2.0", "2.0.0"):
    ok(call("POST", "/releases", {"package": "lib", "version": v, "day": 0}, "F"), 201)
ok(call("POST", "/advisories", {"advisory_id": "A1", "package": "lib", "ranges": [{"introduced": "1.0.0", "fixed": "1.1.0"}], "severity": 50, "likelihood": 10, "day": 2}, "F"), 201)
ok(call("POST", "/deployments/d0/scans", {"day": 3, "packages": [{"package": "lib", "version": "1.0.0"}]}, "S"), 200)
ok(call("POST", "/deployments/d1/scans", {"day": 20, "packages": [{"package": "lib", "version": "1.0.0"}]}, "S"), 200)
# late scan for d0 at day 8: moves to 1.2.0 -> exposure closes at 8 ... then replaced by a later scan
ok(call("POST", "/deployments/d0/scans", {"day": 8, "packages": [{"package": "lib", "version": "1.2.0"}]}, "S"), 200)
assert call("POST", "/deployments/d0/scans", {"day": 5, "packages": []}, "S")[0] == 409  # 12 -> ok? day 5 >= 20-14=6? no: stale
print("late scan ok; current:", [(e["deployment_id"], e["opened_day"]) for e in exps()])
cur = exps()
assert [(e["deployment_id"], e["opened_day"]) for e in cur] == [("d1", 20)], cur
past = exps("?as_of=5")
assert [(e["deployment_id"], e["opened_day"], e["fix_by"]) for e in past] == [("d0", 3, 93)], past
# amendment: severity 95 -> fix_by 7 days
a = ok(call("POST", "/advisories/A1/amendments", {"day": 21, "severity": 95}, "F"), 200)["advisory"]
assert a["amended_day"] == 21 and a["severity"] == 95 and a["withdrawn_day"] is None
assert exps()[0]["fix_by"] == 27 and exps("?as_of=20")[0]["fix_by"] == 20 + 90
# known: before the amendment (known=20 means requests accepted before first day>20 request)
k = exps("?as_of=20&known=20")
assert k[0]["fix_by"] == 110, k
assert call("GET", "/exposures?known=20")[0] == 422
assert call("GET", "/exposures?as_of=20&known=19")[0] == 422
# acceptance
r = ok(call("POST", "/acceptances", {"deployment_id": "d1", "advisory_id": "A1", "until": 40, "day": 22}, "O"), 201)
assert r["acceptance"]["from"] == 22
e = exps()[0]
assert e["accepted_until"] == 40 and not e["overdue"], e
assert call("POST", "/acceptances", {"deployment_id": "d0", "advisory_id": "A1", "until": 40, "day": 22}, "O")[0] == 409
assert call("POST", "/acceptances", {"deployment_id": "zz", "advisory_id": "A1", "until": 40, "day": 22}, "O")[0] == 404
s = ok(call("GET", "/summary"), 200)
assert s["risk"] == 0, s
# exploited with since
ok(call("POST", "/advisories/A1/exploited", {"day": 30, "since": 25}, "F"), 200)
assert call("POST", "/advisories", {"advisory_id": "A2", "package": "lib", "ranges": [{"introduced": None, "fixed": None}], "severity": 1, "likelihood": 1, "day": 30}, "F")[0] == 201
assert call("POST", "/advisories/A2/exploited", {"day": 31, "since": 29}, "F")[0] == 409
assert call("POST", "/advisories/A2/exploited", {"day": 31, "since": 40}, "F")[0] == 422
assert exps("?as_of=26")[0]["exploited"] is True
# withdrawal
ok(call("POST", "/advisories/A1/withdrawal", {"day": 32}, "F"), 200)
assert call("POST", "/advisories/A1/withdrawal", {"day": 33}, "F")[0] == 409
assert call("POST", "/advisories/A1/amendments", {"day": 33, "severity": 1}, "F")[0] == 409
assert [x["advisory_id"] for x in exps()] == ["A2", "A2"], exps()
print("scenario ok")

# random consistency: incremental state vs from-scratch rebuild
sys.path.insert(0, ROOT + "/stage-4")
random.seed(int(sys.argv[1]) if len(sys.argv) > 1 else 1)
SCENARIO_LEN = len(LOG)
reset(3)
vers = ["1.%d.0" % i for i in range(6)]
for v in vers:
    ok(call("POST", "/releases", {"package": "p", "version": v, "day": 0}, "F"), 201)
day, aid = 1, 0
for step in range(60):
    c = random.random()
    if c < 0.5:
        d = random.choice([day, day, max(0, day - random.randint(1, 16))])
        pk = [] if random.random() < .2 else [{"package": "p", "version": random.choice(vers)}]
        call("POST", "/deployments/d%d/scans" % random.randrange(3), {"day": d, "packages": pk}, "S")
    elif c < 0.7:
        aid += 1
        i = random.randrange(5)
        call("POST", "/advisories", {"advisory_id": "A%d" % aid, "package": "p", "ranges": [{"introduced": vers[i], "fixed": vers[i + 1]}], "severity": random.randrange(100), "likelihood": 1, "day": day}, "F")
    elif c < 0.85 and aid:
        i = random.randrange(5)
        call("POST", "/advisories/A%d/amendments" % random.randint(1, aid), {"day": day, "ranges": [{"introduced": vers[i], "fixed": vers[i + 1]}], "severity": random.randrange(100)}, "F")
    elif aid:
        call("POST", "/advisories/A%d/withdrawal" % random.randint(1, aid), {"day": day}, "F")
    day += random.randint(0, 3)
    ok(call("GET", "/health"), 200) if False else None
exp = json.loads(urllib.request.urlopen(urllib.request.Request("http://127.0.0.1:%d/_test/export" % port)).read())
os.environ.update(env)
import app
app.STATE.update(exp["state"])
bad = 0
for d_id, dep in app.STATE["deployments"].items():
    inc_open = dict(app.STATE["exposures"].get(d_id, {}))
    inc_closed = sorted(map(tuple, app.STATE["closed"].get(d_id, [])))
    app.rebuild_deployment(d_id)
    inc_closed = [c for c in inc_closed if c[1] < c[2]]
    if inc_open != app.STATE["exposures"][d_id] or inc_closed != sorted(map(tuple, app.STATE["closed"][d_id])):
        bad += 1
        print("MISMATCH", d_id, inc_open, app.STATE["exposures"][d_id], inc_closed, sorted(map(tuple, app.STATE["closed"][d_id])))
print("consistency", "FAILED" if bad else "ok", "(%d requests)" % n[0])
# known: replay the accepted prefix on a second server and compare
ordered = [x for x in LOG if True]
# LOG holds every 2xx POST in order, after the last reset
start = max(i for i, x in enumerate(LOG) if False) if False else 0
def days(x):
    return x[1]["day"]
port2 = port + 300
env2 = dict(env, PORT=str(port2), STATE_PATH=tmp + "/s2.json", IDEM_PATH=tmp + "/i2.jsonl")
srv2 = subprocess.Popen([sys.executable, ROOT + "/stage-4/app.py"], env=env2, stdout=subprocess.DEVNULL)
atexit.register(lambda: srv2.kill())
time.sleep(1)
def call2(method, path, body=None, tok="O"):
    h = {"Authorization": "Bearer " + tok, "Content-Type": "application/json", "Idempotency-Key": "x%d" % next(CNT)}
    req = urllib.request.Request("http://127.0.0.1:%d%s" % (port2, path), method=method,
                                 data=None if body is None else json.dumps(body).encode(), headers=h)
    try:
        with urllib.request.urlopen(req) as r:
            raw = r.read(); return r.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())
# the log since the last reset: find the second reset by the scenario count
accepted = [x for x in LOG][SCENARIO_LEN:]
hi = max(days(x) for x in accepted)
nbad = 0
for known in sorted(set(random.sample(range(0, hi + 1), min(6, hi + 1)))):
    cut = next((i for i, x in enumerate(accepted) if days(x) > known), len(accepted))
    deps = [{"deployment_id": "d%d" % i, "team_id": "t1", "criticality": 3, "windows": [0, 1, 2, 3, 4, 5, 6]} for i in range(3)]
    call2("POST", "/_test/reset", {"teams": [{"team_id": "t1", "token": "T1"}], "deployments": deps, "feed_token": "F", "scanner_token": "S", "ops_token": "O"})
    for v in vers:
        call2("POST", "/releases", {"package": "p", "version": v, "day": 0}, "F")
    for path, body, tok in accepted[:cut]:
        if path != "/releases":
            r2 = call2("POST", path, body, tok)
            assert r2[0] in (200, 201), (path, body, r2)
    for as_of in range(max(0, known - 3), known + 1):
        want = call2("GET", "/exposures?as_of=%d" % as_of)[1]
        if "error" in want:
            continue  # the prefix never reached that day
        got = call("GET", "/exposures?as_of=%d&known=%d" % (as_of, known))[1]
        if want != got:
            nbad += 1
            print("KNOWN MISMATCH", known, as_of, want, got)
print("known", "FAILED" if nbad else "ok")
srv2.kill()
srv.kill()
sys.exit(1 if bad or nbad else 0)
