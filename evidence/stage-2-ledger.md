# Stage 2 loss ledger (Loss-Optimizer)

- Reference: `evidence/reference/policy2_service.py` (stage-2 starting policy: ecosystem orders, slots, yanks, freezes). Plays `world_2.World`; `world_2.audit` passes on every seed below (no rule broken).
- Command: `harness/.venv/bin/python evidence/measure2.py [--largest] [--base-url URL] seeds...` (reference only without --base-url).
- Reference losses (default size): seeds 1..5 = 85,733,622 / 32,792,482 / 54,040,326 / 59,357,583 / 59,299,960. Largest: seed 11 = 116,053,066, seed 12 = 177,239,573 (see stage-2-reference-results.txt).
- Next: measure delivered stage-2 revision; try a CloseAll-style target (oldest version closing all open advisories on the package) at stage 2.
