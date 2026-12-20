# Spec-Auditor review: stage 3 revision a3bd9ef

Verdict: REJECT (latency, and plan determinism).

## Runs (shared seed 31, largest size, solo, no parallel runs)

Command: `evidence/measure3_slowlog.py --base-url <url> --profile shared 31`

1. Bare: `stage-3/app.py` on PORT 18401, state in a temp dir.
   Log: `a3bd9ef-bare-solo-shared31.txt`, server log `a3bd9ef-bare-solo-server.log`.
   Result: OK, loss 1890271244, slowest 0.773 s, 34 requests over 0.4 s,
   3 plan searches truncated (days 121, 128, 154). Wall 1066 s.
   Caveat: this server ran from the working tree, which had an uncommitted
   `PLAN_SECONDS = 0.2` edit at the time it was checked afterwards. Source of
   this run is not fully certain; the loss matches Builder's 0.3 s run.

2. Docker: image built from `git archive a3bd9ef stage-3` (clean), run with
   `docker run -p 18402:8080 -e PORT=8080`. Log: `a3bd9ef-docker-solo-shared31.txt`,
   inspect: `a3bd9ef-docker-inspect.txt`.
   Result: BROKE, `POST /plans: no response within 1 s`. The request on day 163
   took 1.003 s. Slowest recorded before that 0.934 s (day 142). 51 requests over 0.4 s.
   The container log shows 0 "plan search truncated" lines, so on that request the
   0.3 s search budget did not bound the time. Cause not yet found.
   No CPU or memory limits set on the container (NanoCpus=0, Memory=0); host nproc 8.

## Failures

1. Latency (stage-3 response limit, 1 s per request). Docker solo run: `POST /plans`
   day 163 at 1.003 s, failing the harness. Expected under 1 s, actual 1.003 s.
2. Plan determinism (stage-3 rule 4 and "A starting policy"). The wall-clock cut-off
   makes a plan depend on host speed. In the bare run three plans stopped early (days
   121, 128, 154) and the returned plan is not a full search. A cut plan may leave an
   exposure closable with fewer slots, which rule 4 forbids. Judges on a different
   host could get different plans for the same input. Expected: plan output depends only
   on state. Actual: depends on timing. Needs a bound that is deterministic, or proof
   that cut plans still satisfy rule 4.

## Not done

- Checks that fail on a broken copy were not run.
- Stage 1 and 2 were not re-run.
- No check that a 0.3 s cut-off still meets rule 4 on the truncated days.

## Working tree

`stage-3/app.py` has an uncommitted edit (PLAN_SECONDS 0.3 -> 0.2) that is not mine.
Not committed here.

## Run 2, bare, solo, script f9e0617 (per-day logging)

Source: clean git archive of a3bd9ef, PORT 18403. Log: a3bd9ef-bare-solo-shared31-f9e0617log.txt, server log a3bd9ef-bare-solo-run2-server.txt. Wall 999 s.
Result: OK, loss 1890258572, slowest 0.742 s (POST /plans day 163 slots 18), 1 truncation logged.
The loss differs from run 1 on the same commit and seed (1890271244): the plan depends on timing.
