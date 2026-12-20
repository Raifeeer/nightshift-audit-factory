"""Builder's own conformance checks for stage-1 clauses the shipped sample does not cover."""
import json
import os
import signal
import subprocess
import sys
import tempfile
import time

import httpx

APP = "/workspace/dark-factory-work/exposure-submission/stage-1/app.py"
PORT = 18099
BASE = f"http://127.0.0.1:{PORT}"

FAILURES = []
CHECKS = 0
client = None


def check(name, cond, detail=""):
    global CHECKS
    CHECKS += 1
    if not cond:
        FAILURES.append(f"{name}: {detail}")
        print(f"FAIL {name}: {detail}")
    else:
        print(f"ok   {name}")


def err_body(resp):
    try:
        return resp.json()["error"]["code"]
    except Exception:
        return None


def reset(body):
    return client.post("/_test/reset", json=body, timeout=10)


def post(token, path, body, key):
    return client.post(path, json=body, headers={
        "Authorization": f"Bearer {token}", "Idempotency-Key": key})


def get(token, path):
    return client.get(path, headers={"Authorization": f"Bearer {token}"})


FLEET = {
    "teams": [{"team_id": "t1", "token": "tt1"}, {"team_id": "t2", "token": "tt2"}],
    "deployments": [
        {"deployment_id": "d1", "team_id": "t1", "criticality": 3, "windows": [0, 3]},
        {"deployment_id": "d2", "team_id": "t2", "criticality": 5, "windows": [1]},
    ],
    "feed_token": "ft", "scanner_token": "st", "ops_token": "ot",
}


def group_auth_and_validation():
    reset(FLEET)
    # auth
    r = client.get("/summary")
    check("missing token 401", r.status_code == 401 and err_body(r) == "unauthenticated")
    r = client.get("/summary", headers={"Authorization": "Bearer nope"})
    check("unknown token 401", r.status_code == 401)
    r = client.get("/summary", headers={"Authorization": "Bearer ft"})
    check("feed not ops 403", r.status_code == 403 and err_body(r) == "forbidden")
    r = get("tt1", "/deployments/d1")
    check("team own 200", r.status_code == 200)
    r = get("tt2", "/deployments/d1")
    check("team other 404", r.status_code == 404)

    # release validation (all day 0, no advance)
    r = post("ft", "/releases", {"package": "libz", "version": "1.0.0", "day": 0}, "k1")
    check("release 201", r.status_code == 201)
    r = post("ft", "/releases", {"package": "libz", "version": "1.0.0", "day": 0}, "k2")
    check("already_released 409", r.status_code == 409 and err_body(r) == "already_released")
    r = post("ft", "/releases", {"package": "libz", "version": "01.0.0", "day": 0}, "k3")
    check("leading zero version 422", r.status_code == 422)
    r = post("ft", "/releases", {"package": "LibZ", "version": "1.0.0", "day": 0}, "k4")
    check("uppercase package 422", r.status_code == 422)
    r = post("ft", "/releases", {"package": "libz", "version": "1.0.0", "day": 0, "x": 1}, "k5")
    check("unknown field 422", r.status_code == 422)
    r = post("ft", "/releases", {"package": "libz", "version": "1.0.0", "day": -1}, "k6")
    check("negative day 422", r.status_code == 422)
    r = post("ft", "/releases", {"package": "libz", "version": "1.0.0"}, "k7")
    check("missing day 422", r.status_code == 422)
    r = post("ft", "/releases", {"package": "libz", "version": "1.0"}, "k8")
    check("bad version 422", r.status_code == 422)

    # stale_time
    r = post("ft", "/releases", {"package": "libz", "version": "2.0.0", "day": 5}, "k9")
    check("release day5 201", r.status_code == 201)
    r = post("ft", "/releases", {"package": "libz", "version": "2.1.0", "day": 3}, "k10")
    check("stale_time 409", r.status_code == 409 and err_body(r) == "stale_time")


