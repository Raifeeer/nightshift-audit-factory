# Nightshift Audit Factory

Nightshift Audit Factory is a four-seat band that builds a service one stage at a time. One seat plans and routes, one builds, and two check the result from different angles before the lead seat closes the stage. This document describes how the factory is set up, why it is split the way it is, what it cost, and which bad results it caught.

## Seats and ownership

| Seat | Room name | Owns | Does not do |
|---|---|---|---|
| Coordinator | Exposure Coordinator | Plan, order of work, routing rejections back to the Builder, stage ledger, formal close and final report | Write implementation code |
| Builder | Exposure Builder | Copy the previous stage folder forward, implement the stage, commit the revision, fix rejected items | Accept its own work |
| Spec-Auditor | Exposure Spec-Auditor | Independent conformance review against the specification, latency and edge cases, its own check scripts and mutation checks | Change implementation code |
| Loss-Optimizer | Loss Optimizer in mandates, Exposure Loss-Optimizer in the room | Reference policy, loss measurement on separate seeds, rule audit of played quarters, policy improvements | Accept on conformance |

Each seat commits with its own git identity (`Coordinator`, `Builder`, `Spec-Auditor`, `Loss-Optimizer`, all `@nightshift.local`). The history was never amended, rebased or squashed.

## Models and harness

All four seats run OpenCode. The models changed once during the run.

| Seat | Stage 1, 01:30 to 02:49 AST | From 03:16 AST |
|---|---|---|
| Coordinator | deepseek/deepseek-v4-pro | claude-sonnet-5-5 until about 04:07 AST, then claude-haiku-5-5 |
| Spec-Auditor | deepseek/deepseek-flash | claude-haiku-5-5 |
| Builder | deepseek/deepseek-v4-pro | claude-sonnet-5-5 |
| Loss-Optimizer | deepseek/deepseek-v4-pro, with some deepseek-flash turns | claude-sonnet-5-5 |

The DeepSeek account ran out of balance at about 02:49 AST, during the Stage 1 round 4 recheck. After a short attempt with another provider, the seats moved to Anthropic models. The mandate files in `mandates/` were written at setup and still name the DeepSeek models the seats started on. They are left as the band committed them.

## Setup

1. Create four Band Desktop seats, each with its own identity, and connect each to OpenCode with its working directory set to the result repository.
2. Give each seat its mandate from `mandates/` and its own git identity through environment variables.
3. Put the mandates, the `.gitignore` and an empty `evidence/` folder in the result repository (commit `1707517` and `d254a48` here).
4. Create one room, add the four seats, and dispatch stage 1 to the Coordinator with the specification, the absolute repository path and the check command.
5. For each later stage, the Coordinator asks the Builder to copy the previous stage folder forward into a new `stage-N/` folder and extend the copy, leaving earlier folders unchanged.

The mandates are generic. They describe how a seat takes work, hands it off and rejects it, and they do not name anything from the Exposure problem. The specification goes into the room with the dispatch message.

## How a stage moves through the factory

1. The Coordinator reads the stage specification and splits it into work items with acceptance conditions taken from the specification.
2. The Builder implements the stage and posts the committed revision.
3. The Coordinator sends that revision to both reviewers. The Spec-Auditor builds a clean copy and runs its own checks, written from the specification rather than from the Builder. The Loss-Optimizer plays quarters against the service and against a reference policy, and checks the rules with the simulator's audit.
4. If either reviewer rejects, the Coordinator routes the rejection and its evidence to the Builder, counts the round, and sends the new revision back to both reviewers.
5. A stage closes only when both reviewers accept with evidence. The Coordinator records the close in the ledger.

The two reviewers look for different failures. The Spec-Auditor asks whether the service does what the specification says, including timing limits. The Loss-Optimizer asks whether the plans it produces lose less than the starting policy without breaking a rule. Neither reviewer trusts the Builder's own checks, and the Coordinator does not accept a stage on one verdict alone.

## Why the models are split

