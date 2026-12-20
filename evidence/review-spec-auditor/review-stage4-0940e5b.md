# Spec-Auditor review: stage-4 0940e5b (interim)

Spec: harness/challenges/exposure/spec/stage-4.md. Probe: evidence/review-spec-auditor/stage4_probe.py <app.py>.

Ran:
- evidence/stage-4-selftest.py (Builder's): PASS (scenario, 100-request consistency, known replay).
- stage4_probe.py on stage-4/app.py: all clauses probed PASS:
  - exploited since outside 0..day, or non-int, gives 422; since before publication gives 409; double flag gives 409 already_exploited; flag/amend/withdraw on withdrawn gives 409 withdrawn.
  - acceptance: until < day gives 422; unknown advisory gives 409 not_exposed; unknown deployment gives 404.
  - known without as_of gives 422; known > accepted or known < as_of gives 422; known at a valid value gives 200 on /exposures and /summary.
  - late scan: day 6 accepted with accepted_day 20 (window 14); day 5 gives 409 stale_time.
- Mutant (late-scan window 14 changed to 15): probe fails (day 5 accepted, want 409). Check can fail.

Judgement calls (spec gives no order): withdrawn > already_exploited > before_publication; 404 before not_exposed; stale_time before both. Accepted as stated.

Not yet verified (no PASS given for these): weight 0 and accepted_until on accepted exposures; planner leaving accepted exposures off the list; stage-3 import floor and its 422; restart survival; known timing (LO); fresh Docker build.

Verdict: no rejection found on probed clauses. Stage 4 is NOT accepted until the unverified items pass.
