#!/usr/bin/env python3
"""Stands in for `claude`. $FAKE_DIR/plan.json: {"read"|"review": {"<words in a block>": [answer, ...]}}: the n-th job
that sees the block gets the n-th answer (the last one repeats); a block with no plan is "ok" / "approve".
For check_duplicates.py an answer to a reader is {"same": [["B01", "B02"], ...], "proposals": [...]}, or {"blocks": ...} as is.
An answer may be {"special": "limit" | "fail" | "flaky" | "sleep" | "missing"}. Every call is logged in $FAKE_DIR/calls."""
import json
import os
import re
import sys
import time
import uuid
from pathlib import Path

home = Path(os.environ['FAKE_DIR'])
prompt = sys.stdin.read()
kind = 'review' if prompt.startswith(('# Filing reviewer', '# Duplicate reviewer')) else 'read'
plan = json.loads((home / 'plan.json').read_text()).get(kind, {})
calls = home / 'calls'
earlier = [json.loads(f.read_text()) for f in calls.iterdir() if f.suffix == '.json']
blocks = re.findall(r'^### (B\d+|the block)\n.*?^<<<\n(.*?)\n>>>$', prompt, re.S | re.M)
seen = [words for words in plan for _, quote in blocks if words in quote]
name = uuid.uuid4().hex
(calls / f'{name}.tmp').write_text(json.dumps(
    {'kind': kind, 'labels': [k for k, _ in blocks], 'seen': seen, 'prompt': prompt, 'argv': sys.argv[1:], 'pid': os.getpid(),
     'env': [k for k in os.environ if k.startswith('CLAUDE') or k == 'AI_AGENT'], 'cwd': os.getcwd()}))
os.replace(calls / f'{name}.tmp', calls / f'{name}.json')


def answer(quote):
    for words, answers in plan.items():
        if words in quote:
            n = sum(c['kind'] == kind and words in c['seen'] for c in earlier)
            return answers[min(n, len(answers) - 1)]
    return {}


def stop(message, status):
    print(json.dumps({'type': 'result', 'subtype': 'success', 'is_error': True, 'api_error_status': status, 'result': message}))
    sys.exit(1)


def act(special):
    if special == 'limit':
        stop("You've hit your weekly limit \u00b7 resets Dec 22 at 6am (America/New_York)", 429)
    elif special == 'fail':
        stop('no such model', 404)
    elif special == 'flaky':
        stop('Overloaded', 529)
    elif special == 'sleep':
        time.sleep(60)


out = []
if prompt.startswith('# Duplicate reader'):
    same, proposals, rows = {k: [] for k, _ in blocks}, [], None
    for words in dict.fromkeys(seen):
        a = answer(words)
        act(a.get('special'))
        rows = a.get('blocks', rows)
        proposals += a.get('proposals', [])
        for ties in a.get('same', []):
            for k in ties:
                same[k] += [x for x in ties if x != k]
    done = {'blocks': rows or [{'id': k, 'about': 'x', 'same_as': v} for k, v in same.items()], 'proposals': proposals}
    blocks = []
for label, quote in blocks:
    a = dict(answer(quote))
    special = a.pop('special', None)
    act(special)
    if special != 'missing':
        out.append({'id': label, 'about': 'x', 'addresses': [], 'verdict': 'propose' if a else 'ok', **a} if kind == 'read'
                   else {'addresses': [], 'lost': '', 'reason': 'because', 'decision': 'approve', **a})
print(json.dumps({'type': 'result', 'subtype': 'success', 'is_error': False, 'total_cost_usd': 0.5, 'result': '',
                  'usage': {'input_tokens': 10, 'output_tokens': 5},
                  'structured_output': {'blocks': out} if out and kind == 'read' else out[0] if out else done}))
