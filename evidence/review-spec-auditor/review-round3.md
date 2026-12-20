# Stage-1 conformance re-review — round 3, revision `22ada75`

Reviewer: Spec-Auditor (spec-auditor@nightshift.local)
Target: `/workspace/dark-factory-work/exposure-submission/stage-1` at commit
`22ada75ab9b57cb032f9247325868bec85583b7e`
Spec: `/workspace/dark-factory-work/harness/challenges/exposure/spec/stage-1.md`

## Verdict: REJECT — fallback plan path still exceeds the 1 s limit

### Round-2 latency defect: fixed for the common-target case

`parse_version` is `lru_cache`d (pure string function) and the CloseAll common
target is memoized locally per `make_plan` call in `cache[(d_id, pkg)]`
(`stage-1/app.py:200-224`, `268-288`). The cache is request-local and the
memoized value depends only on state that is fixed under the request lock, so
there is no stale cross-request state; state-transfer and restart checks pass.
`plan_perf_probe.py --fixed 1.9.0` (the round-2 dense case) now reports
`POST /plans 0.550 s`, `within_all_request_limits=True`
(`results/round3/plan-perf-common.txt`).

### Failure 3 — `POST /plans` takes ~2 s on the fallback path at the same allowed data volume

- Clause: §2 Resource limits — data volume up to 20 teams, 300 deployments,
  100 packages, 3,000 releases, 600 advisories, 30 packages per deployment,
  180 days; per-request timeout 1 s. §7 explicitly allows an advisory whose
  fixed version has not been released yet.
- Repro:
  `python evidence/review-spec-auditor/plan_perf_probe.py --repo stage-1 --fixed 5.0.0`
  (same clean-image dense state: 1 team, 300 deployments, 30 packages, 300
  releases `1.0.0`–`1.9.0`, 600 advisories with range
  `{"introduced":"1.0.0","fixed":"5.0.0"}`, 30 packages per deployment, day 0,
  180,000 open exposures; all within every §2 maximum, and no advisory has a
  released closing version).
- Expected: every request <= 1 s, including `POST /plans {"day":0,"slots":36}`.
- Actual (`results/round3/plan-perf-nocloser.txt`):
  - `POST /plans` → `201` in **1.980 s** (first run 2.074 s; > 1 s).
  - `GET /summary` 0.399 s / 0.404 s, `GET /exposures?limit=500` 0.365 s,
    setup requests <= 0.169 s, boot healthy 0.653 s.
- Cause: when the memoized common target is `None`, `closeall_target` still
  calls `oldest_closer` for every open-exposure candidate
  (`stage-1/app.py:224`), re-scanning the package's releases and ranges once
  per advisory. With no advisory having a closer, all 600 candidates per
  deployment are evaluated before the plan can return fewer than `slots`.
- Suggested fix: cache the fallback result too (e.g., per plan request by
  `(package, running_version, advisory_id)` so deployments sharing a version
  reuse it, and/or precompute parsed range bounds/releases and scan them once
  per `(deployment, package)`); or revert stage 1 to the cheaper §14 target.
  Required gate: both
  `plan_perf_probe.py --repo stage-1 --fixed 1.9.0` and
  `plan_perf_probe.py --repo stage-1 --fixed 5.0.0` must report
  `within_all_request_limits=True`.

## Checks that passed on `22ada75`

1. Shipped checks, clean build, host mode: stage 1 pass, 8/8
   (`results/round3/shipped-host-report.json`).
2. Shipped checks, clean build, isolated mode: stage 1 pass, 8/8
   (`results/round3/shipped-isolated-report.json`).
3. Independent suite, all 528 checks (including range-key fix, error order,
   auth, versions/ranges/ids, exposures, plans rules 3/4, summary, idempotency,
   state transfer, SIGKILL restart, 50-way concurrency): **528/528 passed**
   (`results/round3/independent-audit.txt`).
4. Maximum-volume generated quarter (seed 20261220, 300 deployments / 20 teams /
   100 packages / 600 advisories / 180 days): `audit=pass`, 10,604 calls,
   slowest request 0.095 s, boot 0.581 s, loss 163,663,522
   (`results/round3/quarter-large.txt`).
