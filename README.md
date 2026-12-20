# Nightshift Audit Factory, Exposure track

Nightshift Audit Factory is a four-seat software factory that ran in one Band Desktop room and built the Exposure service for the Dark Factory Hackathon by Starfield Labs. The seats are Coordinator, Builder, Spec-Auditor and Loss-Optimizer. Each one runs OpenCode and commits under its own git identity, so the history shows which seat did what.

The service tracks which software an organization's deployments run, which published advisories that software is exposed to, and which upgrades to schedule each day with the maintenance slots available. It is a Python standard library HTTP service with a small browser dashboard, packaged with a Dockerfile per stage.

## Status

| Stage | Folder | Formal close by Coordinator | Shipped checks, `--mode isolated` |
|---|---|---|---|
| 1 | `stage-1/` | Closed at `d1d2d51` after 4 rounds (`128e257`) | stage 1: 8/8. Stage 2 suite fails, as expected for a stage-1 folder |
| 2 | `stage-2/` | Closed at `6667417` after 1 round (`f6b034f`) | stage 1: 8/8, stage 2: 12/12. Stage 3 suite fails, as expected |
| 3 | `stage-3/` | Not closed. In round 1 latency review | stage 1: 8/8, stage 2: 12/12, stage 3: 6/6 |
| 4 | none | Not started | none |

Stage 3 passes every shipped check, but the Spec-Auditor rejected it on latency at 06:34 AST. In the auditor's own solo run of shared seed 31 at the largest size, inside Docker, one `POST /plans` took longer than the 1 s limit. The Builder and Loss-Optimizer runs of the same seed stayed under 1 s (0.894 s solo, 0.88 s and 0.915 s in parallel runs). The Builder could not reproduce the failure and committed a per-request timing log in `053d6b0`. The dispute was still open when the Anthropic credit balance ran out at 07:53 AST, and the seats stopped there.

The shipped checks are only part of the suites the judges run, so a green run here is directional.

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

Stage 3, revision `58496c9`, largest size, Loss-Optimizer runs with six servers in parallel:

| Profile | Seed | Loss | Slowest request | Truncated plans |
|---|---|---|---|---|
| standard | 31 | 976,150,095 | 0.61 s | 0 |
| standard | 32 | 900,950,141 | 0.43 s | 0 |
| shared | 31 | 1,890,207,539 | 0.88 s | 0 |
| shared | 32 | 1,061,158,412 | 0.40 s | 0 |
| staggered | 31 | 1,908,111,910 | 0.75 s | 0 |
| staggered | 32 | 1,054,406,139 | 0.29 s | 0 |

The stage 3 specification gives no starting policy, and the stage 2 policy cannot play the stage 3 world, so there is no reduction figure for stage 3.

## Reproduce the verification

From the harness directory, with Docker running:

```sh
.venv/bin/python -m harness check --track exposure /path/to/nightshift-audit-factory
.venv/bin/python -m harness run --track exposure --repo /path/to/nightshift-audit-factory --all --mode isolated
```

To run the stage 3 service by hand, follow `stage-3/RUN.md`:

```sh
cd stage-3
docker build -t exposure-stage-3 .
docker run -p 8080:8080 -e PORT=8080 exposure-stage-3
```

Then open `http://localhost:8080/dashboard`. The dashboard asks for the ops token.

## Repository layout

```text
README.md        this file
FACTORY.md       seats, design choices, costs, failures caught, lessons
mandates/        one mandate per seat, named after the seat
room.json        full session download of the Band room, unchanged
usage.json       tokens per model, taken from the OpenCode session database
stage-1/         stage 1 service
stage-2/         stage 1 carried forward and extended for stage 2
stage-3/         stage 2 carried forward and extended for stage 3
evidence/        ledgers, independent audit scripts and reviews, loss measurements
```

`FACTORY.md` explains how the seats split the work, what each of the 6 human messages in the room was for, and the bad results the reviewers caught.
