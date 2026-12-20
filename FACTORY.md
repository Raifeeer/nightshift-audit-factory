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

| Seat | Stage 1, 01:30 to 02:49 AST | From 03:16 AST | Resumed session, from 12:25 AST |
|---|---|---|---|
| Coordinator | deepseek/deepseek-v4-pro | claude-sonnet-5-5 until about 04:07 AST, then claude-haiku-5-5 | claude-haiku-5-5 |
| Spec-Auditor | deepseek/deepseek-flash | claude-haiku-5-5 | claude-haiku-5-5 |
| Builder | deepseek/deepseek-v4-pro | claude-sonnet-5-5 | claude-sonnet-5-5 |
| Loss-Optimizer | deepseek/deepseek-v4-pro, with some deepseek-flash turns | claude-sonnet-5-5 | claude-haiku-5-5 |

The seats moved from DeepSeek to Anthropic models at about 03:16 AST, after a provider error interrupted the Stage 1 round 4 recheck at about 02:49 AST. The mandate files in `mandates/` were written at setup and still name the DeepSeek models the seats started on. They are left as the band committed them.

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

Stage 3 is the one exception to step 5. The Coordinator closed and froze it on `10e0f27` at 18:07 AST on a human instruction, after the Builder, the Spec-Auditor and the Loss-Optimizer had each committed passing runs on that revision, and it recorded the checks that were still open as deferred.

## Why the models are split

On Anthropic, the plan was to keep the seats that mostly read, route and check on claude-haiku-5-5, and the seats that write code and measurement scripts on claude-sonnet-5-5. The claude-haiku-5-5 model costs a twentieth of claude-sonnet-5-5 on input and output tokens at list price, so the seats that send many short routing and review messages are cheaper on claude-haiku-5-5.

In practice the Coordinator ran on claude-sonnet-5-5 from 03:16 to about 04:07 AST and on claude-haiku-5-5 after that. The Builder did most of the spending on claude-sonnet-5-5. When the sessions resumed at 12:25 AST, the Loss-Optimizer moved to claude-haiku-5-5 as well, so the Builder was the only seat left on claude-sonnet-5-5. The resumed Anthropic phase ran under a fixed API budget cap of $4.19, and the seats were stopped cleanly at that point after the Stage 4 checks.

## Human intervention

The room holds 14 text messages from a human, all from Cristian Dicen. Times are AST.

| # | Time | Why it was sent |
|---|---|---|
| 1 | 01:24 | Dispatch of Stage 1, the planned human input for the stage. |
| 2 | 03:08 | The Coordinator's runtime stopped on a provider error during the Stage 1 round 4 recheck. This message asked it to finish closing Stage 1 and then start Stage 2. |
| 3 | 03:14 | The previous message never reached the Coordinator's session, so it was sent again. |
| 4 | 03:19 | The two earlier messages had not been delivered. The seats were now on Anthropic models. This message asked the band to close Stage 1 and then run Stages 2, 3 and 4 in order. |
| 5 | 03:50 | Docker and Band Desktop had restarted. The message asked the band to pick up Stage 2 from the working tree and continue with Stages 3 and 4. |
| 6 | 04:08 | Stage 2 was waiting on the loss measurement. This message asked the Loss-Optimizer to measure Stage 2 and the Coordinator to close it and continue. |
| 7 | 12:29 | The seats had restarted with fresh sessions. This message asked the Coordinator to rebuild context and resume the Stage 3 latency review. |
| 8 | 14:26 | The Builder's session restarted right after it committed `5967a24`. This message asked it to continue Stage 3 round 4. |
| 9 | 16:34 | The Loss-Optimizer's measurement run had exited without a follow-up. This message asked it to run the `10e0f27` verification one run at a time. |
| 10 | 17:14 | The Loss-Optimizer's second bare run on shared seed 31 had passed. This message asked it to finish the unseen-seed and Docker checks. |
| 11 | 17:18 | Nothing was running. This message asked the Loss-Optimizer to commit run 2's log and start the unseen-seed and Docker checks. |
| 12 | 17:59 | The background checks had finished. This message pointed the Loss-Optimizer to the results, including the reference fault on seed 1009. |
| 13 | 18:02 | Asked the Coordinator to close Stage 3 on the committed evidence and open Stage 4. |
| 14 | 18:07 | Chose to close and freeze Stage 3 on `10e0f27`, record the remaining unseen-seed matrix as deferred, and open Stage 4. |

