"""Compare the §14 starting policy with the CloseAll alternative on the same quarters.

Usage:
    python compare_strategies.py [--largest] seed [seed ...]
"""
from __future__ import annotations

import sys

sys.path.insert(0, "/workspace/dark-factory-work/harness/challenges/exposure/test")
sys.path.insert(0, "/workspace/dark-factory-work/exposure-submission/evidence/reference")

import world_1 as sim  # noqa: E402
from policy14_service import Policy14  # noqa: E402
from strategies import CloseAll  # noqa: E402


def main():
    argv = [a for a in sys.argv[1:] if not a.startswith("--")]
    seeds = [int(s) for s in argv] or [1, 2, 3]
    largest = "--largest" in sys.argv
    sizes = (dict(deployments=300, teams=20, packages=100, advisories=600, days=180)
             if largest else dict(deployments=200, teams=8, packages=60,
                                  advisories=400, days=90))
    print(f"{'seed':>5} {'base':>12} {'closeall':>12} {'delta':>12} {'gain%':>8}")
    for seed in seeds:
        quarter = sim.make_quarter(seed, **sizes)
        base = sim.World(quarter, Policy14(), 1)
        base.play(); sim.audit(base)
        alt = sim.World(quarter, CloseAll(), 1)
        alt.play(); sim.audit(alt)
        gain = (base.result.loss - alt.result.loss) / base.result.loss * 100
        print(f"{seed:>5} {base.result.loss:>12} {alt.result.loss:>12} "
              f"{base.result.loss - alt.result.loss:>12} {gain:>7.2f}%")


if __name__ == "__main__":
    main()
