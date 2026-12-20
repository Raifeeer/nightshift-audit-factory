#!/bin/bash
# Loss-Optimizer stage-3 10e0f27 checks, run strictly one after another.
# 1) bare unseen seed 1009 shared, largest, fresh server; 2) own Docker run shared seed 31, slowlog.
REPO=/workspace/dark-factory-work/exposure-submission
PY=/workspace/dark-factory-work/harness/.venv/bin/python
OUT=$REPO/evidence
bash $REPO/evidence/measure4_bare.sh /tmp/opencode/s3d 18521 shared 1009 > $OUT/stage-3-10e0f27-unseen1009-shared-bare-LO.txt 2>&1
docker rm -f s3-lo-10e >/dev/null 2>&1
docker run -d --name s3-lo-10e -p 127.0.0.1:18520:8080 s3-10e0f27-lo >/dev/null
sleep 3
$PY $REPO/evidence/measure3_slowlog.py --base-url http://127.0.0.1:18520 --profile shared 31 > $OUT/stage-3-10e0f27-shared31-docker-LO-slowlog.txt 2>&1
docker logs s3-lo-10e > $OUT/stage-3-10e0f27-docker-LO-container.txt 2>&1
docker stop s3-lo-10e >/dev/null
echo DONE >> $OUT/stage-3-10e0f27-shared31-docker-LO-slowlog.txt
