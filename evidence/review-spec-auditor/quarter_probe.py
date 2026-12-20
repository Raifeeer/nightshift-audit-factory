#!/usr/bin/env python3
"""Independent large-quarter probe for stage-1 Exposure.

Plays one seeded quarter at the spec's maximum data volume through the harness's
world model against a freshly built container, checking rule conformance with
world_1.audit and reporting the slowest request.
"""
from __future__ import annotations

import argparse
import pathlib
import sys
import time

sys.path.insert(0, "/workspace/dark-factory-work/harness")
sys.path.insert(0, "/workspace/dark-factory-work/harness/challenges/exposure/test")
from harness import docker_driver as dd  # noqa: E402
import world_1 as sim  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", default="/workspace/dark-factory-work/exposure-submission/stage-1")
    ap.add_argument("--seed", type=int, default=20261220)
    ap.add_argument("--small", action="store_true")
    args = ap.parse_args()

    if args.small:
        size = {"deployments": 50, "teams": 8, "packages": 30, "advisories": 100, "days": 30}
    else:
        size = {"deployments": 300, "teams": 20, "packages": 100, "advisories": 600, "days": 180}

    image = container = None
    try:
        image = dd.build_image(str(pathlib.Path(args.repo)))
        container, base_url, _ = dd.start_service(image, mode=dd.HOST)
        t0 = time.perf_counter()
        dd.wait_healthy(base_url, timeout=60.0, container=container)
        boot = time.perf_counter() - t0
        quarter = sim.make_quarter(args.seed, **size)
        service = sim.Http(base_url)
        try:
            world = sim.World(quarter, service)
            start = time.perf_counter()
            world.play()
            sim.audit(world)
            elapsed = time.perf_counter() - start
            print(f"seed={args.seed} size={size}")
            print(f"boot_healthy={boot:.3f}s play={elapsed:.3f}s calls={service.calls} "
                  f"slowest={service.slowest:.3f}s days={world.result.days} loss={world.result.loss}")
            print("audit=pass")
            ok = service.slowest <= sim.REQUEST_LIMIT
            print(f"within_request_limit={ok}")
            if not ok:
                return 1
        finally:
            service.close()
        return 0
    finally:
        if container:
            dd.stop(container)
        if image:
            dd.remove_image(image)


if __name__ == "__main__":
    raise SystemExit(main())
