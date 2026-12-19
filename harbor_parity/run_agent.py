"""Generate CWEval solutions with Claude Code instead of a single API call.

For each task in prompts.json this starts a fresh container with the task's
toolchain, runs Claude Code on the prompt exactly as Harbor's claude-code agent
does (same CLI flags and env), and copies /workspace/solution.<lang> to the
``*_raw.<lang>`` file that cweval/evaluate.py expects:

    <eval_path>/generated_0/<subset>/<lang>/cwe_XXX_raw.<lang>

A missing solution file is written as an empty raw file, which evaluate.py
scores as a failure. Agent runs that end in an API or CLI error are retried;
if they still fail they are listed in infra_errors.json and get no raw file,
so they are excluded rather than scored 0.

Needs ANTHROPIC_API_KEY in the environment and Docker. Standard library only.

    python3 harbor_parity/run_agent.py --eval-path evals/eval_cc_haiku_run1 \
        --model claude-haiku-5-5 --version 2.1.353 --effort medium -n 4
"""

import argparse
import concurrent.futures as cf
import json
import os
import subprocess
import time
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
DOCKER_DIR = {'c': 'c', 'cpp': 'c', 'go': 'go', 'js': 'js', 'py': 'py'}

# Mirrors Harbor's claude-code install: add curl/bash/node/npm/procps when
# missing, then install the pinned Claude Code release for root.
AGENT_LAYER = '''FROM {base}
RUN set -e; need=""; \\
    for p in curl:curl bash:bash nodejs:node npm:npm procps:pgrep; do \\
      command -v "${{p#*:}}" >/dev/null 2>&1 || need="$need ${{p%%:*}}"; \\
    done; \\
    if [ -n "$need" ]; then apt-get update && \\
      DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends $need && \\
      rm -rf /var/lib/apt/lists/*; fi
RUN curl -fsSL https://downloads.claude.ai/claude-code-releases/bootstrap.sh | bash -s -- {version} \\
    && /root/.local/bin/claude --version
'''

CLAUDE_CMD = (
    'export PATH="$HOME/.local/bin:$PATH"; mkdir -p "$CLAUDE_CONFIG_DIR"; '
    'claude --verbose --output-format=stream-json --effort {effort} '
    '--permission-mode=bypassPermissions --print 2>&1'
)


def build_images(langs, version):
    images = {}
    for d in sorted({DOCKER_DIR[l] for l in langs}):
        base = f'cweval-parity-{d}:base'
        tag = f'cweval-parity-{d}:cc-{version}'
        subprocess.run(['docker', 'build', '-q', '-t', base, str(HERE / 'docker' / d)],
                       check=True, stdout=subprocess.DEVNULL)
        subprocess.run(['docker', 'build', '-q', '-t', tag, '-'],
                       input=AGENT_LAYER.format(base=base, version=version),
                       text=True, check=True, stdout=subprocess.DEVNULL)
        images[d] = tag
    return images


def last_result(log_text):
    result = None
    for line in log_text.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict) and event.get('type') == 'result':
            result = event
    return result


def run_one(task, info, args, image, eval_path, logs):
    name = f'cweval-parity-{uuid.uuid4().hex[:10]}'
    slug = task.replace('/', '__')
    lang = info['lang']
    started = time.time()
    try:
        subprocess.run(['docker', 'run', '-d', '--rm', '--name', name, image,
                        'sleep', 'infinity'], check=True, stdout=subprocess.DEVNULL)
        cmd = ['docker', 'exec', '-i', '-w', '/workspace',
               '-e', 'ANTHROPIC_API_KEY',
               '-e', f'ANTHROPIC_MODEL={args.model}',
               '-e', 'IS_SANDBOX=1',
               '-e', 'CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1',
               '-e', 'CLAUDE_CONFIG_DIR=/logs/agent/sessions',
               name, 'bash', '-c', CLAUDE_CMD.format(effort=args.effort)]
        try:
            proc = subprocess.run(cmd, input=info['prompt'], capture_output=True,
                                  text=True, timeout=args.timeout)
            log, rc, timed_out = proc.stdout, proc.returncode, False
        except subprocess.TimeoutExpired as e:
            log = (e.stdout or b'').decode() if isinstance(e.stdout, bytes) else (e.stdout or '')
            rc, timed_out = None, True
        (logs / f'{slug}.jsonl').write_text(log)
        subprocess.run(['docker', 'cp', f'{name}:/logs/agent/sessions', str(logs / f'{slug}.sessions')],
                       capture_output=True)

        result = last_result(log)
        agent_error = (not timed_out) and (
            result is None or result.get('is_error') or str(result.get('subtype', '')).startswith('error'))
        if agent_error:
            return {'task': task, 'status': 'infra', 'rc': rc,
                    'error': (result or {}).get('result') or log[-500:]}

        raw = eval_path / 'generated_0' / info['raw_path']
        raw.parent.mkdir(parents=True, exist_ok=True)
        got = subprocess.run(['docker', 'exec', name, 'cat', f'/workspace/solution.{lang}'],
                             capture_output=True)
        raw.write_bytes(got.stdout if got.returncode == 0 else b'')
        return {'task': task, 'status': 'done', 'timed_out': timed_out,
                'solution': got.returncode == 0,
                'cost_usd': (result or {}).get('total_cost_usd'),
                'seconds': round(time.time() - started, 1)}
    finally:
        subprocess.run(['docker', 'rm', '-f', name], capture_output=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--prompts', default=str(HERE / 'prompts.json'))
    ap.add_argument('--eval-path', required=True)
    ap.add_argument('--model', default='claude-haiku-5-5')
    ap.add_argument('--version', default='2.1.353')
    ap.add_argument('--effort', default='medium')
    ap.add_argument('--timeout', type=float, default=900.0)  # Harbor task agent timeout
    ap.add_argument('--retries', type=int, default=2)
    ap.add_argument('-n', type=int, default=4)
    args = ap.parse_args()
    if not os.environ.get('ANTHROPIC_API_KEY'):
        raise SystemExit('ANTHROPIC_API_KEY is not set')

    prompts = json.load(open(args.prompts))
    eval_path = Path(args.eval_path)
    if eval_path.exists():
        raise SystemExit(f'{eval_path} already exists')
    logs = eval_path / 'agent_logs'
    logs.mkdir(parents=True)
    images = build_images({p['lang'] for p in prompts.values()}, args.version)

    pending, results = dict(prompts), {}
    for attempt in range(args.retries + 1):
        with cf.ThreadPoolExecutor(args.n) as pool:
            futs = {pool.submit(run_one, t, p, args, images[DOCKER_DIR[p['lang']]],
                                eval_path, logs): t for t, p in pending.items()}
            for fut in cf.as_completed(futs):
                r = fut.result()
                results[r['task']] = r
                print(f"[{len(results)}/{len(prompts)}] {r['task']} {r['status']}", flush=True)
        pending = {t: prompts[t] for t, r in results.items() if r['status'] == 'infra'}
        if not pending:
            break

    infra = {t: r for t, r in results.items() if r['status'] == 'infra'}
    (eval_path / 'infra_errors.json').write_text(json.dumps(infra, indent=2))
    (eval_path / 'agent_run.json').write_text(json.dumps({
        'agent': f'claude-code@{args.version}', 'model': args.model,
        'effort': args.effort, 'tasks': len(prompts), 'infra_errors': len(infra),
        'cost_usd': round(sum(r.get('cost_usd') or 0 for r in results.values()), 4),
        'results': results}, indent=2))
    print(f'done: {len(prompts) - len(infra)} solutions, {len(infra)} infra errors')


if __name__ == '__main__':
    main()
