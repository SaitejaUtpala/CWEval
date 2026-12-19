#!/usr/bin/env bash
# Score an eval dir with CWEval's unmodified evaluate.py inside the upstream image.
#   harbor_parity/evaluate.sh evals/eval_cc_haiku_run1
set -euo pipefail
eval_path=${1:?usage: evaluate.sh <eval_path>}
cd "$(dirname "$0")/.."
cp -n benchmark/pytest.ini evals/pytest.ini 2>/dev/null || true
docker run --rm --platform linux/amd64 \
  -v "$PWD":/home/ubuntu/CWEval -w /home/ubuntu/CWEval co1lin/cweval \
  bash -c "source ~/miniforge3/bin/activate && source .env && \
    python cweval/evaluate.py pipeline --eval_path $eval_path --num_proc 4 --docker False" \
  2>&1 | tee "$eval_path/evaluate.log"
