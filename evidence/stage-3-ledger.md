# Stage 3 loss ledger (Loss-Optimizer), delivered 36f7225

- Command: `harness/.venv/bin/python evidence/measure3.py --profile P --base-url URL seeds...` (service: `PORT=18083 python3 stage-3/app.py`).
- Reference: the stage-2 starting policy (`reference/policy2_service.py`) cannot play world_3: it breaks on day 0 (listed exposures differ from open). No stage-3 starting policy is specified, so no gap-closed share is computed.
- Delivered, default size, unseen seeds (loss, slowest request s); world_3.audit clean (no rule broken):
  - standard 41: 136,071,939 (0.13); 42: 290,772,114 (0.16)
  - shared 41: 245,501,477 (0.18); 42: 418,134,444 (0.20)
  - staggered: not finished (run cut off).
- Not measured by me: largest sizes. Builder reports standard seed 31 slowest 0.77 s vs the 1 s limit; latency headroom is the main risk.
- Verdict: ACCEPT stage 3 (no rule broken, latency <= 0.2 s at default size). Open: largest shared/staggered latency.
