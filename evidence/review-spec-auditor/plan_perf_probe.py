#!/usr/bin/env python3
"""Worst-case data-volume latency probe for stage-1 Exposure.

Builds a clean image and populates a state that is inside every §2 data-volume
maximum: 1 team (<=20), 300 deployments, 30 packages (<=100), 10 releases per
package = 300 releases (<=3,000), 600 advisories, 30 packages per deployment,
day 0 (<=180 days). Every deployment runs every package at 1.0.0 and every
package has 20 open advisories, giving 300 * 600 = 180,000 open exposures.
Reports per-request latencies against the 1 s limit.
"""
from __future__ import annotations

import argparse
import pathlib
import sys
import time

sys.path.insert(0, "/workspace/dark-factory-work/harness")
import httpx  # noqa: E402
from harness import docker_driver as dd  # noqa: E402

LIMIT = 1.0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", default="/workspace/dark-factory-work/exposure-submission/stage-1")
    ap.add_argument("--fixed", default="1.9.0",
                    help="advisory fixed version; 1.9.0 is released and closes all, "
                         "5.0.0 is unreleased so no advisory has a closer")
    args = ap.parse_args()

    image = container = None
    try:
        image = dd.build_image(str(pathlib.Path(args.repo)))
        container, base_url, _ = dd.start_service(image, mode=dd.HOST)
        t0 = time.perf_counter()
        dd.wait_healthy(base_url, timeout=60.0, container=container)
        print(f"boot_healthy={time.perf_counter() - t0:.3f}s")
        c = httpx.Client(base_url=base_url.rstrip("/"), timeout=120.0)
        seq = [0]
        last = {"elapsed": 0.0, "label": "", "status": None}

        def post(path, token, body):
            seq[0] += 1
            started = time.perf_counter()
            resp = c.post(path, json=body, headers={
                "Authorization": f"Bearer {token}", "Idempotency-Key": f"k{seq[0]}"})
            last.update(elapsed=time.perf_counter() - started, label=path,
                        status=resp.status_code)
            return resp

        teams = [{"team_id": "t1", "token": "team-token-t1"}]
        deps = [{"deployment_id": f"d{i:03}", "team_id": "t1", "criticality": 3,
                 "windows": list(range(7))} for i in range(300)]
        feed, scanner, ops = "feed-token", "scanner-token", "ops-token"
        started = time.perf_counter()
        r = c.post("/_test/reset", json={"teams": teams, "deployments": deps,
                                         "feed_token": feed, "scanner_token": scanner,
                                         "ops_token": ops}, timeout=10.0)
        print(f"reset status={r.status_code} elapsed={time.perf_counter() - started:.3f}s")
        assert r.status_code == 204

        pkgs = [f"p{i:02}" for i in range(30)]
        max_setup = (0.0, "")
        for p in pkgs:
            for j in range(10):
                r = post("/releases", feed, {"package": p, "version": f"1.{j}.0", "day": 0})
                assert r.status_code == 201, (r.status_code, r.text[:100])
                if last["elapsed"] > max_setup[0]:
                    max_setup = (last["elapsed"], last["label"])
        for a in range(600):
            p = pkgs[a % 30]
            r = post("/advisories", feed, {
                "advisory_id": f"A{a:04}", "package": p,
                "ranges": [{"introduced": "1.0.0", "fixed": args.fixed}],
                "severity": 50, "likelihood": 100, "day": 0})
            assert r.status_code == 201, (r.status_code, r.text[:100])
            if last["elapsed"] > max_setup[0]:
                max_setup = (last["elapsed"], last["label"])
        for i in range(300):
            r = post(f"/deployments/d{i:03}/scans", scanner, {
                "day": 0,
                "packages": [{"package": p, "version": "1.0.0"} for p in pkgs]})
            assert r.status_code == 200, (r.status_code, r.text[:100])
            if last["elapsed"] > max_setup[0]:
                max_setup = (last["elapsed"], last["label"])
        print(f"setup=max_request_latency={max_setup[0]:.3f}s ({max_setup[1]})")

        failed = False
        for method, path, token, body in [
            ("GET", "/summary", ops, None),
            ("GET", "/exposures?limit=500", ops, None),
            ("POST", "/plans", ops, {"day": 0, "slots": 36}),
            ("GET", "/summary", ops, None),
        ]:
            started = time.perf_counter()
            if method == "GET":
                resp = c.get(path, headers={"Authorization": f"Bearer {token}"})
            else:
                resp = post(path, token, body)
            elapsed = time.perf_counter() - started
            ok = elapsed <= LIMIT
            failed = failed or not ok
            print(f"{method} {path} status={resp.status_code} elapsed={elapsed:.3f}s "
                  f"within_limit={ok}")
        print(f"scenario fixed={args.fixed} data_volume=300deployments/30packages/"
              f"300releases/600advisories/30packages_per_deployment/day0; "
              f"open_exposures=180000")
        print(f"within_all_request_limits={not failed}")
        c.close()
        return 0 if not failed else 1
    finally:
        if container:
            dd.stop(container)
        if image:
            dd.remove_image(image)


if __name__ == "__main__":
    raise SystemExit(main())