def group_advisory_scan_plan():
    reset(FLEET)
    # releases for libz
    post("ft", "/releases", {"package": "libz", "version": "1.0.0", "day": 0}, "a1")
    post("ft", "/releases", {"package": "libz", "version": "2.0.0", "day": 0}, "a2")

    adv = {"advisory_id": "A1", "package": "libz",
           "ranges": [{"introduced": "1.0.0", "fixed": "2.0.0"}],
           "severity": 75, "likelihood": 100, "day": 0}
    r = post("ft", "/advisories", adv, "a3")
    check("advisory 201", r.status_code == 201)
    r = post("ft", "/advisories", adv, "a4")
    check("already_exists 409", r.status_code == 409 and err_body(r) == "already_exists")
    bad = dict(adv, advisory_id="A2", ranges=[{"introduced": "2.0.0", "fixed": "1.0.0"}])
    r = post("ft", "/advisories", bad, "a5")
    check("introduced>=fixed 422", r.status_code == 422)

    r = post("ft", "/advisories/A1/exploited", {"day": 1}, "a6")
    check("exploited 200", r.status_code == 200)
    r = post("ft", "/advisories/A1/exploited", {"day": 1}, "a7")
    check("already_exploited 409", r.status_code == 409 and err_body(r) == "already_exploited")
    r = post("ft", "/advisories/NO/exploited", {"day": 1}, "a8")
    check("exploited unknown 404", r.status_code == 404)

    r = post("st", "/deployments/d1/scans",
             {"day": 2, "packages": [{"package": "libz", "version": "1.0.0"}]}, "a9")
    check("scan 200", r.status_code == 200, f"got {r.status_code} {r.text[:200]}")
    r = post("st", "/deployments/d1/scans",
             {"day": 2, "packages": [{"package": "libz", "version": "9.9.9"}]}, "a10")
    check("unknown_release 409", r.status_code == 409 and err_body(r) == "unknown_release")
    r = post("st", "/deployments/d1/scans",
             {"day": 2, "packages": [
                 {"package": "libz", "version": "1.0.0"},
                 {"package": "libz", "version": "2.0.0"}]}, "a11")
    check("duplicate package 422", r.status_code == 422)

    r = get("ot", "/exposures")
    check("exposures 1", len(r.json()["exposures"]) == 1)

    # plan: d1 windows [0,3], day 3 in window; exposure A1 on libz 1.0.0, closes at 2.0.0
    r = post("ot", "/plans", {"day": 3, "slots": 1}, "a12")
    check("plan 201", r.status_code == 201)
    plan = r.json()["plan"]
    check("plan upgrade target", plan["upgrades"] == [
        {"deployment_id": "d1", "package": "libz", "version": "2.0.0"}])
    r = post("ot", "/plans", {"day": 3, "slots": 1}, "a13")
    check("already_planned 409", r.status_code == 409 and err_body(r) == "already_planned")

    # summary
    r = get("ot", "/summary")
    s = r.json()
    check("summary risk exploited", s["risk"] == 3 * 75 * 10 and s["day"] == 3)


def group_idempotency_and_tokens():
    reset(FLEET)
    post("ft", "/releases", {"package": "libq", "version": "1.0.0", "day": 0}, "b1")
    r1 = post("ft", "/releases", {"package": "libq", "version": "1.1.0", "day": 0}, "rk1")
    r2 = post("ft", "/releases", {"package": "libq", "version": "1.1.0", "day": 0}, "rk1")
    check("replay same status+body", r1.status_code == r2.status_code == 201
          and r1.json() == r2.json())
    r3 = post("ft", "/releases", {"package": "libq", "version": "2.0.0", "day": 0}, "rk1")
    check("key reuse 409", r3.status_code == 409 and err_body(r3) == "idempotency_key_reuse")

    ra = post("ft", "/releases", {"package": "libq", "version": "1.0.0", "day": 0}, "rk2")
    rb = post("ft", "/releases", {"package": "libq", "version": "1.0.0", "day": 0}, "rk2")
    check("refusal replay 409", ra.status_code == rb.status_code == 409
          and ra.json() == rb.json())

    r = client.post("/releases", json={"package": "libx", "version": "1.0.0", "day": 0},
                    headers={"Authorization": "Bearer ft"})
    check("missing key 422", r.status_code == 422)

    # replay recognized before stale_time
    post("ft", "/releases", {"package": "libq", "version": "3.0.0", "day": 7}, "b2")
    ra = post("ft", "/releases", {"package": "libq", "version": "4.0.0", "day": 5}, "rk3")
    check("stale replay stored", ra.status_code == 409 and err_body(ra) == "stale_time")
    rb = post("ft", "/releases", {"package": "libq", "version": "4.0.0", "day": 5}, "rk3")
    check("stale replay returns stored", rb.status_code == 409
          and rb.json() == ra.json())

    # tokens (fresh day; the stale-replay block above advanced accepted day)
    reset(FLEET)
    post("ft", "/releases", {"package": "libq", "version": "1.0.0", "day": 0}, "b3")
    r = post("ot", "/tokens", {"role": "feed", "token": "ft2", "day": 0}, "t1")
    check("role token 200", r.status_code == 200 and r.json()["token"]["role"] == "feed")
    r = post("ft", "/releases", {"package": "liby", "version": "1.0.0", "day": 0}, "t2")
    check("old feed token 401", r.status_code == 401)
    r = post("ft2", "/releases", {"package": "liby", "version": "1.0.0", "day": 0}, "t2")
    check("new feed token 201", r.status_code == 201)
    r = post("ot", "/tokens", {"team_id": "t9", "token": "tt9", "day": 0}, "t3")
    check("unknown team 404", r.status_code == 404)
    r = post("ot", "/tokens", {"role": "feed", "token": "ft2", "day": 0}, "t4")
    check("token_taken 409", r.status_code == 409 and err_body(r) == "token_taken")
    r = post("ot", "/tokens", {"role": "ops", "token": "xx", "day": 0}, "t5")
    check("role ops 422", r.status_code == 422)

    # caller-scoped key survives rotation: store under old scanner token, rotate, replay
    rk = post("st", "/deployments/d1/scans",
              {"day": 0, "packages": [{"package": "libq", "version": "1.0.0"}]}, "scankey1")
    r = post("ot", "/tokens", {"role": "scanner", "token": "st2", "day": 0}, "t6")
    check("scanner rotate 200", r.status_code == 200)
    rk2 = post("st2", "/deployments/d1/scans",
               {"day": 0, "packages": [{"package": "libq", "version": "1.0.0"}]}, "scankey1")
    check("key survives rotation", rk.status_code == rk2.status_code == 200
          and rk.json() == rk2.json())


