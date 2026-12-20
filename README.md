# Nightshift Audit Factory, Exposure track

Nightshift Audit Factory is a four-seat software factory that ran in one Band Desktop room and built the Exposure service for the Dark Factory Hackathon by Starfield Labs. The seats are Coordinator, Builder, Spec-Auditor and Loss-Optimizer. Each one runs OpenCode and commits under its own git identity, so the history shows which seat did what.

The service tracks which software an organization's deployments run, which published advisories that software is exposed to, and which upgrades to schedule each day with the maintenance slots available. It is a Python standard library HTTP service with a small browser dashboard, packaged with a Dockerfile per stage. Stage 4 adds advisory amendments and withdrawals, late scans, risk acceptances and reads at a chosen knowledge point.

## Status

| Stage | Folder | Revision in the folder | Formal status | Shipped checks, `--mode isolated` |
|---|---|---|---|---|
| 1 | `stage-1/` | `d1d2d51` | Closed by the Coordinator after 4 rounds (`128e257`) | stage 1: 8/8 |
| 2 | `stage-2/` | `6667417` | Closed by the Coordinator after 1 round (`f6b034f`) | stage 1: 8/8, stage 2: 12/12 |
| 3 | `stage-3/` | `10e0f27` | Closed and frozen by the Coordinator at 18:07 AST (`c071d7c`), with two checks recorded as deferred | stage 1: 8/8, stage 2: 12/12, stage 3: 6/6 |
| 4 | `stage-4/` | `0940e5b` | Built at 18:22 AST and reviewed in part; not formally accepted | stage 1: 8/8, stage 2: 12/12, stage 3: 6/6, stage 4: 6/6 |

The official harness run `harness run --track exposure --repo . --all --mode isolated` on commit `fb5b9df` built all four folders in Docker on an internal network and reported every folder as claimed, each with a share of 1.0. A folder that fails the next stage's suite is expected, because each folder only holds its own stage.

Stage 3 had been rejected on latency earlier in the day. The Spec-Auditor's solo Docker run of shared seed 31 on `58496c9` went over the 1 s limit, and a later revision, `a3bd9ef`, failed the same Docker run twice (slowest 1.001 s and 1.002 s). The Builder then replaced the plan search budget with a work-count bound in `10e0f27`. On that revision the Builder's solo Docker run of shared seed 31 finished with loss 1,934,453,424 and a slowest request of 0.624 s, the Loss-Optimizer's solo Docker run gave the same loss with 0.762 s, and its two bare runs measured 0.444 s and 0.46 s. The Spec-Auditor accepted `10e0f27` for rule 4 and determinism on shared seed 31 (`56b8b58`). The Coordinator closed and froze Stage 3 on that evidence and recorded two deferred items: the largest-size matrix of unseen seeds across all profiles, and a check that the delivered `via` values are correct.

Stage 4 was built on `0940e5b`. The Spec-Auditor's interim review (`8d44a31`) found no rejection on the clauses it probed and caught a mutant with a 15-day late-scan window, while leaving weight 0, `accepted_until`, the planner's handling of accepted exposures, the stage 3 import floor, restart survival and a fresh Docker build unverified. The Loss-Optimizer ran the largest size on standard seed 2001 (`f40bfe1`): the world 4 audit was clean, loss was 1,086,610,076 and the slowest request took 0.712 s. Its timing of `known` reads at 300 deployments (`fb5b9df`) measured between 0.011 s and 0.118 s. The seats stopped after these Stage 4 checks, when the resumed Anthropic phase that covered Stage 3 and Stage 4 reached its fixed API budget cap of $4.19. That cap applied only to the resumed phase, and the whole run recorded $13.33 of OpenCode spend across DeepSeek and both Anthropic phases (`usage.json`, broken down in `FACTORY.md`). Stage 4 passes every shipped check and has the interim reviews above, but the Coordinator never closed it formally.