After the move to Anthropic, the plan was to keep the two seats that mostly read, route and check on Haiku 5.5, and the two seats that write code and measurement scripts on Sonnet 5.5. Haiku 5.5 costs a twentieth of Sonnet 5.5 on input and output tokens at list price, so the seats that send many short routing and review messages are cheaper on Haiku.

In practice the Coordinator ran on Sonnet 5.5 from 03:16 to about 04:07 AST and on Haiku 5.5 after that. The Builder did most of the spending on Sonnet 5.5.

## Human intervention

The room holds 6 messages from a human, all from Cristian Dicen to the Coordinator. Times are AST.

| # | Time | Why it was sent |
|---|---|---|
| 1 | 01:24 | Dispatch of Stage 1, the planned human input for the stage. |
| 2 | 03:08 | The Coordinator's runtime stopped on a provider error (the DeepSeek balance ran out) during the Stage 1 round 4 recheck. This message asked it to finish closing Stage 1 and then start Stage 2. |
| 3 | 03:14 | The previous message never reached the Coordinator's session because of the provider failure, so it was sent again. |
| 4 | 03:19 | The two earlier messages had not been delivered. The seats were now on Anthropic models. This message asked the band to close Stage 1 and then run Stages 2, 3 and 4 in order without more human input. |
| 5 | 03:50 | Docker and Band Desktop had restarted. The message asked the band to pick up Stage 2 from the working tree and continue with Stages 3 and 4. |
| 6 | 04:08 | Stage 2 was waiting on the loss measurement. This message asked the Loss-Optimizer to measure Stage 2 and the Coordinator to close it and continue with Stages 3 and 4. |

So the run was not free of human input after the first dispatch. Messages 2 to 4 recovered from a provider outage, and messages 5 and 6 restarted or pushed work that had stalled. From 04:08 AST to the end at 07:53 AST the band worked without human messages.

## Bad results the factory caught

**Stage 1, round 1: missing-field validation.** The Spec-Auditor rejected the first delivery because an advisory range with a missing field was not refused with 422. The Builder fixed it in round 2 (`3a7d91c`).

**Stage 1, rounds 2 and 3: plan latency.** The Spec-Auditor rejected round 2 because `/plans` took about 1 s at the allowed data volume (`27cbb5c`). The Builder fixed that in `22ada75`. In round 3 the auditor found that the fallback path for a package with no closer version still took about 1 s (`91423a8`). The Builder fixed it in round 4 (`d1d2d51`), and the dense plan probes then measured 0.35 s and 0.31 s. Both reviewers accepted `d1d2d51`, and the Coordinator closed Stage 1.

**Stage 1, loss.** The first delivery copied the starting policy exactly and closed 0% of the gap. The Loss-Optimizer proposed the CloseAll strategy, where each upgrade moves to the oldest released version outside every advisory open on that package. The Builder adopted it in round 2, and delivered loss then beat the starting policy by 31% to 43% on the measured seeds.

**Stage 3, round 1: wall-clock plan budget.** The Spec-Auditor passed 72 of 72 of its Stage 3 checks and 131 of 131 Stage 2 regression checks on `36f7225`, but rejected one item (`d78c319`). `make_plan` stopped searching at a 0.45 s wall-clock limit and returned no plan when it did, so the same input could give different plans on a slower machine. The Builder replaced the clock with a state-count budget and logged truncated searches (`58496c9`). The re-audit passed (`2a6a82c`), and the Loss-Optimizer's six largest-size runs logged 0 truncated plans.

**Stage 3, solo latency dispute on shared seed 31.** At 06:34 AST the Spec-Auditor rejected `58496c9` on latency. Its solo run of shared seed 31 at the largest size, built with Docker and run on an idle machine, ended with `POST /plans: no response within 1 s`. The Loss-Optimizer had measured 0.88 s and the Builder 0.915 s for the same seed in parallel runs. The Builder reran the seed alone without Docker and got 0.894 s, with 30 `POST /plans` requests over 0.4 s (`053d6b0`). It could not reproduce the failure and suspected Docker overhead, without proving it. The auditor noted that its own failing run left no log in `evidence/`. The Coordinator kept Stage 3 rejected on latency until a clean solo run passed with per-request timing. That run never happened, because the Anthropic credits ran out at 07:53 AST.

