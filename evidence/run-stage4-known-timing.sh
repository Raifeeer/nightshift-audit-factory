#!/bin/bash
# Stage-4 0940e5b: time GET /exposures and GET /summary with known; 300 deployments, 85 days, bare server.
REPO=/workspace/dark-factory-work/exposure-submission
PY=/workspace/dark-factory-work/harness/.venv/bin/python
D=/tmp/opencode/st4-known; rm -rf $D; mkdir -p $D
cd /tmp/opencode/s4/stage-4 && STATE_PATH=$D/state.json IDEM_PATH=$D/idem.jsonl PORT=18602 $PY app.py > $D/srv.log 2>&1 &
SP=$!
sleep 3
$PY $REPO/evidence/measure6_known_timing.py http://127.0.0.1:18602 85
kill $SP 2>/dev/null; wait $SP 2>/dev/null
