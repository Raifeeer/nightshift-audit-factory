"""Restart persistence: state and idempotency must survive SIGKILL."""
import os, subprocess, sys, time, tempfile, signal
import httpx

APP = "/workspace/dark-factory-work/exposure-submission/stage-1/app.py"
PORT = 18110
BASE = f"http://127.0.0.1:{PORT}"

def start(tmp):
    env = dict(os.environ, STATE_PATH=tmp + "/s.json", IDEM_PATH=tmp + "/i.jsonl",
               PORT=str(PORT))
    return subprocess.Popen([sys.executable, "-u", APP], env=env)

def wait():
    for _ in range(200):
        try:
            if httpx.get(f"{BASE}/health", timeout=1).status_code == 200:
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.1)

def main():
    tmp = tempfile.mkdtemp()
    p = start(tmp)
    try:
        wait()
        c = httpx.Client(base_url=BASE, timeout=3)
        fleet = {"teams": [{"team_id": "t1", "token": "tt1"}],
                 "deployments": [{"deployment_id": "d1", "team_id": "t1",
                                  "criticality": 3, "windows": [0, 3]}],
                 "feed_token": "ft", "scanner_token": "st", "ops_token": "ot"}
        assert c.post("/_test/reset", json=fleet).status_code == 204
        h = {"Authorization": "Bearer ft", "Idempotency-Key": "rkey1"}
        r = c.post("/releases", json={"package": "libz", "version": "1.0.0", "day": 0},
                   headers=h)
        assert r.status_code == 201, r.text
    finally:
        p.send_signal(signal.SIGKILL)
        p.wait()

    # restart
    p = start(tmp)
    try:
        wait()
        c = httpx.Client(base_url=BASE, timeout=3)
        # release survived
        r = c.get("/advisories/doesnotexist", headers={"Authorization": "Bearer ot"})
        # check accepted day and release persisted via idempotency replay
        r = c.post("/releases", json={"package": "libz", "version": "1.0.0", "day": 0},
                   headers={"Authorization": "Bearer ft", "Idempotency-Key": "rkey1"})
        assert r.status_code == 201, f"replay after restart: {r.status_code} {r.text}"
        # a new release with same version should be already_released (proving state persisted)
        r = c.post("/releases", json={"package": "libz", "version": "1.0.0", "day": 0},
                   headers={"Authorization": "Bearer ft", "Idempotency-Key": "rkey2"})
        assert r.status_code == 409 and r.json()["error"]["code"] == "already_released", r.text
        print("restart persistence OK: idempotency replayed, release state survived SIGKILL")
    finally:
        p.send_signal(signal.SIGKILL)
        p.wait()

if __name__ == "__main__":
    main()