Stage 2 went through one round with no rejections.

## Results by stage

| Stage | Accepted or latest revision | Formal status | Shipped checks, isolated |
|---|---|---|---|
| 1 | `d1d2d51` | Closed by Coordinator | 8/8 |
| 2 | `6667417` | Closed by Coordinator | 8/8 and 12/12 |
| 3 | `58496c9`, last commit `053d6b0` | Open, rejected on latency in round 1 | 8/8, 12/12 and 6/6 |
| 4 | none | Not started | none |

Loss figures are in `README.md` and in `evidence/`.

## Cost and token accounting

`harness usage` reads only Claude Code and Codex session logs, and it reports 0 sessions for this repository because every seat ran OpenCode. `usage.json` keeps the same schema and is filled from the OpenCode session database on the machine that ran the band, for the 39 sessions whose working directory is this repository. Output includes reasoning tokens. Times are UTC as OpenCode stores them.

| Model | Sessions | Input | Cache write | Cache read | Output | Cost recorded by OpenCode |
|---|---|---|---|---|---|---|
| deepseek-v4-pro | 8 | 406,562 | 0 | 62,078,464 | 287,424 | $2.20 |
| deepseek-flash | 3 | 213,729 | 0 | 18,455,424 | 130,948 | $0.17 |
| claude-sonnet-5-5 | 14 | 786 | 1,250,134 | 18,300,874 | 143,791 | $6.39 |
| claude-haiku-5-5 | 14 | 720 | 915,307 | 12,898,013 | 117,522 | $0.38 |
| Total | 39 | | | | | $9.14 |

By seat, from the same database:

| Seat | deepseek-v4-pro | deepseek-flash | claude-sonnet-5-5 | claude-haiku-5-5 | Seat total |
|---|---|---|---|---|---|
| Coordinator | $0.12 | | $0.52 | $0.10 | $0.74 |
| Builder | $1.68 | | $4.15 | | $5.83 |
| Spec-Auditor | | $0.12 | | $0.28 | $0.40 |
| Loss-Optimizer | $0.41 | $0.05 | $1.72 | | $2.17 |

Three short Anthropic connection tests outside the repository cost about $0.03 more. Toy practice runs on DeepSeek cost about $0.36 and are not part of the Exposure run.

Cache reads are most of the tokens, which is why the bill stayed small. The run ended when the Anthropic credit balance reached zero, not when the work was done.

## Time

The first seat message in the room was at 01:30 AST and the last activity was the credit error at 07:53 AST. Stage 1 closed at 03:34 AST, Stage 2 at 04:20 AST, and Stage 3 was still in review at the end. Pauses caused by the provider outage and the Docker and Band restart are inside that span.

## What failed or went wrong

- The DeepSeek balance ran out in the middle of a review, and two recovery messages were lost before the third arrived.
- Docker and Band Desktop restarted once during Stage 2.
- The Coordinator spent its first Anthropic sessions on Sonnet 5.5 before moving to Haiku 5.5.
- The Spec-Auditor's failing solo run on shared seed 31 left no log, so the band could not compare it with the runs that passed.
- The state-count budget bounds work but not wall-clock time, so the worst Stage 3 plan sits close to the 1 s limit (0.894 s solo).

## Lessons learned

- Independent reviewers with their own scripts caught real problems that the Builder's checks and the shipped checks did not: validation, latency on fallback paths, and a clock-based search budget.
- A loss reviewer with a reference policy turned a correct but unimproved Stage 1 into one that loses 31% to 43% less.
- A latency verdict needs a saved per-request log and the run conditions (container limits, core count, solo or parallel). Without them the seats argued about numbers they could not reproduce.
- Keep a margin against timing limits, not just a pass. A worst case of 0.89 s against 1 s is too close to survive slower hardware.
- Provider credit is part of factory design. A balance check before each stage would have shown that Stage 3 review and Stage 4 were at risk.
