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
