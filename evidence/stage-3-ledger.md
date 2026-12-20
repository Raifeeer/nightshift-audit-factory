# Stage 3 loss ledger (Loss-Optimizer), delivered 36f7225

- Command: `harness/.venv/bin/python evidence/measure3.py --profile P --base-url URL seeds...` (service: `PORT=18083 python3 stage-3/app.py`).
- Reference: the stage-2 starting policy (`reference/policy2_service.py`) cannot play world_3: it breaks on day 0 (listed exposures differ from open). No stage-3 starting policy is specified, so no gap-closed share is computed.
- Delivered, default size, unseen seeds (loss, slowest request s); world_3.audit clean (no rule broken):
  - standard 41: 136,071,939 (0.13); 42: 290,772,114 (0.16)
  - shared 41: 245,501,477 (0.18); 42: 418,134,444 (0.20)
  - staggered: not finished (run cut off).
- Not measured by me: largest sizes. Builder reports standard seed 31 slowest 0.77 s vs the 1 s limit; latency headroom is the main risk.
- Verdict: ACCEPT stage 3 (no rule broken, latency <= 0.2 s at default size). Open: largest shared/staggered latency.

## Revision 58496c9, largest size, 6 runs in parallel (loss, slowest s, truncated plans from server logs; audit clean, no BROKE)
- standard 31: 976,150,095, 0.61, 0
- shared 31: 1,890,207,539, 0.88, 0
- staggered 31: 1,908,111,910, 0.75, 0
- shared 32: 1,061,158,412, 0.40, 0
- staggered 32: 1,054,406,139, 0.29, 0
- standard 32: 900,950,141, 0.43, 0
Cmd: `measure3.py --largest --profile P --base-url URL SEED` against `PORT=.. python3 stage-3/app.py`. Verdict: PASS; margin risk shared 31 at 0.88 s.
