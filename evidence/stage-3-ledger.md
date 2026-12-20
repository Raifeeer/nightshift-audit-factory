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

### Provenance of the 58496c9 rows
Each row is a separate run of `measure3.py` (printed slowest, 2 decimals) against its own fresh server (`/tmp/r1..r6/out`, ports 18101-18106, order standard 31/32, shared 31/32, staggered 31/32), all six in parallel on 8 cores, finished 2026-12-20 06:06-06:09 -0400. Builder's `/tmp/opencode/l-*.log` rows are different runs; loss matches (deterministic seeds), wall-clock slowest differs by run (shared 31: 0.88 vs 0.915). Both under 1 s; solo run by Auditor pending.

## Revision a3bd9ef, shared seed 31, largest, Docker (Loss-Optimizer)
- Image: `exposure-s3-a3bd9ef`, built from `git archive a3bd9ef stage-3` (Dockerfile as shipped). Container `s3-a3bd9ef`, `-p 18311:8080`, no CPU or memory limits (`evidence/stage-3-a3bd9ef-shared31-docker-inspect.txt`), host nproc 8, run alone.
- Command: `harness/.venv/bin/python evidence/measure3_slowlog.py --base-url http://127.0.0.1:18311 --profile shared 31`
- Log: `evidence/stage-3-a3bd9ef-shared31-docker-slowlog.txt`; container log: `evidence/stage-3-a3bd9ef-shared31-docker-container.log`.
- Result: BROKE at day 163 (`POST /plans: no response within 1 s`). Timer-logged slow request 1.001 s; client's own slowest 0.907 s. 50 requests over 0.4 s, all `POST /plans`. Wall 1230 s. No loss computed.
- Container log: `plan search truncated on day 133` (1 occurrence).
- Verdict: REJECT on latency (Docker). Rule broken: 1 s per-request limit. Bare solo run (Builder) passed at 0.781 s, so Docker is slower on this host.

## Rerun a3bd9ef shared 31 Docker, with day/slots logging (Loss-Optimizer)
- Same image and inspect as above (`evidence/stage-3-a3bd9ef-shared31-docker-v2-inspect.txt`), container `s3-a3bd9ef-v2`, port 18312, solo. Script: `evidence/measure3_slowlog.py` as of f9e0617 (logs day and slots).
- Result: BROKE at day 153, `POST /plans: no response within 1 s`. Slowest request 1.002 s (day 153, slots 6). 37 requests over 0.4 s, all `POST /plans`. Wall 1056 s. No loss computed.
- Container: `plan search truncated` on day 79 and day 101. Log: `evidence/stage-3-a3bd9ef-shared31-docker-v2-container.txt`; per-request log: `evidence/stage-3-a3bd9ef-shared31-docker-slowlog-v2.txt`.
- Verdict: REJECT on latency (Docker), again. First Docker run broke at day 163, this one at day 153, so the Docker worst case is not fixed by the 0.3 s budget.

## Revision 10e0f27, shared seed 31, largest, bare solo (Loss-Optimizer)
- Server: `git archive 10e0f27 stage-3` into /tmp/opencode/s3c, `STATE_PATH`/`IDEM_PATH` set to a /tmp dir, PORT 18510, started with setsid.
- Command: `harness/.venv/bin/python evidence/measure3_slowlog.py --base-url http://127.0.0.1:18510 --profile shared 31`
- Log: `evidence/stage-3-10e0f27-shared31-bare-LO-slowlog.txt`
- Result: OK, loss 1934453424, slowest 0.444 s (POST /plans day 157). Builder Docker run gave same loss.
- Not yet: second bare run, unseen seeds, own Docker run.

## Coordinator status, session restore (2026-12-20 ~22:00 UTC)
- Stage 3 not accepted. Revision under test: 10e0f27.
- Auditor: ACCEPT for rule 4 and determinism on shared seed 31 (56b8b58).
- Loss-Optimizer, NOT ACCEPTED (bd4b0d1, 5d46076, 0f13c12, room message 21:59Z): shared 31 bare x2 OK (0.444 s, 0.46 s), own Docker OK (0.762 s). Unseen seed 1009 shared bare: delivered OK (0.3 s), reference side WorldError day 0 (harness problem under investigation). Remaining: unseen seeds across all profiles at largest size, and the 1009 reference fix.
- Rejections so far at Stage 3: a3bd9ef Docker BROKE twice (day 163, day 153, 1 s limit). Fixed in 10e0f27, Docker OK at 0.762 s.
- Next: Loss-Optimizer fixes the reference on 1009 and runs remaining unseen seeds one at a time. Auditor and Builder on standby.

## Formal close (human decision, Option 2)
- Stage 3 CLOSED and FROZEN on 10e0f27 by human instruction. Not fully accepted by all seats.
- Evidence committed: 4200833 (Builder Docker, 0.624 s), 56b8b58 (Auditor ACCEPT for rule 4 and determinism on shared 31), 0f13c12, bd4b0d1, 5d46076 (Loss-Optimizer shared 31 bare x2, Docker 0.762 s, unseen 1009 bare 0.3 s), de329f1 (1009 reference fault: `via` field missing in reference Policy2).
- Deferred, not run: multi-profile unseen-seed matrix at largest size; `via` correctness check on the delivered side; Auditor unseen-seed rule-4 check.
- Do not change stage-3/ from here.
