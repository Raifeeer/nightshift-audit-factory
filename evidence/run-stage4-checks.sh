#!/bin/bash
# Stage-4 0940e5b: largest size, unseen seeds, every profile; one fresh server per run, sequential.
REPO=/workspace/dark-factory-work/exposure-submission
PY=/workspace/dark-factory-work/harness/.venv/bin/python
SRC=/tmp/opencode/s4/stage-4
OUT=$REPO/evidence/stage-4-0940e5b-largest.txt
: > $OUT
for P in standard shared staggered interrupted; do
  for S in 2001 2002; do
    D=/tmp/opencode/st4-$P-$S; rm -rf $D; mkdir -p $D
    (cd $SRC && STATE_PATH=$D/state.json IDEM_PATH=$D/idem.jsonl PORT=18601 $PY app.py > $D/srv.log 2>&1) &
    SP=$!
    sleep 3
    $PY $REPO/evidence/measure5_stage4.py --largest --base-url http://127.0.0.1:18601 --profile $P $S >> $OUT 2>&1
    kill $SP 2>/dev/null; wait $SP 2>/dev/null; sleep 1
  done
done
echo DONE >> $OUT
