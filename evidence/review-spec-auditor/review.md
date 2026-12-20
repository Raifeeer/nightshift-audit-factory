# Stage-1 conformance review — revision `ef8f76e`

Reviewer: Spec-Auditor (spec-auditor@nightshift.local)
Target: `/workspace/dark-factory-work/exposure-submission/stage-1` at commit
`ef8f76ecb986d4e7181a7f2472c9bc2db168afca`
Spec: `/workspace/dark-factory-work/harness/challenges/exposure/spec/stage-1.md`

## Verdict: REJECT — one spec violation

Every other clause I checked passes, including the shipped checks, the full
independent suite (523/528, with the 5 failures all being the same defect), a
restart-after-SIGKILL run, and a maximum-volume 180-day quarter. The single
failure is unambiguous under §3 and §4.

### Failure 1 — an advisory range object with a missing `introduced` or `fixed` field is accepted

- Clause: §3 defines a range as `{"introduced": <version or null>, "fixed": <version or null>}`;
  §4 says “a missing field … is `422 validation_failed`”.
- Where: `stage-1/app.py:656-659` (`valid_advisory_body`) only rejects *unknown*
  keys in a range object and then uses `r.get("introduced")` / `r.get("fixed")`,
  so a missing key is silently treated as `null`.
- Command/input: `POST /advisories` as the feed caller with a fresh
  `Idempotency-Key` and body:
  `{"advisory_id":"BM-missing_fixed","package":"rng","ranges":[{"introduced":"1.0.0"}],"severity":75,"likelihood":100,"day":0}`
- Expected: `422 {"error":{"code":"validation_failed","message":...}}`, changing nothing.
- Actual: `201` with
  `{"advisory":{"advisory_id":"BM-missing_fixed","package":"rng","ranges":[{"introduced":"1.0.0"}],"severity":75,"likelihood":100,"published_day":0,"exploited_day":null}}`.
  The same happens for `ranges:[{"fixed":"1.2.0"}]` and `ranges:[{}]`.
- Evidence: `results/independent-audit-delivered.txt` checks
  `range.invalid.4`, `range.invalid.5`, `range.missing_introduced`,
  `range.missing_fixed`, `range.missing_both`.
- Fix: in `valid_advisory_body`, reject a range unless both `"introduced"` and
  `"fixed"` keys are present (their values may be `null`). A local copy of
  `stage-1/` with only that change passes all 528 independent checks
  (`results/independent-audit-fixed-copy.txt`); the delivered `stage-1/` was not
  modified by the auditor.

## Evidence run against the delivered revision

1. Shipped checks, clean build, host mode:
   `cd /workspace/dark-factory-work/harness && .venv/bin/python -m harness run --track exposure --repo /workspace/dark-factory-work/exposure-submission --stage 1 --out /workspace/dark-factory-work/band-work/checks/audit-r2-host`
   — stage 1 pass, 8/8 (`results/shipped-host-report.json`, `results/shipped-host.log`).
2. Shipped checks, clean build, isolated mode (`--mode isolated`):
   stage 1 pass, 8/8 (`results/shipped-isolated-report.json`,
   `results/shipped-isolated.log`). The stage-2 “fail” in the run is the harness
   probing stage 2 against a stage-1 build, as expected.
3. Independent suite:
   `python evidence/review-spec-auditor/audit_checks.py --repo stage-1 --output ...`
   — 523/528 passed, 5 failed, all five being Failure 1 above
   (`results/independent-audit-delivered.txt`). The suite covers §2 concurrency
   (50 in-flight reads/writes, 1 s limit, scale), §3 days/versions/ranges/names/ids,
   §4 error order and error envelope, §5 auth and caller permissions and tokens,
   §6 releases, §7 advisories/exploited, §8 deployments/scans/changes, §9 exposures
   (fix-by bands, overdue boundary, ordering, pagination), §10 plans (rules 3/4,
   numeric versions, one per deployment+package), §11 summary risk, §12 idempotency
   (replay, reuse, refusals, caller scope, token rotation, stale-time ordering),
   §13 export/import round-trip and invalid imports, and §2/§12 SIGKILL restart
   persistence.
4. Fault-detection self-test (deliberately broken copies in `/tmp`, never in the
   repo):
   - Mutant A (wrong fix-by bands, inclusive `fixed`, empty plans, broken
     idempotency replay): 43 checks fail, including `exp.fixby_*`,
     `range.semantics_inside_only`, `plan.*`, `idem.*`, `conc.idem_*`
     (`results/mutant-a.txt`, run with `--skip-restart`).
   - Mutant B (unknown tokens treated as ops, stale_time disabled, import magic
     check disabled): 43 checks fail, including `auth.*`, `order.*`, `token.*`,
     `change.stale`, `plan.stale_before_already_planned`, `xfer.*`
     (`results/mutant-b.txt`, run with `--skip-restart`).
   These confirm the suite catches implementations that break the corresponding
   clauses; the checks that did not fail on those mutants are not the ones the
   mutants altered.
5. Maximum-volume quarter:
   `python evidence/review-spec-auditor/quarter_probe.py --repo stage-1 --seed 20261220`
   — 300 deployments, 20 teams, 100 packages, 600 advisories, 180 days:
   `audit=pass`, 11,190 calls, slowest request 0.253 s (limit 1 s), healthy in
   0.592 s (`results/quarter-large.txt`).

## Notes on the independent suite

The suite was corrected before this final run where its own expectations were
wrong (fresh package for the day-5 stale-order check; day 6 for the stale-age
unknown-release scans; lexicographic page-2 expectation `d10/A10`; `fix_by=32`
for an exposure opened day 2 with severity 75; separate scans for the 50
persisted releases). Those corrections are in `audit_checks.py` and are not
failures of the service. No test-side correction affected Failure 1.
