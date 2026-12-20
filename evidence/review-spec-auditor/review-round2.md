# Stage-1 conformance re-review — round 2, revision `3a7d91c`

Reviewer: Spec-Auditor (spec-auditor@nightshift.local)
Target: `/workspace/dark-factory-work/exposure-submission/stage-1` at commit
`3a7d91c1371530d7ffe49f6817d0e94d520f0715`
Spec: `/workspace/dark-factory-work/harness/challenges/exposure/spec/stage-1.md`

## Verdict: REJECT — one §2 latency failure at allowed data volume

### Round-1 defect: fixed

Advisory range objects missing `introduced` or `fixed` now return
`422 validation_failed`; `stage-1/app.py:681-683` requires both keys and reads
both with `r[...]`. All five round-1 failing checks now pass, and the full
independent suite passes 528/528 (`results/round2/independent-audit.txt`).

### Failure 2 — `POST /plans` takes ~28 s in a state inside the §2 data-volume limits

- Clause: §2 Resource limits — “Data volume: up to 20 teams, 300 deployments,
  100 packages, 3,000 releases, 600 advisories, 30 packages per deployment and
  180 days” and “Per-request timeout: 1 s”. Every operation must answer within
  1 s at any allowed data volume.
- Repro:
  `python evidence/review-spec-auditor/plan_perf_probe.py --repo stage-1`
  (builds a clean image; 1 team, 300 deployments, 30 packages, 300 releases,
  600 advisories, 30 packages per deployment, day 0 — all within every stated
  maximum). Every deployment runs every package at `1.0.0`; 20 advisories per
  package are open on it, giving 180,000 open exposures.
- Expected: every request <= 1 s, including `POST /plans` with
  `{"day":0,"slots":36}`.
- Actual (`results/round2/plan-perf-dense.txt`):
  - `POST /plans` → `201` in **27.805 s** (27× the 1 s limit).
  - `GET /summary` → `200` in 0.400 s / 0.407 s; `GET /exposures?limit=500`
    → `200` in 0.310 s; setup requests all <= 0.194 s; boot healthy 0.583 s.
  The dense state is logically valid: the plan returned 36 upgrades, and the
  other endpoints stay under 1 s. Only plan construction exceeds the limit.
- Cause (`stage-1/app.py:198-212`, `264-278`): `make_plan` invokes
  `closeall_target` once per open exposure candidate. `closeall_target` scans
  all releases × all open advisories on the package and calls `inside()`, which
  re-parses version strings. With 180,000 candidates this is tens of millions of
  parses per plan request.
- Suggested fix: precompute/cache per `(deployment, package)` the common target
  and per-package parsed ranges/releases, and avoid recomputing them per
  advisory; or keep the cheaper §14 starting-policy target for stage 1 (the
  spec states §14 is a starting point, and the coordinator noted stage 1 is
  scored on the §14 policy). After optimizing, re-run this probe (must report
  `within_all_request_limits=True`).

## Checks that passed on `3a7d91c`

1. Shipped checks, clean build, host mode: stage 1 pass, 8/8
   (`results/round2/shipped-host-report.json`).
2. Shipped checks, clean build, isolated mode: stage 1 pass, 8/8
   (`results/round2/shipped-isolated-report.json`).
3. Independent suite (all 528 checks, including range-key fix, error order,
   auth, versions/ranges/ids, exposures, plans rules 3/4, summary, idempotency,
   state transfer, SIGKILL restart, 50-way concurrency): **528/528 passed**
   (`results/round2/independent-audit.txt`).
4. Maximum-volume generated quarter (seed 20261220, 300 deployments / 20 teams /
   100 packages / 600 advisories / 180 days): `audit=pass`, 10,604 calls,
   slowest request 0.432 s, boot 0.583 s, loss 163,663,522
   (`results/round2/quarter-large.txt`). CloseAll plans satisfy rules 3/4 and
   world_1 audit on this seed, though the synthetic dense probe above exceeds
   the 1 s limit.
5. Range validation fix confirms both round-1 checks `range.missing_*` pass.
