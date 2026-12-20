# Spec audit: stage 3 at 36f7225

Spec: `harness/challenges/exposure/spec/stage-3.md` (extends stage-1 and stage-2).
Built from a clean copy of `stage-3/` in a fresh Docker image.

## Verdict

Partial accept with one reject item.

- ACCEPT for the clauses checked below: 72/72 stage-3 checks, 131/131 stage-2 regression.
- REJECT item 1 (plan rule 4 and the search budget): the planner stops on a wall-clock limit
  and a state cap, and returns no plan when either is hit. That can leave a closable exposure
  open. I have not shown a failing case, so this is a request for evidence, not a proven fault.

## Reject item 1: plan search budget (rule 4)

- `stage-3/app.py` `make_plan`: `PLAN_BUDGET = 0.45` s and `SEARCH_STATES = 40000`. When a
  search hits either limit it returns `None`, and the main loop then stops adding upgrades.
- Rule 4: a plan takes fewer than `slots` upgrades only when no set of upgrades of one
  deployment, which rule 3 allows, would close an open exposure. A search cut short by the
  clock can break that on a slower machine, so the same input can give different plans.
- Required from the Builder: either make the search budget deterministic (a state count only,
  no clock), or show that no largest-size seed in the Stage 3 world set reaches either limit.
  Report the count of truncated searches per seed, with the command.
- Not verified: whether any judge-size input reaches the limits.

## Checked and passing (`audit_stage3.py`, 72 checks)

- Requires validation: 10 bad forms return 422 `validation_failed` (11 requirements, self
  name, duplicate names, `introduced >= fixed`, extra key, missing range, bad bound version,
  empty name, non-list). Ten requirements accepted. Record shows `requires: []` when none.
  A requirement on an unreleased package is accepted (name must be lowercase letters, digits
  and hyphens).
- Via: spec example (libz via api and worker), chain (core via app only), cycle (empty),
  standalone package (via itself).
- `as_of` on /exposures and /summary: at day N equals the live view taken on day N; the
  summary's `day` is `as_of`; `exploited` flips at the flag day; a closed exposure is absent;
  `overdue` is false at `fix_by` and true after it. Invalid values `-1`, `abc`, `1.0`, empty,
  above the last day, `+1`, very large: all 422, both endpoints. `limit=0` with a bad `as_of`
  gives 422, so `limit` is checked first.
- `as_of` on /deployments/{id}: criticality and windows as they stood, `packages` and
  `last_scan_day` from the scans up to that day, `null` before any scan; future day 422.
- Stage-2 export import: 204, the replayed idempotent response matches exactly, releases
  require nothing, `wren` ecosystem kept, `as_of` below the stage-2 accepted day gives 422
  on both endpoints, and at the floor gives 200.
- Plans, spec worked example: `slots=3` gives api 2.0.0, libz 1.1.0 and worker 2.0.0 (three
  upgrades, rule 3 holds, exposure closed, libz 2.0.0 not used). `slots=2` stays within slots
  and within rule 3.
- Latency: 8 concurrent readers (`/exposures?as_of`, `/summary?as_of`) plus a plan on 60
  deployments and 20 advisories: every request under 1 s, all 200.

## Regression

- `audit_stage2.py --repo stage-3`: 131/131 (`results/stage3-36f7225/audit_stage2_on_stage3.txt`).
- `dashboard.html` is byte-identical to stage-2, so the stage-2 browser check still applies.

## Mutation check (each mutant must be caught)

| Mutant | Fault | Result |
|---|---|---|
| m1 | exploited uses the current day, not `as_of` | caught (1 fail) |
| m2 | `as_of` floor removed after import | caught (2 fails) |
| m3 | every package counted as top-level | caught (3 fails) |
| m4 | requires limit 11 | caught (2 fails) |

Outputs: `results/stage3-36f7225/mutants/`.

## Not verified

- Largest standard seed 31 (Builder reports slowest request 0.77 s): not reproduced here. My
  concurrent test is smaller.
- Rule 4 on random worlds beyond the worked example.
- The shipped `band-work/checks/b-s3-r1/report.json` names revision `f6b034f`, not
  `36f7225`. The stage-3 folder I audited is the one in `36f7225`; the Builder should confirm
  that the shipped run was made on `36f7225`.

## Reproduce

```
cd /workspace/dark-factory-work/exposure-submission
/workspace/dark-factory-work/harness/.venv/bin/python evidence/review-spec-auditor/audit_stage3.py --repo stage-3
/workspace/dark-factory-work/harness/.venv/bin/python evidence/review-spec-auditor/audit_stage2.py --repo stage-3
```
