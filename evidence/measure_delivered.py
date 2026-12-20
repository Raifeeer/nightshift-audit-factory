"""Run the delivered stage-1 service as a subprocess and play the same generated quarters
against it and against the §14 reference, recording the outcome for the ledger."""
from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys
import time

import httpx

TEST_DIR = "/workspace/dark-factory-work/harness/challenges/exposure/test"
REF_DIR = "/workspace/dark-factory-work/exposure-submission/evidence/reference"
sys.path.insert(0, TEST_DIR)
sys.path.insert(0, REF_DIR)

import world_1 as sim  # noqa: E402
from policy14_service import Policy14  # noqa: E402

STAGE1 = "/workspace/dark-factory-work/exposure-submission/stage-1"
PORT = 8091
BASE_URL = f"http://127.0.0.1:{PORT}"


def play(service, quarter):
    try:
        world = sim.World(quarter, service, 1)
        world.play()
        sim.audit(world)
        return {"loss": world.result.loss,
                "slowest_seconds": round(getattr(service, "slowest", 0.0), 3),
                "calls": getattr(service, "calls", 0)}
    except Exception as error:  # pylint: disable=broad-exception-caught
        return {"loss": None,
                "slowest_seconds": round(getattr(service, "slowest", 0.0), 3),
                "calls": getattr(service, "calls", 0),
                "broke": f"{type(error).__name__}: {error}"[:300]}


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    seeds = [int(s) for s in args] or [1, 2, 3, 4, 5]
    largest = "--largest" in sys.argv
    sizes = (dict(deployments=300, teams=20, packages=100, advisories=600, days=180)
             if largest else dict(deployments=200, teams=8, packages=60,
                                  advisories=400, days=90))
    state_dir = "/tmp/exposure-state"
    pathlib.Path(state_dir).mkdir(exist_ok=True)
    env = {**os.environ, "PORT": str(PORT), "STATE_PATH": f"{state_dir}/state.json",
           "IDEM_PATH": f"{state_dir}/idempotency.jsonl"}
    proc = subprocess.Popen([sys.executable, "-u", "app.py"], cwd=STAGE1, env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        deadline = time.monotonic() + 30
        while True:
            try:
                if httpx.get(f"{BASE_URL}/health", timeout=2).status_code == 200:
                    break
            except httpx.HTTPError:
                pass
            if time.monotonic() > deadline:
                raise RuntimeError("service did not become healthy")
            time.sleep(0.1)
        http = sim.Http(BASE_URL)
        rows = []
        for seed in seeds:
            quarter = sim.make_quarter(seed, **sizes)
            ref = play(Policy14(), quarter)
            delivered = play(http, quarter)
            start, loss = ref["loss"], delivered["loss"]
            gap = round(100 * (start - loss) / start, 3) if start and loss is not None else None
            rows.append({"seed": seed, "sizes": sizes, "reference_loss": start,
                         "reference": ref, "delivered": delivered, "loss": loss,
                         "gap_closed": gap})
        http.close()
        print(json.dumps(rows, indent=2))
        losses = [r["loss"] for r in rows if r["loss"] is not None]
        refs = [r["reference_loss"] for r in rows]
        print(f"\nmean reference loss {sum(refs)/len(refs):.1f} | "
              f"mean delivered loss {sum(losses)/len(losses):.1f} | "
              f"mean gap closed {sum(r['gap_closed'] for r in rows)/len(rows):.2f}%")
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()


if __name__ == "__main__":
    main()
