#!/bin/bash
# Loss-Optimizer stage-3 bare measurement, one fresh server per run, sequential.
# Usage: measure4_bare.sh SRC_DIR PORT PROFILE SEED [SEED...]  (SRC_DIR = git archive of stage-3)
SRC=$1; PORT=$2; PROF=$3; shift 3
PY=/workspace/dark-factory-work/harness/.venv/bin/python
REPO=/workspace/dark-factory-work/exposure-submission
for S in "$@"; do
  (cd "$SRC/stage-3" && mkdir -p /tmp/opencode/st-$PORT && STATE_PATH=/tmp/opencode/st-$PORT/state.json IDEM_PATH=/tmp/opencode/st-$PORT/idem.jsonl PORT=$PORT $PY app.py > /tmp/opencode/srv-$PORT.log 2>&1) &
  SPID=$!
  sleep 3
  echo "== profile=$PROF seed=$S largest port=$PORT"
  $PY $REPO/evidence/measure3.py --largest --profile $PROF --base-url http://127.0.0.1:$PORT $S
  kill $SPID 2>/dev/null; wait $SPID 2>/dev/null
  sleep 1
done
