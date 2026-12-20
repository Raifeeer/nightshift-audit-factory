# Stage 1 — Ledger

Track: exposure
Stage: 1
Result repository: /workspace/dark-factory-work/exposure-submission
Stage folder: stage-1/
Spec: /workspace/dark-factory-work/harness/challenges/exposure/spec/stage-1.md

## Timeline

- Start: 2026-12-20 (stage dispatched by human; sole human input for this stage)
- Builder delivered stage-1/ (app.py, Dockerfile, RUN.md)
- Loss-optimizer measurement: done 2026-12-20 (verdict ACCEPT)

## Rounds

### Round 1

- Builder delivers initial implementation (stage-1/app.py + Dockerfile + RUN.md).
- Auditor conformance review: blocked (see task #2).
- Loss-optimizer measurement: ACCEPT — see below.

### Round 2 (builder)

- Fixed the auditor's range-missing-field defect (see Rejections below).
- Adopted the CloseAll plan strategy proposed by the loss-optimizer (see below):
  each (deployment, package) upgrade now moves to the oldest released version
  outside every advisory open on that package, falling back to §14. Re-verified:
  shipped checks 8/8, independent audit 528/528, loss on seed 11 largest drops
  from 199,469,800 (§14) to 113,962,328 (CloseAll), −42.87%.

## Loss measurement (task #3)

Method: play the same `world_1.make_quarter` quarters against the §14 starting policy
(in-process reference `evidence/reference/policy14_service.py`) and against the delivered
service (HTTP), via `world_1.World(...).play()` + `world_1.audit(...)`.

Commands:
- `evidence/measure_delivered.py 1 2 3 4 5`
- `evidence/measure_delivered.py 11 --largest`
- `evidence/compare_strategies.py --largest 11 12`

### Results (reference loss == delivered loss on every seed)

| seed | sizes (dep/teams/pkgs/adv/days) | reference loss | delivered loss | gap closed | slowest |
|---|---|---|---|---|---|
| 1 | 200/8/60/400/90 | 71,929,400 | 71,929,400 | 0.0% | 0.069 s |
| 2 | 200/8/60/400/90 | 71,666,129 | 71,666,129 | 0.0% | 0.069 s |
| 3 | 200/8/60/400/90 | 79,355,806 | 79,355,806 | 0.0% | 0.069 s |
| 4 | 200/8/60/400/90 | 65,829,032 | 65,829,032 | 0.0% | 0.069 s |
| 5 | 200/8/60/400/90 | 69,922,675 | 69,922,675 | 0.0% | 0.093 s |
| 11 | 300/20/100/600/180 (largest) | 199,469,800 | 199,469,800 | 0.0% | 0.111 s |

- Mean reference loss (default): 71,740,608
- Mean delivered loss (default): 71,740,608 (identical)
- Share of gap closed: 0.0% (delivered matches the starting policy exactly — no improvement, no regression)
- Slowest response: 0.111 s, well within the 1 s limit
- Rules broken: none (`world_1.audit` passed on every quarter)

### Verdict

ACCEPT. The delivered service implements the §14 starting policy exactly and breaks no
rule; it is comfortably inside the 1 s per-request limit.

### Round-2/3 loss re-measurement (CloseAll adopted)

After the builder adopted CloseAll (round 2) and fixed the /plans latency (round 3), the
delivered loss now matches the CloseAll reference exactly, beating the §14 starting policy
(the zero mark) by 31–43%.

| seed | sizes (dep/teams/pkgs/adv/days) | §14 reference loss | delivered loss | gap closed | slowest |
|---|---|---|---|---|---|
| 1 | 200/8/60/400/90 | 71,929,400 | 49,585,446 | 31.06% | 0.034 s |
| 2 | 200/8/60/400/90 | 71,666,129 | 42,082,963 | 41.28% | 0.043 s |
| 3 | 200/8/60/400/90 | 79,355,806 | 53,129,177 | 33.05% | 0.057 s |
| 4 | 200/8/60/400/90 | 65,829,032 | 40,147,840 | 39.01% | 0.057 s |
| 5 | 200/8/60/400/90 | 69,922,675 | 39,538,623 | 43.45% | 0.057 s |
| 11 | 300/20/100/600/180 (largest) | 199,469,800 | 113,962,328 | 42.87% | 0.152 s |
| 12 | 300/20/100/600/180 (largest) | 236,233,780 | 152,697,123 | 35.36% | 0.212 s |

- Delivered loss == CloseAll reference loss on every seed (integers identical).
- Slowest response 0.212 s, well within the 1 s limit (the round-3 latency fix held).
- Rules broken: none (`world_1.audit` passed on every quarter).
- Verdict: ACCEPT (round 3). CloseAll is a valid better-than-§14 plan; the latency fix
  preserved the loss exactly.

## Better plan decisions (proposed to coordinator for the builder)

The §14 starting policy upgrades one advisory at a time: when it closes the highest-weight
exposure on a (deployment, package), it moves to the *oldest* released version newer than
the running one that lies outside *that one advisory's* ranges — which may still be inside
a second advisory's ranges on the same package, leaving a second exposure to close on a
later day (a second slot, and extra days of loss).

**CloseAll** (implemented in `evidence/reference/strategies.py`): for each
(deployment, package) upgrade, move to the oldest released version newer than the running
one that lies outside the ranges of *every* advisory the deployment is currently open to on
that package (falling back to §14 when no such version exists). Same ranking, same one
upgrade per (deployment, package), same rule-3/rule-4 behaviour — it only changes which
version each slot goes to.

Measured gain vs the starting policy (same seeds, `world_1.audit` passes):

- Largest profile: seed 11 42.87%, seed 12 35.36%
- Smaller profile (100 deployments / 60 days): 8–23% across seeds 1–7

This is a concrete, rule-preserving improvement the builder can adopt.

## Check results

- Host mode: 8/8 shipped pass (builder, round 2)
- Isolated mode: 8/8 shipped pass (builder, round 1; unchanged by round 2)
- Builder conformance: 52/52 pass (round 2)
- Independent audit (auditor): 523/528 on round 1 (rejected); 528/528 on round 2

## Rejections and changes

### Round 1 — auditor REJECT (revision ef8f76e)

- Defect: `valid_advisory_body` accepts a range object missing the `introduced` or `fixed`
  key as `201`, instead of `422 validation_failed` (spec §3 line 72 defines both keys; §4
  line 85 makes a missing field 422). Repro body
  `{"ranges":[{"introduced":"1.0.0"}],...}` (and `[{"fixed":"1.2.0"}]`, `[{}]`) returned 201.
- Evidence: `evidence/review-spec-auditor/review.md`;
  `evidence/review-spec-auditor/results/independent-audit-delivered.txt`
  (`range.invalid.4`, `range.invalid.5`, `range.missing_introduced`, `range.missing_fixed`,
  `range.missing_both`). 523/528 independent checks passed; the 5 failures are this one defect.
  Auditor confirmed a local copy with only the fix passes 528/528.
- Fix: require both `introduced` and `fixed` keys present (values may be null) in
  `stage-1/app.py:656-659`.
- Routed to builder 2026-12-20 for round 2.

### Round 2 (revision 3a7d91c)

- Builder fixed the range defect (missing `introduced`/`fixed` now 422) and adopted the
  CloseAll plan strategy (each (deployment, package) upgrade targets the oldest released
  version outside every advisory open on that package, falling back to §14). Spec §14
  states the starting policy is "a starting point, not a requirement", so a better plan is
  allowed; CloseAll must still satisfy plan rules 3/4 (§1/§10).
- Builder self-reported: shipped 8/8 host+isolated, independent 528/528, selfcheck 52/52,
  SIGKILL restart, world_1.audit no rule breaks; largest seed 11 loss 199,469,800 →
  113,962,328 (−42.87%), matching the CloseAll reference.
- Routed to auditor and loss-optimizer 2026-12-20 for re-review.

### Round 2 rejection (auditor)

- Range-key fix VERIFIED (528/528 independent, 8/8 shipped host+isolated). But CloseAll
  breaks §2 1 s per-request limit: `POST /plans` took 27.805 s in an allowed dense state
  (300 deployments, 30 pkgs, 300 releases, 600 advisories → 180k open exposures); all other
  endpoints stayed under 1 s. Cause: `make_plan` calls `closeall_target` per open-exposure
  candidate, re-scanning releases × ranges and re-parsing versions each call
  (`stage-1/app.py:198-212`, `264-278`). Fix: cache parsed versions/ranges per package and
  the target per (deployment, package); or revert to the §14 target keeping only the range
  fix. Must-pass gate: `evidence/review-spec-auditor/plan_perf_probe.py --repo stage-1`
  reports `within_all_request_limits=True`. Evidence:
  `evidence/review-spec-auditor/review-round2.md`, `results/round2/` (commit 27cbb5c).
- Routed to builder 2026-12-20 for round 3.

### Round 3 (revision 22ada75)

- Builder fixed the /plans latency: `parse_version` is `lru_cache`d and the CloseAll target
  is memoized per (deployment, package) instead of recomputed per exposure. `plan_perf_probe`
  now reports `within_all_request_limits=True` (POST /plans 0.514 s, was 27.805 s); plan
  semantics unchanged (largest seed 11 loss stays 113,962,328). Builder re-verified shipped
  8/8, independent 528/528, selfcheck 52/52, quarter audit pass.
- Routed to auditor and loss-optimizer 2026-12-20 for round-3 recheck.

### Round 3 rejection (auditor)

- Common-target latency fix VERIFIED (POST /plans 0.550 s vs 27.8 s; 528/528 independent,
  8/8 shipped, restart + quarter audit pass). But the no-closer FALLBACK path still exceeds
  1 s: `POST /plans` 1.980 s when no advisory has a released closing version (advisory range
  `fixed=5.0.0` unreleased, allowed by §7). Cause: when the memoized common target is None,
  `closeall_target` calls `oldest_closer` per candidate (`stage-1/app.py:224`), rescanning
  releases/ranges per advisory (600 candidates/deployment, no closer). Fix: cache the
  fallback per plan request by `(package, running_version, advisory_id)` and/or precompute
  parsed ranges/releases; or revert to §14. Gate: both `--fixed 1.9.0` and `--fixed 5.0.0`
  must report `within_all_request_limits=True`. Evidence:
  `evidence/review-spec-auditor/review-round3.md`, `results/round3/` (commit 91423a8).
- Routed to builder 2026-12-20 for round 4.

### Round 2 — builder fix + CloseAll (applied 2026-12-20)

- Applied the range fix above (`valid_advisory_body` now rejects a range object
  missing either key). Direct repro now returns 422 for missing `introduced`,
  missing `fixed`, and `{}`, while `{"introduced":"1.0.0","fixed":null}` is 201.
- Implemented CloseAll (`closeall_target` in `stage-1/app.py`): the plan now
  targets the oldest released version outside every range of every advisory open
  on the (deployment, package), falling back to §14. Re-ran everything: shipped
  checks 8/8 (host + isolated), independent audit 528/528, builder selfcheck 52/52,
  SIGKILL restart persistence, and full-quarter `world_1.audit` (no rule breaks).

### Round 3 — builder perf fix (applied 2026-12-20)

- `make_plan` was recomputing the CloseAll target once per open exposure and
  re-parsing version strings each call, which made `POST /plans` take 27.8 s in an
  allowed dense state. Fixed: `parse_version` is now `functools.lru_cache`d, and
  the per-(deployment, package) target is memoized so it is computed once, not once
  per exposure; the §14 fallback is only computed when no common-escape version
  exists. Plan semantics unchanged (seed 11 largest loss stays 113,962,328).
- Verified: `plan_perf_probe.py` reports `within_all_request_limits=True`
  (`POST /plans` 0.514 s), shipped 8/8 host, independent audit 528/528, selfcheck
  52/52, full-quarter `world_1.audit` pass.

### Round 4 — builder perf fix, fallback path (applied 2026-12-20)

- Round 3 fixed the common-target path but the no-closer fallback still exceeded
  1 s (`--fixed 5.0.0`: 1.98 s) because the fallback re-scanned releases/ranges
  per candidate and the plan iterated every open exposure. Rebuilt `make_plan` to
  group exposures per (deployment, package), compute the escape version once per
  pair straight from that package's advisory ids (no rescan of all 600 advisories),
  `break` on the oldest escape, and rank one candidate per (deployment, package)
  with an inlined weight (precomputed severity/band/exploited per advisory).
- Verified both dense gates: `plan_perf_probe --fixed 1.9.0` → `POST /plans`
  0.354 s, `--fixed 5.0.0` → 0.307 s, both `within_all_request_limits=True`.
  Plan semantics unchanged (seed 11 largest loss 113,962,328). Shipped 8/8 host,
  independent audit 528/528, selfcheck 52/52, quarter audit pass.

## Round 4 routing (coordinator, applied 2026-12-20)

- Routed `d1d2d51` to the spec-auditor (full independent suite + shipped
  host/isolated + `plan_perf_probe` both `--fixed` values + max-volume quarter
  audit) and to the loss-optimizer (confirm loss still equals the CloseAll
  reference, seed 11 largest 113,962,328, `world_1.audit` no rule breaks).
  Awaiting both verdicts.

## Open assumptions / problems

- Auditor task #2 is blocked; loss measurement used the delivered `stage-1/app.py` directly.

## Round 4 loss re-measurement (Loss-Optimizer, d1d2d51)

- Command: `../harness/.venv/bin/python evidence/measure_delivered.py 11 12 21 22 --largest` and `... 11 --largest`.
- Seed 11 largest: reference 199,469,800 -> delivered 113,962,328 (42.87%), equals CloseAll reference; slowest response 0.092-0.122 s; no rule broken (world_1.audit passed).
- Seeds 11,12,21,22 largest: mean gap closed 41.65% (seed 22: 317,613,569 -> 173,760,965, 45.29%).
- Verdict: ACCEPT.

## Stage 1 closed (coordinator, 2026-12-20)

- Accepted revision: `d1d2d51` (stage-1/ frozen). Rounds: 4. Spec-Auditor ACCEPT (fcafc44), Loss-Optimizer ACCEPT (bdb9fed).
- Checks: shipped host 8/8, isolated 8/8, independent suite 528/528, dense plan probes 0.35 s / 0.31 s, quarter audit pass.
