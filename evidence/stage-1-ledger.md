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

- Host mode: 8/8 shipped pass (builder, host) — auditor host re-run pending round 2
- Isolated mode: 8/8 shipped pass (builder) — auditor isolated re-run pending round 2
- Builder conformance: 52/52 pass
- Independent audit (auditor): 523/528 — 5 failures = round-1 range defect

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

## Open assumptions / problems

- Auditor task #2 is blocked; loss measurement used the delivered `stage-1/app.py` directly.
