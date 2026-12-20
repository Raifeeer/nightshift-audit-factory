"""Measure stage-1 service loss against the §14 starting policy.

Plays the same generated quarters against the reference starting policy (in-process,
`reference/policy14_service.py`) and against the delivered service (over HTTP), and records
the outcome, the reference outcome, the share of the gap closed, the slowest response
against the 1 s limit, and any rule the run broke.

Usage:
    python measure.py                     # reference only, prints a table
    python measure.py --base-url URL      # also play the delivered service
    python measure.py --base-url URL --seeds 1 2 3 --largest
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys

TEST_DIR = "/workspace/dark-factory-work/harness/challenges/exposure/test"
REF_DIR = "/workspace/dark-factory-work/exposure-submission/evidence/reference"
sys.path.insert(0, TEST_DIR)
sys.path.insert(0, REF_DIR)

import world_1 as sim  # noqa: E402
from policy14_service import Policy14  # noqa: E402

LARGEST = dict(deployments=300, teams=20, packages=100, advisories=600, days=180)
DEFAULT_SEEDS = [1, 2, 3, 4, 5]


def quarter_loss(service, quarter: dict) -> dict:
    """Play `quarter` against `service`; returns loss, slowest, calls, or the broken rule."""
    try:
        world = sim.World(quarter, service, 1)
        world.play()
        sim.audit(world)
        return {"loss": world.result.loss,
                "slowest_seconds": round(getattr(service, "slowest", 0.0), 3),
                "calls": getattr(service, "calls", 0)}
    except Exception as error:  # pylint: disable=broad-exception-caught
        return {"loss": None, "slowest_seconds": round(getattr(service, "slowest", 0.0), 3),
                "calls": getattr(service, "calls", 0),
                "broke": f"{type(error).__name__}: {error}"[:300]}


def measure(seeds, sizes, base_url: str | None):
    rows = []
    for seed in seeds:
        quarter = sim.make_quarter(seed, **sizes)
        ref = Policy14()
        ref_row = quarter_loss(ref, quarter)
        entry = {"seed": seed, "sizes": sizes,
                 "reference_loss": ref_row["loss"],
                 "reference": ref_row}
        if base_url:
            service = sim.Http(base_url)
            entry["delivered"] = quarter_loss(service, quarter)
            entry["loss"] = entry["delivered"].get("loss")
            service.close()
            start = ref_row["loss"]
            if start and entry["loss"] is not None:
                entry["gap_closed"] = round(100 * (start - entry["loss"]) / start, 3)
            else:
                entry["gap_closed"] = None
        rows.append(entry)
    return rows


def print_table(rows):
    print(f"{'seed':>5} {'ref_loss':>12} {'loss':>12} {'gap%':>8} {'slowest':>8} {'broke'}")
    for r in rows:
        ref = r["reference_loss"]
        loss = r.get("loss")
        gap = r.get("gap_closed")
        slowest = (r.get("delivered") or r["reference"]).get("slowest_seconds")
        broke = (r.get("delivered") or r["reference"]).get("broke")
        print(f"{r['seed']:>5} {ref:>12} {str(loss):>12} {str(gap):>8} "
              f"{str(slowest):>8} {str(broke)[:40]}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default=None)
    parser.add_argument("--seeds", type=int, nargs="*", default=DEFAULT_SEEDS)
    parser.add_argument("--largest", action="store_true")
    parser.add_argument("--deployments", type=int, default=200)
    parser.add_argument("--teams", type=int, default=8)
    parser.add_argument("--packages", type=int, default=60)
    parser.add_argument("--advisories", type=int, default=400)
    parser.add_argument("--days", type=int, default=90)
    parser.add_argument("--json-out", default=None)
    args = parser.parse_args()

    sizes = (LARGEST if args.largest else
             dict(deployments=args.deployments, teams=args.teams, packages=args.packages,
                  advisories=args.advisories, days=args.days))
    rows = measure(args.seeds, sizes, args.base_url)
    print_table(rows)
    if args.json_out:
        pathlib.Path(args.json_out).write_text(json.dumps(rows, indent=2), encoding="utf-8")
    if args.base_url:
        losses = [r["loss"] for r in rows if r.get("loss") is not None]
        refs = [r["reference_loss"] for r in rows if r["reference_loss"] is not None]
        if losses and refs:
            print(f"\nmean reference loss {sum(refs)/len(refs):.1f} | "
                  f"mean delivered loss {sum(losses)/len(losses):.1f}")


if __name__ == "__main__":
    main()