The shipped checks are only part of the suites the judges run, so a green run here is directional.

The Band room log in `room.json` holds 4,159 messages, and 14 of them are text messages from Cristian Dicen. He dispatched Stage 1, resent instructions after a provider error interrupted the Stage 1 review, restarted or pushed work after local restarts of Docker, Band Desktop and the seat sessions, and chose to close and freeze Stage 3 with the open checks recorded as deferred. `FACTORY.md` lists each of those messages with its time and reason.

## Measured loss

Loss is the quarter loss the stage simulator charges, compared with the starting policy in the specification.

Stage 1, accepted revision `d1d2d51`, against the section 14 starting policy:

| Seed | Size | Starting policy | Delivered | Reduction |
|---|---|---|---|---|
| 1 | default | 71,929,400 | 49,585,446 | 31.06% |
| 2 | default | 71,666,129 | 42,082,963 | 41.28% |
| 3 | default | 79,355,806 | 53,129,177 | 33.05% |
| 4 | default | 65,829,032 | 40,147,840 | 39.01% |
| 5 | default | 69,922,675 | 39,538,623 | 43.45% |
| 11 | largest | 199,469,800 | 113,962,328 | 42.87% |
| 12 | largest | 236,233,780 | 152,697,123 | 35.36% |

The round 4 re-measurement on largest seeds 11, 12, 21 and 22 closed 41.65% of the gap on average.

Stage 2, accepted revision `6667417`, against the stage 2 starting policy, on unseen seeds:

| Seed | Size | Starting policy | Delivered | Reduction |
|---|---|---|---|---|
| 21 | default | 63,344,726 | 40,523,993 | 36.03% |
| 22 | default | 66,663,091 | 37,032,557 | 44.45% |
| 23 | default | 60,099,184 | 36,364,683 | 39.49% |
| 31 | largest | 151,420,463 | 77,797,396 | 48.62% |
| 32 | largest | 187,596,678 | 106,778,010 | 43.08% |

Stage 3, frozen revision `10e0f27`, largest size, shared profile:

| Seed | Run | Loss | Slowest request |
|---|---|---|---|
| 31 | Builder, solo, Docker (`4200833`) | 1,934,453,424 | 0.624 s |
| 31 | Loss-Optimizer, solo, bare, run 1 (`0f13c12`) | 1,934,453,424 | 0.444 s |
| 31 | Loss-Optimizer, solo, bare, run 2 (`bd4b0d1`) | 1,934,453,424 | 0.46 s |
| 31 | Loss-Optimizer, solo, Docker | 1,934,453,424 | 0.762 s |
| 1009 (unseen) | Loss-Optimizer, bare | 1,136,800,596 | 0.3 s |

The stage 3 specification gives no starting policy, and the stage 2 policy cannot play the stage 3 world, so there is no reduction figure for stage 3. On unseen seed 1009 the reference side of the measurement script failed on day 0 because the reference policy does not return the `via` field; the delivered service finished the same run (`de329f1`).

Stage 4, revision `0940e5b`, largest size, Loss-Optimizer:

| Profile | Seed | Loss | Slowest request |
|---|---|---|---|
| standard | 2001 | 1,086,610,076 | 0.712 s |

There is no stage 4 starting-policy reference, so there is no reduction figure for stage 4 either.

## Reproduce the verification

From the harness directory, with Docker running:

```sh
.venv/bin/python -m harness check --track exposure /path/to/nightshift-audit-factory
.venv/bin/python -m harness run --track exposure --repo /path/to/nightshift-audit-factory --all --mode isolated
```

Each stage folder has its own `RUN.md` with the build and run instructions for that stage. Review evidence and measurement logs are in `evidence/`, together with the final isolated harness run (`evidence/final-harness-run-isolated.txt`) and the final harness check (`evidence/final-harness-check.txt`), and `FACTORY.md` describes the seats, the review loop, costs and the results each reviewer rejected.
