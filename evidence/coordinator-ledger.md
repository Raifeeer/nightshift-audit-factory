# Coordinator ledger

## Stage 2 — closed
- Accepted revision: 6667417 (Builder). Spec audit at 9763c17 (Spec-Auditor): audit_stage2.py 131/131, dashboard browser check 8/8, palette and wording accepted.
- Loss measurement at 29fdb59 (Loss-Optimizer): ACCEPT. Delivered loss below reference on all five unseen seeds (21-23 default, 31-32 largest); world_2.audit found no broken rule.
- Rounds: 1 (no rejections).
- Stage 3 dispatched to Builder after this entry.

## Session restart (2026-12-20, after API outage)
- Stage 3 still rejected on latency: solo Auditor run of shared 31 at 58496c9 failed 1 s (0.894 s slowest, POST /plans).
- Round 2 dispatched: Builder finds and fixes slowest POST /plans in stage-3/ and posts revision; Auditor runs solo bare and Docker with timing; Loss-Optimizer runs solo Docker with timing after revision is posted.
- Stage 4 not opened until stage 3 is accepted and frozen.

## Stage 3 round 3 (2026-12-20T17:26Z)
- Builder revision a3bd9ef (0.3 s plan budget) checked by Loss-Optimizer in Docker (820142b evidence): REJECT. Shared seed 31 largest stopped at day 163, POST /plans over 1 s (slowest 1.001 s). Bare solo passed at 0.781 s.
- Round 3 dispatched to Builder: fix worst case in stage-3/ only, post revision, Docker solo run with timing from f9e0617.
- Stage 3 open; Stage 4 closed.

## Stage 3 round 4 (2026-12-20T17:44Z)
- Loss-Optimizer Docker rerun of a3bd9ef, shared 31, measure3_slowlog.py from f9e0617, commit 17069da: REJECT. Stopped at day 153, POST /plans over 1 s (slowest 1.002 s, day 153, slots 6). 37 requests over 0.4 s. Slow plans: day 142 (0.916 s, 18 slots), day 149 (0.804 s, 18 slots). 'plan search truncated' on days 79 and 101.
- The first Docker run (820142b) broke at day 163. The 0.3 s budget does not bound the Docker worst case.
- Round 4 dispatched to Builder: a revision inside stage-3/ that bounds the worst case, then a solo Docker run with the timing wrapper. Builder has an uncommitted change in stage-3/app.py, not yet part of any revision.
- Stage 3 open; Stage 4 closed.

## Stage 3 closed, Stage 4 opened (Coordinator)
- Stage 3 closed and frozen on 10e0f27 per human instruction; deferred checks recorded in evidence/stage-3-ledger.md.
- Stage 4 spec: /workspace/dark-factory-work/harness/challenges/exposure/spec/stage-4.md (reads with stage-1.md and stage-3.md).
- Stage 4 target folder: stage-4/ in the result repo, copied from stage-3/.
