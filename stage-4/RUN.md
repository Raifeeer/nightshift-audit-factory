# Exposure — stage 4

A self-contained HTTP service (Python standard library only, no third-party
packages). It tracks deployments, releases, advisories, exposures and patch plans.

## Build

```
docker build -t exposure-stage-4 .
```

## Run

```
docker run -p 8080:8080 -e PORT=8080 exposure-stage-4
```

The harness starts it as `docker run ... -e PORT=<port> -p <port>:8080`, so the
image listens on whatever `PORT` names (default 8080). State lives in
`/app/state.json` and `/app/idempotency.jsonl` inside the container's writable
layer and survives a restart, including SIGKILL.

No outbound network is used at run time. No manual setup is required.
