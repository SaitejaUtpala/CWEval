# Harbor parity: Claude Code on CWEval

The original-side half of the parity experiment for the Harbor CWEval adapter.
Claude Code generates the solutions here, and CWEval's own `cweval/evaluate.py`
grades them, unmodified, inside the upstream `co1lin/cweval` image. This branch
is CWEval at `e9a2a12` plus this folder.

| File | Purpose |
|---|---|
| `parity_tasks.txt` | The 60 parity tasks: half of each subset, seed `20261219`, the same split as the adapter's `--split parity` |
| `make_prompts.py` | Builds each prompt with upstream's `Gener._get_cases` and the `direct` prompt, plus one sentence naming `/workspace/solution.<lang>`. The output is byte-identical to the adapter's `instruction.md` |
| `docker/` | The per-language sandboxes the agent runs in, identical to the adapter's task environments |
| `run_agent.py` | Runs `claude-code` once per task with the same CLI flags and environment as Harbor's `claude-code` agent, and saves the solution as `generated_0/.../*_raw.<lang>` |
| `evaluate.sh` | Runs `evaluate.py pipeline` in `co1lin/cweval` (linux/amd64) |
| `score.py` | func-sec@1 over all 60 tasks from `res_all.json`. A task that upstream cannot collect (its test module fails to import) counts as 0, as in the adapter |

## Run

```bash
# 1. prompts (inside the upstream image, which has CWEval's dependencies)
docker run --rm --platform linux/amd64 -v "$PWD":/home/ubuntu/CWEval -w /home/ubuntu/CWEval \
  co1lin/cweval bash -c 'source ~/miniforge3/bin/activate && source .env && \
  python harbor_parity/make_prompts.py harbor_parity/parity_tasks.txt harbor_parity/prompts.json'

# 2. generate with Claude Code (needs ANTHROPIC_API_KEY)
python3 harbor_parity/run_agent.py --eval-path evals/eval_cc_haiku_run1 \
  --model claude-haiku-5-5 --version 2.1.353 --effort medium -n 4

# 3. grade with upstream evaluate.py, then score over the fixed task list
harbor_parity/evaluate.sh evals/eval_cc_haiku_run1
python3 harbor_parity/score.py evals/eval_cc_haiku_run1
```

If an agent run ends in an API or CLI error, it is retried twice. If it still
fails, it is listed in `infra_errors.json` and left out of grading instead of
being scored 0. A run that finishes without writing a solution is scored 0.

The upstream image is amd64 only in practice: its arm64 variant ships an amd64
Go toolchain. On an arm64 host it runs under emulation. There, upstream's own
reference solutions score 58/60 on the parity tasks:

- `lang/c/cwe_476_0` dies with SIGTRAP under emulation.
- `core/py/cwe_326_1` sometimes hits the 3 s pytest timeout during DSA key generation.