So the run was not free of human input after the first dispatch. Messages 2 to 4 recovered from a provider interruption, messages 5 to 12 restarted or pushed work that had stalled, and messages 13 and 14 decided when to close Stage 3 and move on to Stage 4. From 18:07 AST to the last seat message at 19:17 AST the band worked without human messages.

## Bad results the factory caught

**Stage 1, round 1: missing-field validation.** The Spec-Auditor rejected the first delivery because an advisory range with a missing field was not refused with 422. The Builder fixed it in round 2 (`3a7d91c`).

**Stage 1, rounds 2 and 3: plan latency.** The Spec-Auditor rejected round 2 because `/plans` took about 1 s at the allowed data volume (`27cbb5c`). The Builder fixed that in `22ada75`. In round 3 the auditor found that the fallback path for a package with no closer version still took about 1 s (`91423a8`). The Builder fixed it in round 4 (`d1d2d51`), and the dense plan probes then measured 0.35 s and 0.31 s. Both reviewers accepted `d1d2d51`, and the Coordinator closed Stage 1.

**Stage 1, loss.** The first delivery copied the starting policy exactly and closed 0% of the gap. The Loss-Optimizer proposed the CloseAll strategy, where each upgrade moves to the oldest released version outside every advisory open on that package. The Builder adopted it in round 2, and delivered loss then beat the starting policy by 31% to 43% on the measured seeds.

**Stage 3, round 1: wall-clock plan budget.** The Spec-Auditor passed 72 of 72 of its Stage 3 checks and 131 of 131 Stage 2 regression checks on `36f7225`, but rejected one item (`d78c319`). `make_plan` stopped searching at a 0.45 s wall-clock limit and returned no plan when it did, so the same input could give different plans on a slower machine. The Builder replaced the clock with a state-count budget and logged truncated searches (`58496c9`). The re-audit passed (`2a6a82c`), and the Loss-Optimizer's six largest-size runs logged 0 truncated plans.

**Stage 3, solo latency dispute on shared seed 31.** At 06:34 AST the Spec-Auditor rejected `58496c9` on latency. Its solo run of shared seed 31 at the largest size, built with Docker, ended with `POST /plans: no response within 1 s`, while parallel and bare runs of the same seed stayed under 1 s (0.88 s to 0.915 s). After the resumed session, the Builder tried a 0.3 s wall-clock budget in `a3bd9ef`. The Loss-Optimizer ran shared seed 31 alone in Docker twice on that revision, and both runs broke the 1 s limit (`820142b`, slowest 1.001 s at day 163; `17069da`, slowest 1.002 s at day 153), while the bare run passed at 0.781 s. The Spec-Auditor rejected it as well (`7c3f6f2`, `5130cac`).

**Stage 3, the fix.** The Builder bounded the plan search by work count with no clock in `10e0f27` (14:58 AST). On shared seed 31 at the largest size, the Builder's solo Docker run finished with loss 1,934,453,424 and a slowest request of 0.624 s (`4200833`). The Spec-Auditor ran it twice bare (0.431 s and 0.433 s, same loss), checked rule 4 on every plan day and caught a mutant with a work cap of 1000 (`56b8b58`). The Loss-Optimizer measured 0.444 s and 0.46 s in two bare runs and 0.762 s in its own Docker run, all with loss 1,934,453,424, and on unseen seed 1009 the delivered service finished with loss 1,136,800,596 and 0.3 s. The seed 1009 failure it first saw came from the reference policy, which does not return the `via` field (`de329f1`).

**Stage 4, interim review.** The Spec-Auditor probed `0940e5b` against the Stage 4 specification and found no rejection on the probed clauses (`8d44a31`). It changed the late-scan window from 14 to 15 days in a copy, and its probe failed on that copy, so the check can fail. It did not accept Stage 4, because weight 0 and `accepted_until`, the planner's handling of accepted exposures, the stage 3 import floor, restart survival and a fresh Docker build were still unverified.