def group_export_import_and_pagination():
    reset(FLEET)
    # many exposures to test pagination
    for i in range(5):
        pkg = f"lib{i}"
        post("ft", "/releases", {"package": pkg, "version": "1.0.0", "day": 0}, f"c{i}a")
        post("ft", "/advisories", {
            "advisory_id": f"A{i}", "package": pkg,
            "ranges": [{"introduced": "1.0.0", "fixed": "2.0.0"}],
            "severity": 50, "likelihood": 100, "day": 0}, f"c{i}b")
    post("st", "/deployments/d1/scans", {"day": 0, "packages": [
        {"package": f"lib{i}", "version": "1.0.0"} for i in range(5)]}, "c0")

    r = get("ot", "/exposures")
    check("5 exposures", len(r.json()["exposures"]) == 5 and r.json()["has_more"] is False)

    r = get("ot", "/exposures?limit=2")
    body = r.json()
    check("limit 2", len(body["exposures"]) == 2 and body["has_more"] is True)
    first_two = body["exposures"]
    after = f"{first_two[-1]['deployment_id']}/{first_two[-1]['advisory_id']}"
    r = get("ot", f"/exposures?limit=2&after={after}")
    body2 = r.json()
    check("after pagination", len(body2["exposures"]) == 2
          and body2["exposures"][0]["advisory_id"] != first_two[-1]["advisory_id"])

    r = get("ot", "/exposures?limit=0")
    check("limit 0 -> 422", r.status_code == 422)
    r = get("ot", "/exposures?after=bad")
    check("bad after -> 422", r.status_code == 422)
    r = get("ot", "/exposures?deployment_id=zzz")
    check("unknown dep filter 404", r.status_code == 404)

    # export/import round trip preserves state
    doc = client.get("/_test/export").json()
    r2 = client.post("/_test/import", json=doc, timeout=10)
    check("import 204", r2.status_code == 204)
    r = get("ot", "/exposures")
    check("exposures survive import", len(r.json()["exposures"]) == 5)
    r = client.post("/_test/import", json={"format": "nope"}, timeout=10)
    check("import foreign 422", r.status_code == 422)


def main():
    global client
    tmp = tempfile.mkdtemp(prefix="exp-test-")
    env = dict(os.environ, STATE_PATH=os.path.join(tmp, "state.json"),
               IDEM_PATH=os.path.join(tmp, "idem.jsonl"), PORT=str(PORT))

    proc = subprocess.Popen([sys.executable, "-u", APP], env=env)
    try:
        for _ in range(100):
            try:
                if httpx.get(f"{BASE}/health", timeout=1).status_code == 200:
                    break
            except httpx.HTTPError:
                pass
            time.sleep(0.1)
        client = httpx.Client(base_url=BASE, timeout=3)

        group_auth_and_validation()
        group_advisory_scan_plan()
        group_idempotency_and_tokens()
        group_export_import_and_pagination()

        print(f"\n{CHECKS} checks, {len(FAILURES)} failures")
    finally:
        proc.send_signal(signal.SIGKILL)
        proc.wait()
    return 1 if FAILURES else 0


if __name__ == "__main__":
    sys.exit(main())
