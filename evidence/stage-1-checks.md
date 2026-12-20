# Stage 1 — Builder check results

All checks run against the delivered revision (commit listed in the ledger).

## Shipped checks (`python -m harness run --track exposure --repo ... --stage 1`)

- Host mode: **pass** — 8/8 (stage_1/test_sample.py), `highest_contiguous: 1`.
  Report: `band-work/checks/builder-round1-host/report.json`
- Isolated mode: **pass** — 8/8, `highest_contiguous: 1`.
  Report: `band-work/checks/builder-round1-iso/report.json`

The stage-2 probe that also appears in the run output is the harness probing the
next stage's suite against a stage-1 build; it is expected to fail and is not part
of stage 1's checks.

## Builder's own conformance checks (`evidence/stage-1-selfcheck.py`)

52 checks, 0 failures. Covers clauses the shipped sample does not exercise:

- Auth and caller boundaries: missing/unknown token 401, wrong role 403, team reads
  own deployment 200 vs another team's 404 (§5).
- Version/range/name/id validation and error order: leading-zero version, uppercase
  package, unknown field, negative day, missing day, malformed version, range with
  `introduced >= fixed`, duplicate scan package (§3, §4).
- `stale_time` refusal when `day` is below the highest accepted day (§3).
- `already_released`, `already_exists`, `already_exploited`, `unknown_release`,
  `already_planned`, `token_taken`, unknown team 404 (§6, §7, §8, §10, §5).
- Idempotency: replay returns the same status and body (success and refusal), key
  reuse 409, missing key 422, a stale-time refusal is stored and replayed, keys are
  scoped to the caller and survive token rotation (§12).
- Tokens: role/team token rotation, old token becomes 401, `role: ops` rejected (§5).
- Plans: correct upgrade target and summary risk including the exploited factor (§10, §11).
- Pagination: `limit`, `after`, `has_more`, invalid `limit`/`after` 422, unknown
  `deployment_id` filter 404 (§9).
- State transfer: export/import round-trip keeps exposures and idempotency responses;
  foreign document 422 (§13).

## Restart persistence (`evidence/stage-1-restart.py`)

SIGKILL then restart: the idempotency key replays the original response and the
release state survived, proving state and the idempotency ledger persist across a
kill that gives the process no chance to shut down (§2, §12).

## Full-quarter simulation (`evidence/stage-1-quarter.py`)

Played `world_1.make_quarter` profiles with seeds the builder did not tune on; the
simulator's `audit` (which holds the service to rules 3/4, exposure truth, and
summary risk) passed with no `WorldError`:

- small  (deployments=50,  packages=30,  advisories=100, days=30):  loss 801126,  slowest 0.052 s
- medium (deployments=150, packages=60,  advisories=300, days=90): loss 19150924, slowest 0.036 s
- large  (deployments=300, packages=100, advisories=600, days=180): loss 278706089, slowest 0.148 s

Slowest response across all profiles is well under the 1 s per-request limit.

## Round 2 (auditor fix + CloseAll)

- Fixed advisory-range validation to require both `introduced` and `fixed` keys.
- Adopted the CloseAll plan strategy (proposed by the loss-optimizer): each
  (deployment, package) upgrade moves to the oldest released version outside every
  advisory currently open on that package, falling back to §14. Rules 3/4 preserved.
- Re-verified: shipped checks 8/8 (host + isolated), independent audit 528/528,
  builder selfcheck 52/52, SIGKILL restart, full-quarter `world_1.audit` (no breaks).
- Loss on the largest profile, seed 11: §14 = 199,469,800 → CloseAll = 113,962,328
  (−42.87%), matching the loss-optimizer's reference `CloseAll` exactly.
