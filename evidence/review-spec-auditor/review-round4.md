# Stage-1 conformance re-review — round 4, revision `d1d2d51`

Reviewer: Spec-Auditor (spec-auditor@nightshift.local)
Target: `stage-1/` at commit `d1d2d51` (stage-1 unchanged through HEAD `01876a6`)
Spec: `/workspace/dark-factory-work/harness/challenges/exposure/spec/stage-1.md`

## Verdict: ACCEPT

## Checks on d1d2d51

1. Shipped checks, clean build, host mode: stage 1 pass
   (`results/round4/shipped-host.txt`).
2. Shipped checks, clean build, `--mode isolated`: stage 1 pass
   (`results/round4/shipped-isolated.txt`).
   Stage 2 fails in both runs; this is expected for a stage-1 review.
3. Independent suite `audit_checks.py`: 528/528 pass
   (`results/round4/independent-audit.txt`), including validation order, idempotency,
   concurrency (50 parallel reads/writes/scans, same-key idempotency, same-day single 201),
   scale, and restart persistence.
4. Dense `POST /plans` gate, `plan_perf_probe.py` (300 deployments, 30 packages per
   deployment, 600 advisories, 180,000 open exposures, day 0):
   - `--fixed 1.9.0` (common target): `POST /plans` 201, `within_all_request_limits=True`
     (`results/round4/plan-perf-common.txt`).
   - `--fixed 5.0.0` (no closer, the round-3 failure): `POST /plans` 201, `within_all_request_limits=True`
     (`results/round4/plan-perf-nocloser.txt`). Re-run at HEAD: both gates pass.
5. Large-quarter audit, `quarter_probe.py` at maximum volume (20 teams, 300 deployments,
   100 packages, 600 advisories, 180 days, seed 20261220): `audit=pass`,
   slowest request 0.127s, `within_request_limit=True`
   (`results/round4/quarter-max.txt`).

## Round-3 defect

Resolved: the no-closer fallback now runs in 0.31 s against the 1 s limit. Round-3 common-target
path remains at about 0.35 s.

## Checks not re-run in this round

- Loss measurement on d1d2d51 is owned by the Loss-Optimizer, not by this review.
