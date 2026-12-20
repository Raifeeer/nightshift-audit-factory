# Spec audit: stage 3 at 10e0f27

Spec: `harness/challenges/exposure/spec/stage-3.md`, rules 3 and 4 of Plans and "A starting policy".
Revision: `10e0f27` (stage-3/app.py only), built from `git archive 10e0f27 stage-3`.

## Verdict

ACCEPT for plan rule 4 and plan determinism on shared seed 31 (bare, two solo runs).
NOT VERIFIED by this review: rule 4 on unseen seeds, and the Docker run (the Builder's solo Docker run is ACCEPT-level evidence: OK, loss 1934453424, slowest 0.624 s; see evidence/stage-3-10e0f27-shared31-docker-slowlog.txt). Unseen seeds are left to the Loss-Optimizer, per the Coordinator.

## Checks

| Check | Command / file | Result |
|---|---|---|
| Bare solo run 1, shared 31 | `measure3_slowlog.py --base-url <clean 10e0f27> --profile shared 31`, `bare-run1-shared31.txt` | OK, loss 1934453424, slowest 0.431 s, 14 "plan search truncated" days |
| Bare solo run 2, shared 31 (new process, new state) | `bare-run2-shared31.txt` | OK, loss 1934453424, slowest 0.433 s |
| Determinism | run 1 vs run 2 vs Builder's bare and Docker runs | identical loss 1934453424 in all four. Hash seed differs per process, so no order dependence seen |
| Rule 4 check | `harness/challenges/exposure/test/world_3.py` `closing()` (exact search), run by `world_1.plan()` on each plan day | no WorldError on any plan day in either run, including the truncated days |
| Check can fail | mutant: `PLAN_WORK = 1000` (`mutant-workcap1000-shared31.txt`) | caught: day 3, "16 of 18 slots used while ... would close ADV-0001" |

## Rule 4 and the work cap

- The cap cuts the search on about 14 days of shared 31. The cut is deterministic in the input: `spent` counts release checks in `single()` and 4 per search state, no clock.
- A cut can still leave a closable exposure with fewer slots in principle. That was not observed on shared 31. The Builder's claim that "no cut-off can leave a closable exposure" is not proven by the code; it holds only as far as the runs go.

## Not verified

- Unseen seeds for rule 4 and for the latency bound.
- Docker run by this review (the Builder's Docker run passed).
- Random worlds beyond the shared quarter.

## Reproduce

```
git archive 10e0f27 stage-3 | tar -x -C /tmp/s3-10e
cd /tmp/s3-10e/stage-3 && PORT=18601 STATE_PATH=/tmp/s3-state/state.json IDEM_PATH=/tmp/s3-state/idem.jsonl python3 -u app.py
cd harness && ./.venv/bin/python evidence/measure3_slowlog.py --base-url http://127.0.0.1:18601 --profile shared 31
```