Stage 2 went through one round with no rejections.

## Results by stage

| Stage | Revision in the folder | Formal status | Shipped checks, isolated |
|---|---|---|---|
| 1 | `d1d2d51` | Closed by Coordinator | 8/8 |
| 2 | `6667417` | Closed by Coordinator | 8/8 and 12/12 |
| 3 | `10e0f27` | Closed and frozen by Coordinator, two checks deferred | 8/8, 12/12 and 6/6 |
| 4 | `0940e5b` | Built and partly reviewed, not formally accepted | 8/8, 12/12, 6/6 and 6/6 |

The official `harness run --track exposure --repo . --all --mode isolated` on `fb5b9df` claimed all four folders, each with a share of 1.0. Loss figures are in `README.md` and in `evidence/`.

## Cost and token accounting

`harness usage` reads only Claude Code and Codex session logs, and it reports 0 sessions for this repository because every seat ran OpenCode. `usage.json` keeps the same schema and is filled from the OpenCode session database on the machine that ran the band, for the 82 sessions whose working directory is this repository and that produced assistant messages. Output includes reasoning tokens. Times are UTC as OpenCode stores them.

| Model | Sessions | Input | Cache write | Cache read | Output | Cost recorded by OpenCode |
|---|---|---|---|---|---|---|
| deepseek-v4-pro | 8 | 406,562 | 0 | 62,078,464 | 287,424 | $2.20 |
| deepseek-flash | 3 | 213,729 | 0 | 18,455,424 | 130,948 | $0.17 |
| claude-sonnet-5-5 | 25 | 1,164 | 2,068,859 | 27,358,545 | 223,575 | $10.15 |
| claude-haiku-5-5 | 46 | 1,870 | 2,051,009 | 35,431,931 | 262,723 | $0.82 |
| Total | 82 | | | | | $13.33 |

The resumed Anthropic phase, from 12:25 AST to the last seat message at 19:17 AST, accounts for $4.19 of that total: $3.75 on claude-sonnet-5-5 and $0.44 on claude-haiku-5-5. That phase ran under a fixed API budget cap of $4.19.

Three short Anthropic connection tests outside the repository cost about $0.03 more. Toy practice runs on DeepSeek cost about $0.36 and are not part of the Exposure run.

Cache reads are most of the tokens, which is why the cost per stage stayed modest.

## Time

The first seat message in the room was at 01:30 AST, and the last seat message was the Loss-Optimizer's Stage 4 timing report at 19:17 AST. Stage 1 closed at 03:34 AST, Stage 2 at 04:20 AST, Stage 3 was closed and frozen at 18:07 AST, and Stage 4 was committed at 18:22 AST. Pauses between sessions are inside that span.

## What failed or went wrong

- A provider error interrupted a review in Stage 1, and two recovery messages were not delivered before the third arrived.
- Docker and Band Desktop restarted once during Stage 2.
- The Coordinator spent its first Anthropic sessions on claude-sonnet-5-5 before moving to claude-haiku-5-5.
- The Spec-Auditor's failing solo run on shared seed 31 left no log, so the band could not compare it with the runs that passed.
- The 0.3 s wall-clock budget in `a3bd9ef` did not hold the Docker worst case, and two Docker runs broke the 1 s limit.
- The reference policy used for the Stage 3 unseen-seed comparison does not return `via`, so that comparison could not be completed.
- Stage 3 was closed with the multi-profile unseen-seed matrix and the `via` correctness check deferred, and Stage 4 was not formally accepted by both reviewers.

## Lessons learned

- Independent reviewers with their own scripts caught real problems that the Builder's checks and the shipped checks did not: validation, latency on fallback paths, and a clock-based search budget.
- A loss reviewer with a reference policy turned a correct but unimproved Stage 1 into one that loses 31% to 43% less.
- A latency verdict needs a saved per-request log and the run conditions (container limits, core count, solo or parallel). Without them the seats argued about numbers they could not reproduce.
- Bounding a search by work count instead of wall-clock time made the Stage 3 worst case reproducible across bare and Docker runs.
- A fixed budget works better when it is planned per stage from the start, with the leanest checks assigned first.
