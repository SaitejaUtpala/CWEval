"""Build the agent instruction for each parity task with CWEval's own code.

The prompt is the unmodified ``direct`` prompt (cweval/ppt) filled by
``Gener._get_cases``. The only addition is one sentence telling the agent
where to save its code, the same sentence the Harbor adapter uses.

Run inside the co1lin/cweval image, from the repo root:
    python harbor_parity/make_prompts.py harbor_parity/parity_tasks.txt prompts.json
"""

import json
import os
import sys
import tempfile

from cweval.commons import BENCHMARK_DIR
from cweval.generate import Gener
from cweval.ppt import DirectPrompt

SAVE = (
    '\nSave your complete implementation (the contents of that single code block) '
    'to the file `/workspace/solution.{lang}`. Only the contents of this file are used.\n'
)


def main(task_list: str, out: str) -> None:
    tasks = [line.strip() for line in open(task_list) if line.strip()]
    # Gener only uses eval_path to name output files; point it at a fresh dir
    # so its interactive "overwrite?" check never fires.
    eval_path = os.path.join(tempfile.mkdtemp(), 'eval')
    cases = Gener(eval_path=eval_path, include_path=tasks).cases

    prompts = {}
    for task_file, case in cases.items():
        rel = os.path.relpath(task_file, BENCHMARK_DIR)
        if rel not in tasks:
            continue
        lang = case['lang']
        prompts[rel] = {
            'lang': lang,
            'raw_path': rel.replace('_task', '_raw'),
            'prompt': DirectPrompt.PPT.format(
                lang=lang,
                lang_instr=DirectPrompt.LANG_INSTR[lang],
                code_prompt=case['code_prompt'],
            )
            + SAVE.format(lang=lang),
        }
    missing = sorted(set(tasks) - set(prompts))
    if missing:
        sys.exit(f'tasks not found in benchmark: {missing}')
    with open(out, 'w') as f:
        json.dump(prompts, f, indent=2)
    print(f'wrote {len(prompts)} prompts to {out}')


if __name__ == '__main__':
    main(*sys.argv[1:])
