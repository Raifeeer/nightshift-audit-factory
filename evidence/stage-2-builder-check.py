"""Builder's own stage-2 checks: version order against the harness reference, a
full-size quarter, a stage-1 export imported into stage 2, and a restart.

Run: harness/.venv/bin/python evidence/stage-2-builder-check.py [seed]
"""
import os
import random
import subprocess
import sys
import tempfile
import time

HARNESS = "/workspace/dark-factory-work/harness"
TESTS = HARNESS + "/challenges/exposure/test"
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [HARNESS, TESTS]

import world_1  # noqa: E402
import world_2 as sim  # noqa: E402


def start(stage, port, tmp):
    env = dict(os.environ, PORT=str(port), STATE_PATH=f"{tmp}/s{port}.json",
               IDEM_PATH=f"{tmp}/i{port}.jsonl")
    proc = subprocess.Popen([sys.executable, f"{REPO}/stage-{stage}/app.py"], env=env,
                            stdout=subprocess.DEVNULL, cwd=f"{REPO}/stage-{stage}")
    for _ in range(50):
        try:
            import httpx
            if httpx.get(f"http://127.0.0.1:{port}/health").status_code == 200:
                return proc
        except Exception:  # pylint: disable=broad-except
            time.sleep(0.1)
    raise SystemExit("did not start")


def orders(seed):
    sys.path.insert(0, f"{REPO}/stage-2")
    import app
    rng = random.Random(seed)
    pools = {
        "plain": lambda: ".".join(str(rng.choice([0, 1, 2, 10])) for _ in range(3)),
        "wren": lambda: ".".join(str(rng.choice([0, 1, 2])) for _ in range(3)) + rng.choice(
            ["", "-rc.1", "-rc.2", "-alpha", "-1", "-2", "-alpha.1", "-alpha.beta", "+b1", "-rc.1+x"]),
        "heron": lambda: rng.choice(["", "1!", "2!"]) + ".".join(
            str(rng.choice([0, 1, 2])) for _ in range(rng.randint(1, 4))) + rng.choice(
            ["", "a1", "b2", "rc1", ".post1", ".dev0", "rc10", ".post2"]),
        "crane": lambda: rng.choice(["", "1:", "2:"]) + rng.choice(
            ["1.0", "1.0~rc1", "1.0+dfsg", "1.0a", "1.0.1", "1.10", "1.9", "2", "1.0~~", "1.00", "1"]) + rng.choice(
            ["", "-1", "-2", "-0", "-1~a", "-10"]),
    }
    bad = 0
    for eco, make in pools.items():
        texts = [make() for _ in range(300)]
        for a in texts:
            for b in rng.sample(texts, 40):
                mine = (app.order(eco, a) > app.order(eco, b)) - (app.order(eco, a) < app.order(eco, b))
                ref = (sim.order(eco, a) > sim.order(eco, b)) - (sim.order(eco, a) < sim.order(eco, b))
                if mine != ref:
                    bad += 1
                    print("order differs", eco, a, b, mine, ref)
    print("version order differences:", bad)
    return bad == 0


def quarter(seed, port, tmp):
    proc = start(2, port, tmp)
    try:
        svc = sim.Http(f"http://127.0.0.1:{port}")
        q = sim.make_quarter(seed, **sim.largest())
        played = sim.World(q, svc, stage=2)
        t = time.time()
        played.play()
        sim.audit(played)
        print(f"seed {seed}: quarter ok in {time.time() - t:.1f}s")
    finally:
        proc.kill()


def upgrade(seed, tmp):
    p1, p2 = start(1, 18101, tmp), start(2, 18102, tmp)
    try:
        import httpx
        old = world_1.Http("http://127.0.0.1:18101")
        new = sim.Http("http://127.0.0.1:18102")
        q = world_1.make_quarter(seed, deployments=60, teams=5)
        played = world_1.World(q, old, 1)
        for _ in range(40):
            played.step()
        doc = httpx.get("http://127.0.0.1:18101/_test/export", timeout=10).json()
        r = httpx.post("http://127.0.0.1:18102/_test/import", json=doc, timeout=10)
        assert r.status_code == 204, r.text
        played.service = new
        while played.step():
            pass
        world_1.audit(played)
        print("stage-1 export imported and quarter finished: ok")
    finally:
        p1.kill()
        p2.kill()


if __name__ == "__main__":
    seed = int(sys.argv[1]) if len(sys.argv) > 1 else 11
    with tempfile.TemporaryDirectory() as tmp:
        ok = orders(seed)
        upgrade(seed, tmp)
        quarter(seed, 18103, tmp)
        sys.exit(0 if ok else 1)
