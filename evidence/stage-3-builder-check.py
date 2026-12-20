"""Play generated stage-3 quarters (standard, shared and staggered bundle profiles) against
the stage-3 service over HTTP, audit them with the harness world, and report loss and the
slowest request. Usage: stage-3-builder-check.py [--largest] [seed ...]"""
from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys
import time

import httpx

TEST_DIR = "/workspace/dark-factory-work/harness/challenges/exposure/test"
sys.path.insert(0, TEST_DIR)

import world_3 as sim  # noqa: E402

STAGE3 = "/workspace/dark-factory-work/exposure-submission/stage-3"
PORT = int(os.environ.get("CHECK_PORT", "8093"))
ONLY = os.environ.get("CHECK_PROFILE")
BASE_URL = f"http://127.0.0.1:{PORT}"


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    seeds = [int(s) for s in args] or [1, 2]
    largest = "--largest" in sys.argv
    state_dir = f"/tmp/exposure-state-s3-{PORT}"
    pathlib.Path(state_dir).mkdir(exist_ok=True)
    env = {**os.environ, "PORT": str(PORT), "STATE_PATH": f"{state_dir}/state.json",
           "IDEM_PATH": f"{state_dir}/idempotency.jsonl"}
    proc = subprocess.Popen([sys.executable, "-u", "app.py"], cwd=STAGE3, env=env,
                            stdout=open(f"{state_dir}/server.log", "w"), stderr=subprocess.STDOUT)
    try:
        for _ in range(300):
            try:
                if httpx.get(f"{BASE_URL}/health", timeout=2).status_code == 200:
                    break
            except httpx.HTTPError:
                pass
            time.sleep(0.1)
        rows = []
        for profile in [p for p in sim.PROFILES if ONLY in (None, p)]:
            for seed in seeds:
                sizes = sim.largest(profile) if largest else {}
                quarter = sim.make_quarter(seed, profile=profile, **sizes)
                http = sim.Http(BASE_URL)
                row = {"profile": profile, "seed": seed, "largest": largest}
                try:
                    world = sim.World(quarter, http, 3)
                    world.play()
                    sim.audit(world)
                    row["loss"] = world.result.loss
                except Exception as error:  # pylint: disable=broad-exception-caught
                    row["broke"] = f"{type(error).__name__}: {error}"[:400]
                row["slowest_seconds"] = round(http.slowest, 3)
                row["truncated_plans"] = open(f"{state_dir}/server.log").read().count("truncated")
                http.close()
                rows.append(row)
                print(json.dumps(row), flush=True)
    finally:
        proc.terminate()


if __name__ == "__main__":
    main()
