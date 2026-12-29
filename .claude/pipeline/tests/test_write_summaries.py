#!/usr/bin/env python3
"""Tests of write_summaries.py, each in its own throwaway repo with a fake `claude`. Run this file to run them in parallel."""
import json
import subprocess
import sys
import time
import tomllib
import unittest
import unittest.mock
from concurrent.futures import ThreadPoolExecutor

import test_check_filing as filing
from test_check_filing import block

import common
import write_summaries as ws

RUNNER = filing.RUNNER.replace('check_filing', 'write_summaries')
# plan.json: {"write" | "quotes" | "review": {"4_1": [answer, ...]}}: the n-th such job on a verse gets the n-th answer (the last
# one repeats). What an answer leaves out is filled in: every block "expounds", a sound summary, every quotation ok, "approve".
# The jobs on a whole chapter are kept apart, in checks/: {"divide" | "repeats" | "sources" | "lost" | "alone" | "mend" | "judge": [answer, ...]};
# by themselves they give every point to the first verse, find nothing, reject every finding and approve every edit.
FAKE = r'''#!/usr/bin/env python3
import json, os, re, sys, time, uuid
from pathlib import Path
home, prompt = Path(os.environ['FAKE_DIR']), sys.stdin.read()
whole = {'# Who tells what\n': 'divide', '# Checker: one': 'alone', '# Editor\n': 'mend', '# Reviewer of the edits\n': 'judge',
         '# The lead of a summary\n': 'lead', '# Reviewer of a lead\n': 'leadjudge', **{f'# Checker: {k}': k.split()[0] for k in ('repeats', 'sources', 'lost views')}}
if kind := next((k for start, k in whole.items() if prompt.startswith(start)), ''):
    (home / 'checks').mkdir(exist_ok=True)
    n = sum(f.name.startswith(kind + '_') for f in (home / 'checks').glob('*.json'))
    name = f'{kind}_{uuid.uuid4().hex}'
    (home / f'checks/{name}.tmp').write_text(json.dumps({'kind': kind, 'prompt': prompt}))
    os.replace(home / f'checks/{name}.tmp', home / f'checks/{name}.json')
    plan = json.loads((home / 'plan.json').read_text()).get(kind, [{}])
    a = plan[min(n, len(plan) - 1)]
    if a.get('special') == 'limit':
        print(json.dumps({'type': 'result', 'is_error': True, 'api_error_status': 429, 'result': "You've hit your weekly limit \u00b7 resets Dec 22 at 6am"}))
        sys.exit(1)
    if kind == 'divide':
        ids = re.findall(r'^### (D\d+): .*\n.*may go to: ([^,\n]+)', prompt, re.M)
        done = {'commentaries': [{'id': k, 'points': [{'gist': f'point of {k}', 'home': v}]} for k, v in ids], 'questions': []}
    elif kind == 'mend':
        ids = re.findall(r'^(\d+)\. \[', prompt, re.M)
        done = {'decisions': [{'finding': int(k), 'decision': 'reject', 'reason': 'no', 'told_at': {'verse': '', 'sentence': ''}} for k in ids], 'edits': []}
    elif kind == 'lead':
        done = {'lead': re.search(r'## The old lead\n<<<\n(.*?)\n>>>', prompt, re.S)[1], 'edits': []}
    elif kind in ('judge', 'leadjudge'):
        done = {'decision': 'approve', 'reason': 'sound', 'edits': []}
    else:
        done = {'findings': []}
    print(json.dumps({'type': 'result', 'is_error': False, 'result': '', 'total_cost_usd': 0.5, 'usage': {'input_tokens': 10, 'output_tokens': 5},
                      'structured_output': {**done, **a}}))
    sys.exit()
kind = 'review' if prompt.startswith('# Summary reviewer') else 'quotes' if '# YOUR TASK: your draft' in prompt else 'write'
ref = re.search(r'^# PACKET: .* (\S+)$', prompt, re.M)[1]
calls = home / 'calls'
n = sum((c := json.loads(f.read_text()))['kind'] == kind and c['ref'] == ref for f in calls.glob('*.json'))
name = uuid.uuid4().hex
(calls / f'{name}.tmp').write_text(json.dumps({'kind': kind, 'ref': ref, 'prompt': prompt, 'argv': sys.argv[1:]}))
os.replace(calls / f'{name}.tmp', calls / f'{name}.json')
plan = json.loads((home / 'plan.json').read_text()).get(kind, {}).get(ref, [{}])
a = dict(plan[min(n, len(plan) - 1)])
special = a.pop('special', None)
if special == 'sleep':
    time.sleep(60)
if special:
    status, message = {'limit': (429, "You've hit your weekly limit \u00b7 resets Dec 22 at 6am"), 'fail': (404, 'no such model')}[special]
    print(json.dumps({'type': 'result', 'is_error': True, 'api_error_status': status, 'result': message}))
    sys.exit(1)
packet = prompt.split('# PACKET', 1)[1]
blocks = re.findall(r'^### (B\d+)\nlink: (\S.*)$', packet, re.M)
ids = re.findall(r'^### (Q\d+):', packet, re.M)
levels = a.pop('levels', {})
if kind == 'write':
    rest = {'edits': []} if '# YOUR TASK: a published' in prompt else {'summary': '' if a.get('decline') else blocks[0][1] + ' says' + ' word' * 45 + '.'}
    done = {'blocks': [{'id': k, 'level': levels.get(k, 'expounds')} for k, _ in blocks if levels.get(k) != 'missing'], 'decline': '', **rest}
else:
    done = {'quotations': [{'id': k, 'refers_to': 'x', 'ok': k not in a.get('wrong', [])} for k in ids], 'edits': []}
    if kind == 'review':
        done |= {'reason': 'because', 'decision': 'approve', 'summary': ''}
a.pop('wrong', None)
print(json.dumps({'type': 'result', 'is_error': False, 'result': '', 'total_cost_usd': 0.5,
                  'usage': {'input_tokens': 10, 'output_tokens': 5}, 'structured_output': {**done, **a}}))
'''
LONG = ' ' + 'long ' * 100


def link(quote, name='Abel'):
    return f'[{name}](#c-{common.quote_hash(quote)})'


def text(*links, more='', words=45):
    return ' and '.join(links) + ' say' + ' word' * words + '.' + more


def edit(*pairs, reason='it was false'):
    return {'decision': 'edit', 'reason': reason, 'edits': [{'old': a, 'new': b} for a, b in pairs]}


class Sum(filing.Case):
    def setUp(self):
        super().setUp()
        fake = self.top / 'bin/claude'
        fake.unlink()
        fake.write_text(FAKE)
        fake.chmod(0o755)

    def plan(self, **kinds):
        (self.fake / 'plan.json').write_text(json.dumps(kinds))

    def start(self, *args, patch='', chapter='4'):
        return subprocess.Popen([sys.executable, '-c', RUNNER, str(self.pipe), patch, 'Colossians', chapter, *args],
                                env=self.env, cwd=self.top, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)

    def three(self, stem='4_1', *quotes):
        """Three commentaries, enough for a summary; the texts they hold."""
        quotes = [q + LONG for q in quotes or (f'one {stem}', f'two {stem}', f'three {stem}')]
        self.put(f'Abel/Colossians {stem}.toml', *map(block, quotes))
        return quotes

    def summary(self, stem='4_1'):
        p = self.repo / f'Summary/Colossians {stem}.toml'
        return tomllib.loads(p.read_text())['summary'] if p.exists() else None

    def result(self, chapter=4):
        return json.loads((self.pipe / f'runs/sum_Colossians_{chapter}/result.json').read_text())

    def report(self):
        return (self.pipe / 'runs/sum_Colossians_4/report.md').read_text()

    def kinds(self):
        return ' '.join(c['kind'] for c in self.calls())

    def forget(self):
        for f in (self.fake / 'calls').iterdir():
            f.unlink()


class Tests(Sum):
    # ---- units

    def test_gate_covering_and_packet(self):
        self.put('Abel/Colossians 3_24-4_2.toml', block('across ' + 'x' * 400))
        self.put('Abel/Colossians 4_1.toml', block('b ' + 'x' * 400), block('c ' + 'x' * 400))
        self.put('Abel/Colossians 4_2.toml', block('short'))                      # 4:2 has two only
        self.put('Basil/Colossians 4_5.toml', block('alone ' + 'x' * 3000))
        self.put('Basil/Colossians 4_6.toml', *[block(x + 'y' * 100) for x in 'abc'])   # too short
        self.put('CS Lewis/Colossians 4_7.toml', *[block(x + 'y' * 400) for x in 'abc'])
        self.put('CS Lewis/metadata.toml', 'default_year = 1950\nfather_category = "Reformation & Modern"\n')
        self.put('Basil/metadata.toml', 'default_year = -5\ncondemned_by_council = true\n')
        self.put('Summary/Colossians 4_9.txt', 'no toml')
        self.assertIn('3 to write', self.go('--dry-run'))
        self.assertEqual(self.calls(), [])
        self.go()
        packets = {c['ref']: c['prompt'] for c in self.calls('write')}
        self.assertEqual(sorted(packets), ['4_1', '4_5', '4_7'])
        for words in ('across', '* 4:1 colossians 4:1 text', '  3:24 colossians', 'Abel/Colossians 4_2.toml', 'filed under: Colossians 3_24-4_2'):
            self.assertIn(words, packets['4_1'])
        self.assertIn('date: AD 1950; Reformation & Modern\n', packets['4_7'])
        self.assertIn('date: 5 BC; condemned by a council\n', packets['4_5'])
        self.assertEqual(self.commits()[0], 'verse summaries colossians 4: 3 written, 0 revised, 0 removed (each approved by its reviewers)')
        self.clean()

    def test_file_format(self):
        q = self.three()
        self.go()
        h, body = ws.sha16('\n'.join(sorted(map(common.quote_hash, q)))), self.summary()['text'].strip()
        self.assertEqual((self.repo / 'Summary/Colossians 4_1.toml').read_text(), f"""# AI-generated summary of the commentaries filed on this verse (verse-summary skill).
# Not a church father: compiled into the verse_summary table. Regenerated, never appended to.
[summary]
generated = "{self.summary()['generated']}"
model = "{common.MODEL}"
input_hash = "{h}"
covering_hash = "{h}"
input_count = 3
text = '''
{body}
'''
""")

    def test_same_commentaries_share_one_summary(self):
        self.three('4_1-3')
        self.put('Basil/Colossians 4_3.toml', block('one more'))
        self.three('4_7-9')
        self.go()
        self.assertEqual(sorted(c['ref'] for c in self.calls('write')), ['4_1-2', '4_3', '4_7-9'])
        self.assertIn('on these verses', (self.repo / 'Summary/Colossians 4_7-9.toml').read_text())

    def test_separate_summaries_are_never_merged(self):
        self.three('4_1-3')
        self.go('--verses', '2')  # it is one passage: the whole of it
        self.assertIsNotNone(self.summary('4_1-3'))
        (self.repo / 'Summary/Colossians 4_1-3.toml').rename(self.repo / 'Summary/Colossians 4_2.toml')
        self.commit()
        self.forget()
        self.go()
        self.assertEqual(sorted(c['ref'] for c in self.calls('write')), ['4_1', '4_3'])

    def test_existing_ones(self):
        self.three('4_1')
        self.three('4_3-4')
        six = self.three('4_6')[0]
        self.three('4_8-9')
        self.go()
        old = self.summary('4_1')
        self.forget()
        self.assertIn('nothing to write', self.go())
        self.put('Basil/Colossians 4_4.toml', block('new here'))                   # a range stays a range
        self.put('Abel/Colossians 4_6.toml', block('one 4_6'), block('two'))       # two are left: kept
        (self.repo / 'Abel/Colossians 4_8-9.toml').rename(self.repo / 'Abel/Colossians 4_9.toml')  # 4:8 has nothing
        self.commit()
        self.plan(write={'4_6': [{'edits': [{'old': f'[Abel](#c-{common.quote_hash(six)})', 'new': link('one 4_6')}]}]})
        self.go()
        self.assertEqual(sorted((c['ref'], '# YOUR TASK' in c['prompt']) for c in self.calls('write')),
                         [('4_3-4', True), ('4_6', True), ('4_9', False)])
        self.assertEqual(self.summary('4_1'), old)
        self.assertIsNone(self.summary('4_8-9'))
        self.assertIn('1 written, 2 revised, 1 removed', self.commits()[0])
        self.put('Abel/Colossians 4_6.toml', block('one'))                         # one short one is left: removed
        self.commit()
        self.forget()
        self.go()
        self.assertEqual((self.summary('4_6'), self.calls()), (None, []))
        self.clean()

    def test_a_range_stays_until_its_verses_are_settled(self):
        self.three('4_8-9')
        self.go()
        (self.repo / 'Abel/Colossians 4_8-9.toml').rename(self.repo / 'Abel/Colossians 4_9.toml')
        self.commit()
        self.plan(review={'4_9': [edit(('.', '!')), edit(('!', '.'))] * 3})
        self.go()
        self.assertIsNotNone(self.summary('4_8-9'))
        self.assertEqual(sorted(o['status'] for o in self.result()['outcomes']), ['left', 'unresolved'])

    def test_a_range_is_split_at_once_or_not_at_all(self):
        both = self.three('4_1-3')
        self.put('Abel/Colossians 4_2.toml', block('for the second'))
        self.put('Abel/Colossians 4_3.toml', block('for the third'))
        self.old('4_1-3', [*both, 'for the second', 'for the third'])
        self.plan(review={'4_3': [edit(('.', '!')), edit(('!', '.'))] * 3})
        self.go('--rewrite')
        self.assertEqual(self.commits(), ['files'])
        self.assertEqual([o['status'] for o in self.result()['outcomes']], ['left', 'left', 'left', 'unresolved'])
        self.assertIn('held back while Colossians 4_1-3 stays', self.report())
        self.assertIn('nothing to write', self.go('--rewrite'))
        self.plan()
        self.put('Basil/Colossians 4_3.toml', block('new'))
        self.commit()
        self.forget()
        self.go('--rewrite')
        self.assertEqual(sorted(c['ref'] for c in self.calls()), ['4_3', '4_3'])  # the others are at hand
        self.assertEqual([self.summary(x) is not None for x in ('4_1-3', '4_1', '4_2', '4_3')], [False, True, True, True])

    def test_a_range_that_breaks_up_keeps_its_verses(self):
        self.three('4_1-3')
        self.go()
        (self.repo / 'Abel/Colossians 4_1-3.toml').unlink()
        for v in (1, 2):  # two each: enough to keep a summary, not for a new one; 4:3 has none
            self.put(f'Abel/Colossians 4_{v}.toml', block(f'x{v}'), block(f'y{v}'))
        self.three('4_6')
        self.commit()
        self.forget()
        self.plan(write={'4_2': [{'decline': 'one reading restated'}, {}]})
        self.go('--verses', '2')
        self.assertEqual(sorted(c['ref'] for c in self.calls('write')), ['4_1', '4_2', '4_2'])
        self.assertEqual([self.summary(x) is not None for x in ('4_1-3', '4_1', '4_2', '4_6')], [False, True, True, False])

    def test_deleted_by_hand(self):
        self.three()
        self.go()
        (self.repo / 'Summary/Colossians 4_1.toml').unlink()
        self.commit()
        self.go()
        self.assertIsNotNone(self.summary())

    def test_verses_option_and_huge_verse(self):
        for v in (1, 5, 7, 9):
            self.three(f'4_{v}')
        self.put('Summary/Colossians 4_3.toml', '[summary]\ncovering_hash = "x"\ntext = "t"\n')  # has no commentary now
        patch = 'write_summaries.MAX_CHARS = 1600'
        self.three('4_9', 'one' + LONG, 'two', 'three')
        self.go('--verses', '5,7-8', patch=patch)
        self.assertEqual(sorted(c['ref'] for c in self.calls('write')), ['4_5', '4_7'])
        self.assertIsNotNone(self.summary('4_3'))
        self.go(patch=patch)
        self.assertIsNone(self.summary('4_3'))
        self.assertIsNone(self.summary('4_9'))
        self.assertIn('not attempted unless named', self.report().split('For the owner')[1])
        self.go('--verses', '9', patch=patch)
        self.assertIsNotNone(self.summary('4_9'))
        for bad in ('19', 'x', '3-1'):
            self.assertIn('is no verse of', self.go('--verses', bad, code=1))

    def test_bad_filename_stops_the_chapter(self):
        self.put('Abel/Colossians 4_19.toml', block('x'))
        self.assertIn('is not a KJV verse', self.go(code=1))

    # ---- the writer

    def bad_draft(self, answer, message, verse='4_1'):
        """The answer is refused with this message, and three of them publish nothing."""
        self.plan(write={verse: [answer]})
        self.assertIn(message, self.go(code=1))
        self.assertEqual((self.kinds(), self.commits()), ('write write write', ['files']))
        self.assertIn(message, self.calls()[-1]['prompt'].split('ANSWER WAS REFUSED')[1])
        self.forget()

    def test_labels(self):
        self.three()
        self.bad_draft({'levels': {'B02': 'missing'}}, 'B02: not labelled')
        self.bad_draft({'blocks': [{'id': k, 'level': 'expounds'} for k in ('B01', 'B02', 'B03', 'B03')]}, 'B03: labelled more than once')

    def test_checks(self):
        one, two, three = self.three('4_1', 'one saw "the sea" and wept', 'two of Basil', 'three ran to the hill at dawn and slept')
        a, b, c = link(one), link(two), link(three)
        self.put('Cyril of Nowhere/metadata.toml', '')
        self.put('Basil/Colossians 4_1.toml', block('and more'))
        for summary, message in (
                (text('[Abel](#c-0123456789abcdef)'), 'is to no commentary'),
                (text(a.replace('Abel', 'Basil')), 'does not name Abel'),
                (text(a.replace('Abel', 'Zeno')), 'does not name Abel'),
                (text(a, '[Abel](http://x)'), 'not of the form'),
                (text(a, more='\n\nNo link in here.'), 'has no link: "No link'),
                ('# Title\n\n' + text(a), 'no headings'),
                (text(a, more=' So says Cyril.'), 'names Cyril, who'),
                (text(a, more=' He "ran to the hill".'), 'not linked there)'),         # in a block linked nowhere
                (text(a, more=f' He "ran to the hill".\n\n{c} too.'), 'not word for word'),  # linked in another paragraph
                (text(a, c, more=' He "saw the sea ... at dawn".'), 'not word for word'),    # spliced from two texts
                (text(c, more=' He "slept ... ran to the hill".'), 'not word for word'),     # in the wrong order
                (text(c, more=' He "ran to the hills".'), 'not word for word'),
                (text(c, more=' He "ran to the hill.'), 'without its partner'),
                (text(a, more=' He "said "no such thing" to them".'), 'use single'),
                (text(a, more=' He “said “no such thing” to them”.'), 'use single'),
                (text(a, more=' He "said—"no such thing"—to them".'), 'use single'),
                (text(a, more=' He “said ("no such thing") to them”.'), 'use single'),
                (text(a, more=' It is unanimous.'), '"unanimous": say who'),
                (text(a, more=' All three commentators agree.'), '"three commentators"'),
                (text(a, more=" '''"), "it has '''"),
                ('', 'a paragraph has no link: ""')):
            with self.subTest(message):
                self.bad_draft({'summary': summary}, message)
        self.bad_draft({'summary': text(a, b), 'levels': {'B02': 'nothing'}}, 'it links B02, which you labelled "nothing"')
        self.bad_draft({'summary': text(a), 'decline': 'one reading restated'}, 'not both')
        self.bad_draft({'summary': '', 'decline': 'no'}, 'needs a reason')
        good = text(a, b, c, more=' Basil "ran to the hill \u2026 and slept" by \u201cthe sea\u201d, of four fathers, "Colossians 4:1" (\\d).\n\n**More**: ' + c)
        self.plan(write={'4_1': [{'summary': 'No link.'}, {'summary': good}]})
        self.go()
        self.assertEqual(self.summary()['text'].strip(), good)  # its backslash too

    def test_length_is_a_target(self):
        a, b, c = (self.three(f'4_{v}')[0] for v in (1, 2, 3))
        self.plan(write={'4_1': [{'summary': text(link(a), words=5)}], '4_2': [{'summary': text(link(b), words=350)}],
                         '4_3': [{'summary': text(link(c), words=400)}]})
        self.go()
        self.assertEqual(self.kinds().split().count('write'), 3)  # nothing was asked again
        self.assertEqual(self.report().count('LONG:'), 1)
        self.assertIn('LONG: 402 words, where 40-240 are usual', self.report())
        for kind, words in (('write', '- up to 12: 120-440 words'), ('review', 'the usual length is 40-240)')):
            self.assertIn(words, self.calls(kind)[0]['prompt'])
        self.put('Basil/Colossians 4_3.toml', block('new'))
        self.commit()
        self.forget()
        self.plan(write={'4_3': [{'edits': [{'old': '.', 'new': ' word word.'}]}]})
        self.go()
        self.assertEqual((self.kinds(), 'Faults the script' in self.calls('review')[0]['prompt']), ('write review', False))

    def test_odd_commentaries(self):
        self.put('Abel/Colossians 4_1.toml', *["[[commentary]]\nquote=\"\"\"\n" + x + " ''' and \\\\ back" + LONG + '"""\n' for x in 'abc'])
        self.go()
        self.assertIsNotNone(self.summary())

    def test_quotation_list(self):
        far = 'far ' * 200
        one, two = f'{far}He mourned the bright day {far}then left {far}', f'the bright day{LONG}'
        self.put('Abel/Colossians 4_1.toml', block(one), block(two), block('three' + LONG))
        labels = {q: f'B0{i}' for i, q in enumerate((one, two), 1)}
        draft = text(link(one), link(two), more=' First. He says "the bright day ... then left" of it. Then "the bright day" and "text".')
        mended = {'wrong': ['Q1'], 'edits': [{'old': 'of it', 'new': 'of the night'}]}
        self.plan(write={'4_1': [{'summary': draft}]}, quotes={'4_1': [{'wrong': ['Q1']}, mended]})
        self.go()
        self.assertEqual(self.kinds(), 'write quotes quotes review')
        shown = self.calls('quotes')[0]['prompt'].split('### Q')
        self.assertEqual(len(shown), 3)  # "text" is only a word of the verse
        self.assertIn('In the draft: He says "the bright day ... then left" of it.\nIn ' + labels[one], shown[1])
        self.assertIn('He mourned >>>the bright day far', ' '.join(shown[1].split()))
        self.assertNotIn(f'In {labels[two]}', shown[1])
        self.assertIn(f'In {labels[one]}', shown[2])
        self.assertIn(f'In {labels[two]} (Abel): (it starts here) >>>the bright day<<<', shown[2])
        self.assertIn('Q1 not "ok", but there is no edit', self.calls('quotes')[1]['prompt'])
        self.assertIn('of the night', self.summary()['text'])
        self.assertIn('of the night', self.calls('review')[0]['prompt'])

    def test_declined(self):
        self.three()
        self.plan(write={'4_1': [{'decline': 'one reading restated'}]})
        self.go()
        self.assertNotIn(ws.KEPT, self.calls('review')[0]['prompt'])
        self.assertEqual((self.kinds(), self.commits(), self.summary()), ('write review', ['files'], None))
        self.assertIn('Reason: one reading restated', self.calls('review')[0]['prompt'])
        self.assertEqual([d['status'] for d in self.decisions()], ['declined'])
        self.go()
        self.assertEqual(self.kinds(), 'write review')
        self.put('Basil/Colossians 4_1.toml', block('new'))
        self.commit()
        self.go()
        self.assertEqual(self.kinds(), 'write review write review')

    def test_too_few_count(self):
        one, *_ = self.three('4_1')
        self.plan(write={'4_1': [{'summary': text(link(one)), 'levels': {'B02': 'scripture', 'B03': 'nothing'}}]})
        self.go()
        self.assertIn('too little: 1 of the 3 commentaries', self.report().split('Declined')[1])
        self.assertNotIn('scripture', self.calls('review')[0]['prompt'].split('# PACKET')[1])

    def test_a_published_summary_is_not_declined_while_enough_is_left(self):
        self.three()
        self.go()
        self.put('Abel/Colossians 4_1.toml', block('one'), block('two'))
        self.commit()
        one = link('one' + ' 4_1' + LONG)
        self.forget()
        ok = {'edits': [{'old': one, 'new': link('one')}]}
        self.plan(write={'4_1': [{'decline': 'one reading restated'}, ok]},
                  review={'4_1': [{'decision': 'decline', 'reason': 'one reading restated'}, {}]})
        self.go()
        for kind in ('write', 'review'):
            first, second = (c['prompt'] for c in self.calls(kind))
            self.assertEqual((first.count(ws.KEPT), second.count(ws.KEPT)), (1, 2))  # in the packet, and again when refused
            self.assertIn(ws.KEPT, second.split('REFUSED')[1])
        self.assertIn(link('one'), self.summary()['text'])
        self.put('Abel/Colossians 4_1.toml', block('one'), block('three'))  # but only one of them speaks of the verse
        self.commit()
        self.forget()
        self.plan(write={'4_1': [{'levels': {'B02': 'nothing'}}]})
        self.go()
        self.assertIsNone(self.summary())
        self.assertIn('0 written, 0 revised, 1 removed', self.commits()[0])

    def test_faults_of_the_published_text(self):
        one, two, three = self.three('4_1', 'one ran far', 'two sat', 'three')
        good = text(link(one), link(two), more=' It is.')
        self.plan(write={'4_1': [{'summary': good}]})
        self.go()
        path = self.repo / 'Summary/Colossians 4_1.toml'
        path.write_text(path.read_text().replace(' It is.', f' It is. He "three long long". She "was never there".\n\nNo link, "sat long".\n\n[Abel](#c-{"0" * 16}) "is gone".'))
        self.put('Basil/Colossians 4_1.toml', block('new'))
        self.commit()
        dead = {'old': f'[Abel](#c-{"0" * 16})', 'new': link(three)}
        self.plan(write={'4_1': [{}, {'edits': [dead]}, {'edits': [{'old': dead['old'] + ' "is gone"', 'new': link(three)},
                                                                  {'old': 'He "three', 'new': 'It "three'}]},
                                 {'edits': [{'old': dead['old'] + ' "is gone"', 'new': link(three)},
                                            {'old': ' She "was never there".', 'new': ''}]}]})
        self.forget()
        self.go(patch='common.ANSWER_ATTEMPTS = 5')
        refused = [c['prompt'].split('What is wrong with it:')[1] for c in self.calls('write')[1:]]
        self.assertEqual(len(refused), 3)
        self.assertIn('is to no commentary', refused[0])
        self.assertIn('"is gone"', refused[1])            # the paragraph of a dead link is not excused
        self.assertIn('nor in the verse: "was never there"', refused[1])  # nor a quotation found nowhere
        self.assertNotIn('three long long', refused[1])
        self.assertNotIn('no link', refused[1])
        self.assertNotIn('"is gone"', refused[2])
        self.assertIn('three long long', refused[2])       # nor what an edit touched
        listed = self.calls('review')[0]['prompt'].split('## Faults the script finds')[1]
        self.assertIn('"three long long" (it is in B', listed)
        self.assertIn('has no link: "No link', listed)
        self.assertIn('He "three long long"', self.summary()['text'])
        self.assertNotIn('was never there', self.summary()['text'])

    def test_a_touched_fault_must_be_mended(self):
        unit = {'published': {'text': 'He "was never there".'}, 'labels': {}, 'verses': [], 'book': 'x'}
        with unittest.mock.patch.object(ws, 'paragraph_faults', lambda p, u: [('wrong', 'was never there')]):
            self.assertEqual(ws.faults('He "was never there".', unit)[1][0], 'wrong')
            self.assertIn('wrong', ws.faults('She "was never there".', unit, [{'new': 'She "was never there".'}])[0])

    def test_import_declines(self):
        self.three()
        self.go('--dry-run')
        h = ws.sha16('\n'.join(sorted(common.quote_hash(f'{x} 4_1' + LONG) for x in ('one', 'two', 'three'))))
        row = {'key': 'k', 'tool': 'write_summaries', 'status': 'declined', 'stem': 'Colossians 4_1', 'covering_hash': h}
        rows, tool = self.top / 'rows.jsonl', self.pipe / 'write_summaries.py'
        rows.write_text(json.dumps(row) + '\n')

        def add(code):
            p = subprocess.run([sys.executable, str(tool), '--import-declines', str(rows)], env=self.env, capture_output=True, text=True)
            self.assertEqual(p.returncode, code, p.stdout + p.stderr)
        add(0)
        add(0)
        self.assertEqual(self.decisions(), [row])
        self.assertIn('nothing to write', self.go())
        rows.write_text(json.dumps({**row, 'status': 'applied'}) + '\n')
        add(2)
        self.assertEqual(self.decisions(), [row])

    # ---- dividing, and the chapter check

    def checks(self, kind):
        return [json.loads(f.read_text())['prompt'] for f in sorted((self.fake / 'checks').glob(f'{kind}_*.json'), key=lambda f: f.stat().st_mtime_ns)]

    def pair(self):
        """4:1 and 4:2, each with commentaries of its own, and one on both that both summaries tell; its text."""
        both = 'both of them' + LONG
        self.put('Basil/Colossians 4_1-2.toml', block(both))
        for v in (1, 2):
            q = self.three(f'4_{v}')
            self.texts[v] = text(link(q[0]), more=f' {link(both, "Basil")} tells of the sea in {v}. More.')
        self.plan(**self.written())
        return both

    texts = {}

    def written(self, **kinds):
        return {'write': {f'4_{v}': [{'summary': t}] for v, t in self.texts.items()}, **kinds}

    def telling(self, v, both):
        return {'verse': f'Colossians 4:{v}', 'sentence': f' {link(both, "Basil")} tells of the sea in {v}.'}

    def repeat(self, both):
        return {'findings': [{'tellings': [self.telling(1, both), self.telling(2, both)], 'problem': 'the sea twice'}]}

    @staticmethod
    def mend(*edits, told=('', ''), finding=1, decision='fix'):
        return {'decisions': [{'finding': finding, 'decision': decision, 'reason': 'because', 'told_at': dict(zip(('verse', 'sentence'), told))}],
                'edits': [{'finding': finding, 'verse': v, 'old': a, 'new': b} for v, a, b in edits]}

    def test_dividing(self):
        both = self.pair()
        ask = {'question': 'who speaks', 'home': '4:1', 'also': ['4:2']}
        points = [{'gist': 'the sea', 'home': '4:1'}, {'gist': 'the hill', 'home': 'Colossians 4:2'}, {'gist': 'a digression', 'home': ''}]
        self.plan(**self.written(divide=[{'commentaries': []}, {'commentaries': [{'id': 'D01', 'points': [{'gist': 'x', 'home': '4:9'}]}]},
                                         {'commentaries': [{'id': 'D01', 'points': points}], 'questions': [ask]}]))
        self.go()
        asked = self.checks('divide')
        self.assertEqual(len(asked), 3)
        self.assertIn('D01: answered 0 times', asked[1])
        self.assertIn('"4:9" is none of the verses it may go to', asked[2])
        self.assertIn('- 4:2: colossians 4:2 text (3 commentaries of its own)', asked[0])
        self.assertEqual(asked[0].count('### D'), 1)  # only what they share
        for kind in ('write', 'review'):
            one, two = (next(c['prompt'] for c in self.calls(kind) if c['ref'] == r).split('## Who tells what')[1] for r in ('4_1', '4_2'))
            for words in ('- yours: the sea', '- told elsewhere (4:2): the hill', '(no verse here): a digression', 'to be treated here in full: who speaks'):
                self.assertIn(words, one)
            for words in ('- yours: the hill', '- told elsewhere (4:1): the sea', 'treated at 4:1, to be named here in one sentence: who speaks'):
                self.assertIn(words, two)
        self.assertFalse(any('point' in f.name or 'divi' in f.name for f in self.repo.rglob('*') if 'runs' not in f.parts and 'prompts' not in f.parts))
        self.forget()
        self.put('Basil/Colossians 4_1-2.toml', block(both), block('more on both'))
        self.commit()
        self.plan()
        self.go()                                      # revisions: nothing is divided
        self.assertEqual((len(self.checks('divide')), 'Who tells what' in self.calls('write')[0]['prompt'].split('# PACKET')[1]), (3, False))

    def test_dividing_fails(self):
        self.pair()
        self.plan(**self.written(divide=[{'commentaries': []}]))
        self.assertIn('could not be divided', self.go(code=1))
        self.plan(**self.written(divide=[{'special': 'limit'}]))
        self.go(code=3)
        self.assertEqual((self.calls(), self.commits()), ([], ['files']))

    def test_nothing_shared_nothing_divided(self):
        self.three('4_1')
        self.go()
        self.assertEqual([len(self.checks(k)) for k in ('divide', 'repeats', 'lost', 'sources', 'alone', 'mend')], [0, 0, 1, 1, 1, 0])

    def test_a_repeat_is_mended(self):
        both = self.pair()
        first, gone = self.telling(1, both)['sentence'].strip(), self.telling(2, both)['sentence']
        self.plan(**self.written(
            repeats=[{'findings': [{'tellings': [self.telling(1, both), {'verse': '4:2', 'sentence': 'not there'}], 'problem': 'x'}]},
                     self.repeat(both), {}],
            mend=[self.mend(('4:2', gone, ''), told=('4:2', gone.strip())), self.mend(('4:2', gone, ''), told=('Colossians 4:1', first))],
            judge=[{'decision': 'edit', 'reason': 'it reads badly', 'edits': [{'verse': '4:2', 'old': 'More.', 'new': 'No more.'}]}, {}]))
        self.go()
        self.assertIn('is not in the summary of 4:2', self.checks('repeats')[1])
        self.assertIn('its "told_at" sentence is not in the summary', self.checks('mend')[1])
        self.assertEqual(self.summary('4_1')['text'].strip(), self.texts[1])
        self.assertEqual(self.summary('4_2')['text'].strip(), self.texts[2].replace(gone, '').replace('More.', 'No more.'))
        judged = self.checks('judge')
        self.assertEqual(len(judged), 2)
        self.assertIn('## Unchanged, where a point is said to stand\n\n### Summary of 4:1', judged[0])
        self.assertIn('Reason: it reads badly', judged[1].split('# HISTORY')[1])
        self.assertEqual([len(self.checks(k)) for k in ('repeats', 'alone', 'lost', 'sources')], [3, 3, 1, 2])  # then only what changed
        self.assertEqual(self.result()['check']['rounds'], [{'repeats': 1, 'sources': 0, 'lost': 0, 'alone': 0}, dict.fromkeys(ws.CHECKS, 0)])
        self.assertIn('1 paragraphs changed, 0 findings rejected', self.report())
        self.assertEqual((self.pipe / 'runs/sum_Colossians_4/draft_4_2.md').read_text().strip(), self.summary('4_2')['text'].strip())
        self.assertIn('nothing to write', self.go())
        self.assertIn('nothing to write', self.go('--rewrite'))  # it knows its own text again
        self.clean()

    def test_a_finding_against_the_sources(self):
        both = self.pair()
        told = [self.telling(2, both)]
        right = {'tellings': told, 'source': f'#c-{common.quote_hash(both)}', 'evidence': 'both of them', 'problem': 'no sea', 'weight': 'misleads'}
        self.plan(**self.written(
            sources=[{'findings': [{**right, 'evidence': 'neither of them'}]}, {'findings': [right]}, {}],
            mend=[self.mend(('4:2', 'tells of the sea', f'and {link("three 4_2" + LONG)} tell of nothing')), self.mend(('4:2', 'tells of the sea', 'speaks of both'))]))
        self.go()
        self.assertIn('the evidence is not word for word', self.checks('sources')[1])
        self.assertIn('Paragraphs that cite it:\n- on 4:1: ', self.checks('sources')[0])
        self.assertIn('was not linked there before', self.checks('mend')[1])
        self.assertIn(f'the commentary, #c-{common.quote_hash(both)}: "both of them"', self.checks('judge')[0])
        self.assertIn('speaks of both in 2', self.summary('4_2')['text'])

    def test_a_lost_view_is_told(self):
        self.pair()
        three = 'three 4_2' + LONG
        view = {'source': common.quote_hash(three), 'evidence': 'three 4_2 long', 'view': 'three is told'}
        self.plan(**self.written(lost=[{'findings': [{**view, 'verse': '4:1'}]}, {'findings': [{**view, 'verse': '4:2'}]}],
                                 mend=[self.mend(('4:2', 'More.', f'{link(three)} is told.'))]))
        self.go()
        self.assertIn('is not filed on 4:1', self.checks('lost')[1])
        self.assertIn(f'{link(three)} is told.', self.summary('4_2')['text'])

    def test_what_is_unclear_gets_no_new_claim(self):
        self.pair()
        self.plan(**self.written(
            alone=[{'findings': [{'sentence': 'More.', 'problem': 'more of what?', 'weight': 'minor'}]}, {}],
            mend=[self.mend(('4:1', 'More.', 'More, much as all of the others had said of it before him.')), self.mend(('4:1', 'More.', ''))]))
        self.go('--jobs', '1')
        self.assertIn('these edits add 12 words', self.checks('mend')[1])
        self.assertNotIn('More', self.summary('4_1')['text'])

    def both_decided(self, first, *edits):
        """An editor's answer on two findings: `first` on the first, and the second is mended by the edits."""
        a = self.mend(*edits, finding=2)
        return {**a, 'decisions': [{**a['decisions'][0], 'finding': 1, 'decision': first}, *a['decisions']]}

    unclear = {'findings': [{'sentence': 'More.', 'problem': 'more of what?', 'weight': 'minor'}]}

    def test_rejected_findings(self):
        both = self.pair()
        self.plan(**self.written(repeats=[self.repeat(both)], alone=[self.unclear, {}], mend=[self.both_decided('reject', ('4:1', ' More.', '')), {}]))
        self.go('--jobs', '1')
        asked = self.checks('repeats')
        self.assertNotIn('the sea twice', asked[0])
        self.assertIn('4:1, 4:2: the sea twice (rejected: because)', asked[1].split('## Settled')[1])
        self.assertEqual(len(asked), 2)  # and not again, as nothing changed after that
        self.assertEqual((self.result()['check']['left'], self.result()['check']['rejected']), ([], 2))

    def lost_view(self):
        """A view of the commentary that both summaries link already, for something else."""
        return {'findings': [{'verse': '4:2', 'source': common.quote_hash('both of them' + LONG), 'evidence': 'both of them', 'view': 'the hill'}]}

    def left(self):
        return [f['problem'].split(': ')[-1] for f in self.result()['check']['left']]

    def test_a_lost_view_stays_open_until_it_is_told(self):
        both = self.pair()
        add = self.mend(('4:2', 'More.', f'{link(both, "Basil")} has a hill. More.'))
        undo = {'decision': 'edit', 'reason': 'no', 'edits': [{'verse': '4:2', 'old': f'{link(both, "Basil")} has a hill. More.', 'new': 'More.'}]}
        self.plan(**self.written(lost=[self.lost_view()], mend=[add], judge=[undo, {}]))
        self.go()
        self.assertEqual(self.left(), ['the hill'])
        self.put('Basil/Colossians 4_2.toml', block('something new'))
        self.commit()
        self.plan(write={'4_2': [{'edits': [{'old': 'say word', 'new': 'said word'}]}]})
        self.go()                                      # revised, in another paragraph or not: `lost` is not asked of a revision
        self.assertEqual(self.checks('lost')[1:], [])
        self.assertIn('said word', self.summary('4_2')['text'])

    def test_another_edit_does_not_tell_a_lost_view(self):
        both = self.pair()
        shorter = self.mend(('4:2', 'tells of the sea', 'tells of it'), told=('4:1', self.telling(1, both)['sentence']))
        self.plan(**self.written(lost=[self.lost_view()], repeats=[self.repeat(both), {}], mend=[shorter, {'decisions': []}]))
        self.go('--jobs', '1', patch='write_summaries.EDIT_FINDINGS = 1')  # an editor for each: the first changes the paragraph
        self.assertIn('tells of it', self.summary('4_2')['text'])
        self.assertIn('the hill', self.checks('mend')[1])
        self.assertEqual(self.left(), ['the hill'])

    def test_open_findings_where_nothing_was_published_or_checked(self):
        both = self.pair()
        self.plan(**self.written(sources=[{'findings': [self.grave(both)]}, {}], mend=[{'decisions': []}]))
        self.go()
        self.assertEqual(self.left(), ['no sea'])
        self.put('Basil/Colossians 4_2.toml', block('something new'))
        self.commit()
        late = 'import write_summaries as w; old = w.Apply.settle\ndef f(self):\n p = common.ROOT / "Abel/Colossians 4_2.toml"\n ' \
               'p.write_text(p.read_text().replace("two 4", "2 4"))\n common.git("commit", "-qam", "x")\n return old(self)\nw.Apply.settle = f'
        self.plan(write={'4_2': [{'edits': []}]})
        self.go(patch=late, code=1)                    # stale: what is published is still as it was
        self.assertEqual(self.left(), ['no sea'])
        self.plan(write={'4_2': [{'edits': [{'old': 'say word', 'new': 'said word'}]}]},
                  sources=[{'findings': [{**self.grave(both), 'evidence': 'not his words'}]}])
        self.go()                                      # published, but the checker gave no valid answer
        self.assertEqual(self.left(), ['no sea'])
        self.put('Basil/Colossians 4_2.toml', block('something new'), block('and newer'))
        self.commit()
        self.plan(write={'4_2': [{'edits': []}]})
        self.go()                                      # checked, and nothing found
        self.assertEqual(self.left(), [])

    def led(self, body=60):
        """4:1 with a lead and two paragraphs, all from its first two commentaries; their links."""
        q = self.three('4_1', 'one of the hill', 'two of the sea', 'three')
        a, b = link(q[0]), link(q[1])
        self.old_lead = f'Two things are asked of {a} and of {b}? ' + 'word ' * 30 + 'here.'
        self.body = f'**The hill**: {a} has a hill.' + ' more' * body + f'.\n\n**The sea**: {b} has a sea.' + ' more' * body + '.'
        return a, b

    def lead_plan(self, **kinds):
        self.plan(write={'4_1': [{'summary': f'{self.old_lead}\n\n{self.body}'}]}, **kinds)

    def test_the_lead_is_written_last(self):
        a, b = self.led()
        good = f'{a} has a hill, and {b} perhaps a sea,' + ' so' * 30 + '.'
        self.lead_plan(lead=[{'lead': good + ' Why?'}, {'lead': 'Short.'}, {'lead': good, 'edits': [{'old': 'has a hill.', 'new': 'has a hill, asked of him.'}]}],
                       leadjudge=[{'decision': 'edit', 'reason': 'he is sure', 'edits': [{'old': 'perhaps a sea', 'new': 'a sea'}]}, {}])
        self.go()
        asked = self.checks('lead')
        self.assertEqual(len(asked), 3)
        self.assertIn('the lead has a question in it', asked[1])
        self.assertRegex(asked[2], r'the lead has 1 words: 15 to \d\d here')
        self.assertIn('Reason: he is sure', self.checks('leadjudge')[1].split('# HISTORY')[1])
        self.assertEqual(self.summary()['text'].strip(), good.replace('perhaps a sea', 'a sea') + '\n\n' + self.body.replace('has a hill.', 'has a hill, asked of him.'))
        self.assertEqual((self.pipe / 'runs/sum_Colossians_4/draft_4_1.md').read_text().strip(), self.summary()['text'].strip())
        self.assertIn('nothing to write', self.go('--rewrite'))

    def test_a_lead_that_is_not_approved(self):
        a, b = self.led()
        good = f'{a} has a hill, and {b} a sea,' + ' so' * 30 + '.'
        flip = [{'decision': 'edit', 'reason': 'no', 'edits': [{'old': x, 'new': y}]} for x, y in ((' a hill, and', ' the hill, and'), (' the hill, and', ' a hill, and'))]
        self.lead_plan(lead=[{'lead': good}], leadjudge=flip * 3)
        self.go()
        self.assertEqual(self.summary()['text'].strip(), f'{self.old_lead}\n\n{self.body}')
        self.assertIn('no new lead was approved, and the one from before stays: 4:1', self.report())

    def test_a_new_lead_tells_no_lost_view(self):
        a, b = self.led()
        good = f'{a} has a hill, and {b} a sea,' + ' so' * 30 + '.'
        view = {'verse': '4:1', 'source': common.quote_hash('one of the hill' + LONG), 'evidence': 'one of the hill', 'view': 'its snow'}
        self.old_lead = self.old_lead.replace(a, 'one')  # the old one doesn't cite him
        self.lead_plan(lead=[{'lead': good}], lost=[{'findings': [view]}], mend=[{'decisions': []}])
        self.go()
        self.assertIn(good, self.summary()['text'])
        self.assertEqual(self.left(), ['its snow'])

    def test_the_limit_of_a_lead_counts_what_moves_below_it(self):
        a, b = self.led(body=15)                       # some 40 words below: a lead of 40 at most
        long = f'{a} has a hill, and {b} a sea,' + ' so' * 45 + '.'
        self.lead_plan(lead=[{'lead': long}, {'lead': long, 'edits': [{'old': 'has a sea.', 'new': 'has a sea,' + ' moved' * 80 + '.'}]}])
        self.go()
        self.assertIn('15 to 40 here', self.checks('lead')[1])
        self.assertIn(long, self.summary()['text'])

    def test_something_stays_below_a_lead(self):
        q = self.three('4_1', 'one of the hill', 'two', 'three')
        a = link(q[0])
        self.old_lead, self.body = f'Of {a}? ' + 'word ' * 30 + 'here.', f'{a} has a hill' + ' more' * 40 + '.'
        self.lead_plan(lead=[{'lead': f'{a} has a hill,' + ' so' * 20 + '.', 'edits': [{'old': self.body, 'new': ''}]}])
        self.go()
        self.assertIn('nothing is left below the lead', self.checks('lead')[1])
        self.assertEqual(self.summary()['text'].strip(), f'{self.old_lead}\n\n{self.body}')

    def test_a_named_verse_is_written_anew(self):
        self.pair()
        self.go()
        self.forget()
        self.assertIn('nothing to write', self.go('--rewrite'))
        prompt = self.pipe / 'prompts/sum_write.md'
        prompt.write_text(prompt.read_text() + '\nBe brief.\n')
        self.commit()
        self.texts[2] = self.texts[2].replace('More.', 'Anew.')
        self.plan(**self.written())
        before = self.summary('4_1')
        self.go('--rewrite', '--verses', '2')
        self.assertEqual([c['ref'] for c in self.calls('write')], ['4_2'])
        self.assertIn('Anew.', self.summary('4_2')['text'])
        self.assertEqual(self.summary('4_1'), before)
        self.assertIn('### Summary of 4:1 (published)', self.checks('repeats')[-1])
        self.assertIn('nothing to write', self.go('--rewrite'))
        self.forget()
        self.go('--rewrite', '--verses', '2')          # and once more, with the same prompts: no old answer comes back
        self.assertEqual([c['ref'] for c in self.calls('write')], ['4_2'])

    def test_no_lead_to_write(self):
        self.three('4_1')                              # a single paragraph
        self.go()
        self.assertEqual(self.checks('lead'), [])

    def test_a_revision_gets_a_new_lead_only_if_it_changes(self):
        a, b = self.led()
        good = f'{a} has a hill, and {b} a sea,' + ' so' * 30 + '.'
        self.lead_plan(lead=[{'lead': good}])
        self.go()
        for i, edits in enumerate(([], [{'old': 'has a hill. more', 'new': 'had a hill. more'}])):
            self.put('Basil/Colossians 4_1.toml', *[block(f'new {k}') for k in range(i + 1)])
            self.commit()
            self.plan(write={'4_1': [{'edits': edits}]})
            self.go()
            self.assertEqual(len(self.checks('lead')), 1 + i)

    def test_open_points_of_an_old_lead_are_gone_with_it(self):
        a, b = self.led()
        good = f'{a} has a hill, and {b} a sea,' + ' so' * 30 + '.'
        self.lead_plan(lead=[{'lead': good}], mend=[{'decisions': []}], alone=[{'findings': [
            {'sentence': x, 'problem': x, 'weight': 'minor'} for x in ('Two things are asked', 'has a sea')]}])
        self.go()
        self.assertEqual(self.left(), ['has a sea'])

    def test_a_question_that_names_its_home_again(self):
        self.pair()
        self.plan(**self.written(divide=[{'questions': [{'question': 'who speaks', 'home': '4:1', 'also': ['4:1', '4:2', '4:2']}]}]))
        self.go()
        self.assertEqual(len(self.checks('divide')), 1)

    def test_a_lost_view_that_no_editor_answers(self):
        self.pair()
        self.plan(**self.written(lost=[self.lost_view()], mend=[{'decisions': []}]))
        self.go()
        self.assertEqual(self.left(), ['the hill'])
        self.three('4_9')
        self.commit()
        self.go()
        self.assertEqual(self.left(), ['the hill'])
        (self.repo / 'Basil/Colossians 4_1-2.toml').unlink()  # its commentary is gone
        self.three('4_10')
        self.commit()
        old, new = text(link('one 4_1' + LONG)), 'x'
        self.plan(write={f'4_{v}': [{'edits': [{'old': f' {link("both of them" + LONG, "Basil")} tells of the sea in {v}.', 'new': ''}]}] for v in (1, 2)})
        self.go()
        self.assertEqual(self.left(), [])

    def test_a_reworded_sentence_is_checked_again(self):
        both = self.pair()
        reworded = self.mend(('4:2', 'tells of the sea', 'tells of a sea'), told=('4:1', self.telling(1, both)['sentence']))
        self.plan(**self.written(sources=[{'findings': [self.grave(both)]}, {}], alone=[self.unclear, {}], repeats=[{}, self.repeat(both), {}],
                                 mend=[self.mend(('4:1', ' More.', '')), *[{'decisions': []}] * 3, reworded]))
        self.go('--jobs', '1', patch='write_summaries.EDIT_FINDINGS = 1')
        self.assertIn('tells of a sea in 2', self.summary('4_2')['text'])
        second, third = self.checks('sources')[1:]
        self.assertNotIn('no sea', second.split('## Settled')[1] if 'tells of the sea in 2' not in second else '')
        self.assertIn('tells of a sea in 2', third)    # asked of the new wording, without a word of what was open on the old
        self.assertNotIn('no sea', third.split('## Settled')[1])

    def test_an_upheld_finding_is_not_called_rejected(self):
        both = self.pair()
        self.plan(**self.written(sources=[{'findings': [self.grave(both)]}, {}],
                                 judge=[{'decision': 'edit', 'reason': 'it is right', 'edits': [{'verse': '4:2', 'old': 'of the sea', 'new': 'of both'}]}, {}]))
        self.go()
        check = self.result()['check']
        self.assertEqual((check['changed'], check['rejected'], check['left']), (1, 0, []))
        self.assertNotIn('no sea', self.checks('sources')[1].split('## Settled')[1])

    def test_the_second_pair_of_eyes_has_the_commentary(self):
        both = self.pair()
        grave = {'findings': [{'sentence': self.telling(1, both)['sentence'].strip(), 'problem': 'odd', 'weight': 'misleads'}]}
        self.plan(**self.written(alone=[grave, {}]))
        self.go('--jobs', '1')
        self.assertIn('both of them long', self.checks('judge')[0].split('## The commentaries')[1])

    def test_one_open_question_a_verse(self):
        self.pair()
        self.put('Abel/Colossians 4_1-2.toml', block('second on both' + LONG))
        q = {'question': 'who speaks', 'home': '4:1', 'also': ['4:2']}
        self.plan(**self.written(divide=[{'questions': [q, {**q, 'question': 'where'}]}, {'questions': [q]},
                                         {'questions': [{**q, 'home': '4:2', 'also': ['4:1']}]}]))
        self.go(patch='write_summaries.DIVIDE_CHARS = 1')
        asked = self.checks('divide')
        self.assertEqual(len(asked), 3)
        self.assertIn('4:1 has more than one open question', asked[1])
        self.assertIn('- an open question, treated at 4:1, named at 4:2: who speaks', asked[2])
        two = next(c['prompt'] for c in self.calls('write') if c['ref'] == '4_2')  # the part before has settled it
        self.assertIn('treated at 4:1, to be named here', two)
        self.assertNotIn('to be treated here in full', two)

    def test_stale_beside_what_the_check_changed(self):
        both = self.pair()
        self.three('4_9')
        self.plan(**self.written(repeats=[self.repeat(both), {}],
                                 mend=[self.mend(('4:2', self.telling(2, both)['sentence'], ''), told=('4:1', self.telling(1, both)['sentence']))]))
        self.go('--no-apply')
        code = 'import write_summaries as w; old = w.Apply.settle\ndef f(self):\n p = common.ROOT / "Abel/Colossians 4_1.toml"\n ' \
               'p.write_text(p.read_text().replace("two 4", "2 4"))\n common.git("commit", "-qam", "x")\n return old(self)\nw.Apply.settle = f'
        self.go(patch=code, code=1)
        self.assertEqual({o['stem'][11:]: o['status'] for o in self.result()['outcomes']}, {'4_1': 'stale', '4_2': 'stale', '4_9': 'applied'})

    def test_a_resumed_check_goes_the_same_way(self):
        self.pair()
        self.plan(**self.written(alone=[{'findings': [{'sentence': 'nowhere', 'problem': 'x', 'weight': 'minor'}]}] * 3 + [{}]))
        self.go('--no-apply', '--jobs', '1')
        n = len(self.checks('alone'))
        self.plan(**self.written(alone=[self.unclear], mend=[self.mend(('4:1', 'More.', ''))]))
        self.go()
        self.assertEqual((len(self.checks('alone')), self.checks('mend')), (n, []))
        self.assertEqual(self.summary('4_1')['text'].strip(), self.texts[1])

    def test_a_trial_does_not_close_what_is_open(self):
        both = self.pair()
        self.plan(**self.written(sources=[{'findings': [self.grave(both)]}, {}], mend=[{'decisions': []}]))
        self.go()
        self.plan(**self.written())
        self.go('--rewrite', '--no-apply', patch='write_summaries.GENERATION += 1; common.MODEL = "another"')
        self.assertIn('no sea', self.left())

    def test_names(self):
        names = {'4:1-3': [(4, 1), (4, 2), (4, 3)], '4:4': [(4, 4)]}
        for said, meant in (('4:2', '4:1-3'), ('Colossians 4:1-3', '4:1-3'), ('4:4 (published)', '4:4'), ('4:9', '4:9'), ('Susanna', 'Susanna'), ('', '')):
            self.assertEqual(ws.label(said, names), meant)

    def test_edits_that_are_never_approved(self):
        both = self.pair()
        gone = self.telling(2, both)['sentence']
        flip = [{'decision': 'edit', 'reason': 'bad', 'edits': [{'verse': '4:2', 'old': a, 'new': b}]} for a, b in (('More', 'Less'), ('Less', 'More'))]
        self.plan(**self.written(repeats=[self.repeat(both), {}], mend=[self.mend(('4:2', gone, ''), told=('4:1', self.telling(1, both)['sentence']))],
                                 judge=(flip * 3)[:ws.MAX_EDITS + 1] * 2))
        self.go()
        self.assertEqual((len(self.checks('mend')), len(self.checks('judge'))), (2, 2 * (ws.MAX_EDITS + 1)))  # a second editor had it
        self.assertIn('not applied: no reviewer approved the edits', self.report())
        self.assertEqual(self.summary('4_2')['text'].strip(), self.texts[2])  # as its own reviewers approved it
        self.assertEqual([f['problem'] for f in self.result()['check']['left']], ['the sea twice'])

    def test_an_editor_without_a_valid_answer(self):
        both = self.pair()
        self.plan(**self.written(repeats=[self.repeat(both), {}], mend=[{'decisions': []}]))
        self.assertIn('going on without it', self.go())
        self.assertEqual((len(self.checks('mend')), len(self.commits())), (6, 2))  # three answers of each of two editors
        self.assertIn('not applied: the script refused the edits (decided 0 times)', self.report())
        self.assertEqual([f['problem'] for f in self.result()['check']['left']], ['the sea twice'])
        self.assertEqual(self.summary('4_2')['text'].strip(), self.texts[2])

    def odd(self, *sentences, **kinds):
        """4:1 with a paragraph of two sentences for each of its commentaries, and these findings on it; its text."""
        a, b, c = map(link, self.three())
        told = '\n\n'.join([f'{a} and {b} and {c} speak here' + ' word' * 20 + '.', f'**One**: {a} is odd. This is one.',
                            f'**Two**: {b} is dim. This is two.', f'**Three**: {c} is dark. This is three.'])
        self.plan(write={'4_1': [{'summary': told}]}, alone=[{'findings': [{'sentence': x, 'problem': f'why "{x}"?', 'weight': 'minor'} for x in sentences]}, {}], **kinds)
        return told

    @staticmethod
    def decide(**said):
        """An editor's answer: n1=[(old, new), ...] mends finding 1 of 4:1 so, n2='reject' rejects finding 2."""
        said = {int(k[1:]): v for k, v in said.items()}
        return {'decisions': [{'finding': n, 'decision': 'reject' if v == 'reject' else 'fix', 'reason': f'reason {n}', 'told_at': {'verse': '', 'sentence': ''}}
                              for n, v in said.items()],
                'edits': [{'finding': n, 'verse': '4:1', 'old': a, 'new': b} for n, v in said.items() if v != 'reject' for a, b in v]}

    three_odd = 'is odd.', 'is dim.', 'is dark.'
    too_long = [('is dim.', 'is dim, as all of them said about it before.')]

    def test_one_bad_edit_does_not_undo_the_others(self):
        bad = self.decide(n1=[('is odd', 'is one')], n2=self.too_long, n3=[('is dark', 'is three')])
        told = self.odd(*self.three_odd, mend=[bad] * 3 + [self.decide(n1=[('is dim', 'is two')])])
        out = self.go('--jobs', '1')
        self.assertIn('1 findings not applied, for another editor: the script refused the edits (what is unclear', out)
        self.assertIn('these edits add 8 words, where 6 at most are allowed)', out)
        self.assertEqual(self.summary()['text'].strip(), told.replace('is odd', 'is one').replace('is dim', 'is two').replace('is dark', 'is three'))
        first, second = self.checks('judge')
        self.assertIn('is dim. This is two.', first.split('## AFTER')[1])
        self.assertRegex(first, r'2\. \[alone, minor\] why "is dim\."\?\n.*\n   EDITOR: nothing yet\.')
        self.assertEqual((first.count('EDITOR: fix'), first.count('EDITOR: nothing yet')), (2, 1))
        self.assertNotIn('nothing yet', second)
        asked = self.checks('mend')
        self.assertEqual(len(asked), 4)
        self.assertIn('may add at most 6 words', asked[0])
        self.assertIn('1. [alone, minor] why "is dim."?', asked[3])
        self.assertNotIn('is odd', asked[3])
        self.assertIn('why "is dim."? (to be mended yet)', self.checks('alone')[1])
        check = self.result()['check']
        self.assertEqual((check['changed'], check['left'], [r.get('again') for r in check['rounds']]), (3, [], [None, 1, None]))
        self.assertIn('check 2: nothing found; 1 from the check before go to another editor', self.report())
        self.assertNotIn('not applied', self.report())

    def test_a_bad_edit_that_stays_bad_is_reported(self):
        bad = self.decide(n1=[('is odd', 'is one')], n2=self.too_long, n3='reject')
        told = self.odd(*self.three_odd, mend=[bad] * 3 + [self.decide(n1=self.too_long)])
        self.go('--jobs', '1')
        self.assertEqual(self.summary()['text'].strip(), told.replace('is odd', 'is one'))
        check = self.result()['check']
        self.assertEqual(([f['problem'] for f in check['left']], check['rejected'], len(self.checks('mend'))), (['why "is dim."?'], 1, 6))
        self.assertIn('  - not applied: the script refused the edits (what is unclear is mended by rewording or cutting, and these edits add 8 words, '
                      'where 6 at most are allowed)\n', self.report())
        self.assertIn('- 1 of the findings below had an editor, but no edits that could be used', self.report())
        self.assertIn('check 3: nothing had changed, so nothing was read again', self.report())
        self.assertEqual(list((self.pipe / 'runs/sum_Colossians_4').glob('unit_check_edit_1*')), [])  # the refused answer is not used by a later run

    def test_what_rests_on_a_refused_edit_goes_with_it(self):
        sentences = 'is dim.', 'This is two.', 'is odd.'
        for second in ('reject', [], [('This is two.', '')]):
            with self.subTest(second):
                self.setUp()
                bad = self.decide(n1=self.too_long, n2=second, n3=[('is odd', 'is one')])
                told = self.odd(*sentences, mend=[bad] * 3 + [self.decide(n1=[('is dim', 'is two')], n2='reject')])
                self.go('--jobs', '1')
                self.assertEqual(self.checks('judge')[0].count('EDITOR: nothing yet'), 2)
                self.assertIn('This is two.', self.checks('judge')[0].split('## AFTER')[1])
                self.assertIn('2. [alone, minor] why "This is two."?', self.checks('mend')[3])
                self.assertEqual(self.summary()['text'].strip(), told.replace('is odd', 'is one').replace('is dim', 'is two'))
                self.assertEqual((self.result()['check']['left'], self.result()['check']['rejected']), ([], 1))

    def test_a_repeat_is_kept_or_dropped_whole(self):
        both = self.pair()
        gone, first = self.telling(2, both)['sentence'], self.telling(1, both)['sentence']
        cut = self.mend(('4:2', gone, ''), told=('4:1', first))
        bad = {'decisions': [*cut['decisions'], {**cut['decisions'][0], 'finding': 2, 'told_at': {'verse': '', 'sentence': ''}}],
               'edits': [*cut['edits'], {'finding': 2, 'verse': '4:1', 'old': ' More.', 'new': ' More of it, as all of them said about it before.'}]}
        self.plan(**self.written(repeats=[self.repeat(both), {}], alone=[self.unclear, {}], mend=[bad]))
        self.go('--jobs', '1')
        self.assertEqual([self.summary(f'4_{v}')['text'].strip() for v in (1, 2)], [self.texts[1], self.texts[2]])  # 4:1 tells it, so nothing is cut at 4:2
        self.assertEqual((self.checks('judge'), sorted(self.left())), ([], ['more of what?', 'the sea twice']))

    def test_findings_that_do_not_exist(self):
        for n in (0, 9):
            with self.subTest(n):
                self.setUp()
                bad = self.decide(n1=[('is odd', 'is one')], n2=self.too_long, n3=[('is dark', 'is three')], **{f'n{n}': [('This is three.', '')]})
                told = self.odd(*self.three_odd, mend=[bad] * 3 + [{}])
                self.go('--jobs', '1')
                self.assertIn(f'there is no finding {n}', self.checks('mend')[1])
                self.assertEqual(self.summary()['text'].strip(), told.replace('is odd', 'is one'))  # whose the odd edit is isn't known: 3 waits too
                self.assertIn('2. [alone, minor] why "is dark."?', self.checks('mend')[3])

    def test_all_faults_are_named_at_once(self):
        bad = self.decide(n1=[('is nowhere', 'is one')], n2=self.too_long, n3='reject')
        self.odd(*self.three_odd, mend=[bad, {}])
        self.go('--jobs', '1')
        for words in ('is there 0 times', 'these edits add 8 words'):
            self.assertIn(words, self.checks('mend')[1])

    def test_a_second_editor_after_edits_that_no_reviewer_approved(self):
        flip = [{'decision': 'edit', 'reason': 'bad', 'edits': [{'verse': '4:1', 'old': a, 'new': b}]} for a, b in (('a plain', 'a bare'), ('a bare', 'a plain'))]
        told = self.odd('is odd.', mend=[self.decide(n1=[('is odd', 'is a plain')]), self.decide(n1=[('is odd', 'is new')])], judge=[*flip, *flip, flip[0], {}])
        out = self.go('--jobs', '1')
        self.assertIn('1 findings not applied, for another editor: no reviewer approved the edits', out)
        self.assertEqual(self.summary()['text'].strip(), told.replace('is odd', 'is new'))
        self.assertEqual(self.result()['check']['left'], [])

    def test_a_check_with_a_refused_answer_resumes(self):
        bad = self.decide(n1=[('is odd', 'is one')], n2=self.too_long, n3=[('is dark', 'is three')])
        told = self.odd(*self.three_odd, mend=[bad] * 3 + [{'special': 'limit'}, self.decide(n1=[('is dim', 'is two')])])
        self.go('--jobs', '1', code=3)
        self.assertIsNone(self.summary())
        self.go('--jobs', '1')
        self.assertEqual((len(self.checks('mend')), len(self.checks('judge'))), (5, 2))  # only the second editor was asked again
        self.assertEqual(self.summary()['text'].strip(), told.replace('is odd', 'is one').replace('is dim', 'is two').replace('is dark', 'is three'))

    def two_lost(self, *second):
        """Two views lost from one commentary; the first is told by a sound edit, the edit for the second is refused."""
        a = self.three()[0]
        view = {'verse': '4:1', 'source': common.quote_hash(a), 'evidence': 'one 4_1 long'}
        bad = self.decide(n1=[('This is one.', f'This is one, and {link(a)} tells at length of the hill as well.')],
                          n2=[('This is two.', f'This is two, and {link(a)} tells of the river with all the fathers.')])
        self.odd(lost=[{'findings': [{**view, 'view': 'the hill'}, {**view, 'view': 'the river'}]}], mend=[bad] * 3 + list(second))
        return a

    def test_a_lost_view_is_not_told_by_the_edit_for_another(self):
        a = self.two_lost({})
        self.go('--jobs', '1')
        self.assertIn('the river', self.checks('mend')[3])      # which the second editor rejects
        self.assertNotIn('the hill;', self.checks('mend')[3])
        self.assertEqual(self.result()['check']['rejected'], 1)
        self.assertIn(f'{link(a)} tells at length of the hill', self.summary()['text'])

    def test_a_lost_view_that_is_refused_twice_is_reported(self):
        a = 'one 4_1' + LONG
        self.two_lost(self.decide(n1=[('This is two.', f'This is two, and {link(a)} tells of the river with all the fathers.')]))
        self.go('--jobs', '1')
        self.assertEqual((self.left(), len(self.checks('mend'))), (['the river'], 6))
        self.assertIn('not applied: the script refused the edits (', self.report())

    def test_a_rejection_that_rests_on_a_refused_edit_is_not_final(self):
        source = {'verse': '4:1', 'source': common.quote_hash('one 4_1' + LONG), 'evidence': 'one 4_1 long', 'view': 'the hill'}
        self.odd('is dim.', lost=[{'findings': [source]}], mend=[self.decide(n1='reject', n2=self.too_long)] * 3 + [self.decide(n1='reject', n2='reject')])
        self.go('--jobs', '1')
        self.assertEqual([x in self.checks('mend')[3] for x in ('the hill', 'why "is dim."?')], [True, True])

        self.setUp()
        bad = self.decide(n1=self.too_long, n2='reject', n3='reject')
        bad['decisions'][1]['reason'] = 'Finding 1 settles it'
        self.odd(*self.three_odd[1::-1], 'is dark.', mend=[bad] * 3 + [{}])
        self.go('--jobs', '1')
        self.assertEqual([x in self.checks('mend')[3] for x in ('why "is dim."?', 'why "is odd."?', 'why "is dark."?')], [True, True, False])

    def test_a_repeat_goes_with_the_paragraph_it_points_to(self):
        both = self.pair()
        gone, first = self.telling(2, both)['sentence'], self.telling(1, both)['sentence']
        repeat = {'findings': [{'tellings': [self.telling(2, both), {'verse': '4:9', 'sentence': 'The sea.'}], 'problem': 'the sea twice'}]}
        q = self.three('4_9')
        cut = self.mend(('4:2', gone, ''), told=('4:1', first), finding=2)  # the finding on 4:1 comes first
        bad = {'decisions': [*cut['decisions'], {**cut['decisions'][0], 'finding': 1, 'told_at': {'verse': '', 'sentence': ''}}],
               'edits': [*cut['edits'], {'finding': 1, 'verse': '4:1', 'old': ' More.', 'new': ' More of it, as all of them said about it before.'}]}
        plan = self.written(repeats=[repeat, {}], alone=[self.unclear, {}], mend=[bad])
        plan['write']['4_9'] = [{'summary': text(link(q[0]), more=' The sea.')}]
        self.plan(**plan)
        out = self.go('--jobs', '1')
        self.assertIn(gone.strip(), self.summary('4_2')['text'])
        self.assertIn('its edits belong together with those for another finding on the same paragraph, which the script refused (what is unclear', out)

    def test_an_edit_that_fits_nowhere_holds_its_whole_summary(self):
        bad = self.decide(n1=[('is odd', 'is one')], n2=[('is nowhere', 'is two')], n3='reject')
        told = self.odd(*self.three_odd, mend=[bad] * 3 + [{}])
        self.go('--jobs', '1')
        self.assertEqual((self.summary()['text'].strip(), self.checks('judge')), (told, []))

    def test_what_a_reviewer_mended_goes_to_no_second_editor(self):
        bad = self.decide(n1=[('is odd', 'is one')], n2=self.too_long, n3='reject')
        self.odd(*self.three_odd, mend=[bad] * 3, judge=[{'decision': 'edit', 'reason': 'so', 'edits': [{'verse': '4:1', 'old': 'is dim', 'new': 'is two'}]}, {}])
        self.go('--jobs', '1')
        self.assertEqual((len(self.checks('mend')), self.result()['check']['left']), (3, []))
        self.assertNotIn('go to another editor', self.report())

    def test_an_old_reason_does_not_stay(self):
        bad = self.decide(n1=[('is odd', 'is one')], n2=self.too_long, n3='reject')
        undo = {'decision': 'edit', 'reason': 'no', 'edits': [{'verse': '4:1', 'old': 'is two.', 'new': 'is dim.'}]}
        self.odd(*self.three_odd, mend=[bad] * 3 + [self.decide(n1=[('**Two**', '**Too**'), ('is dim.', 'is two, too.')])],
                 judge=[{}, {**undo, 'edits': [{'verse': '4:1', 'old': 'is two, too.', 'new': 'is dim.'}]}, {}])
        self.go('--jobs', '1')
        self.assertEqual([(f['problem'], 'why' in f) for f in self.result()['check']['left']], [('why "is dim."?', False)])

    def test_two_faults_in_one_sentence(self):
        self.pair()
        self.plan(**self.written(alone=[{'findings': [{'sentence': 'More.', 'problem': x, 'weight': 'minor'} for x in ('of what?', 'and why?')]}, {}]))
        self.go('--jobs', '1')
        for words in ('1. [alone, minor] of what?', '2. [alone, minor] and why?'):
            self.assertIn(words, self.checks('mend')[0])

    def test_a_checker_without_a_valid_answer(self):
        both = self.pair()
        good, bad = ({'sentence': x, 'problem': x, 'weight': 'minor'} for x in ('More.', 'nowhere there'))
        self.plan(**self.written(alone=[{'findings': [good, bad]}] * 3 + [{}], repeats=[{'findings': [{'tellings': [], 'problem': 'x'}]}],
                                 mend=[self.mend(('4:1', 'More.', ''))]))
        self.assertIn('going on without it', self.go('--jobs', '1'))
        self.assertNotIn('More', self.summary('4_1')['text'])
        self.assertIsNotNone(self.summary('4_2'))
        self.assertIn('a checker gave no valid answer', self.report())
        self.assertIn(link(both, 'Basil'), self.summary('4_2')['text'])

    def grave(self, both, v=2):
        return {'tellings': [self.telling(v, both)], 'source': common.quote_hash(both), 'evidence': 'both of them', 'problem': 'no sea', 'weight': 'misleads'}

    def test_a_correction_that_is_undone_stays_open(self):
        both = self.pair()
        self.plan(**self.written(sources=[{'findings': [self.grave(both)]}, {}], mend=[self.mend(('4:2', 'of the sea', 'of both'))],
                                 judge=[{'decision': 'edit', 'reason': 'no', 'edits': [{'verse': '4:2', 'old': 'of both', 'new': 'of the sea'}]}, {}]))
        self.go()
        check = self.result()['check']
        self.assertEqual((check['changed'], [f['problem'] for f in check['left']]), (0, ['no sea']))

    def test_a_grave_finding_is_not_rejected_by_one_agent(self):
        both = self.pair()
        self.plan(**self.written(sources=[{'findings': [self.grave(both)]}, {}],
                                 judge=[{'decision': 'edit', 'reason': 'it is right', 'edits': [{'verse': '4:2', 'old': 'of the sea', 'new': 'of both'}]}, {}]))
        self.go()
        self.assertIn('EDITOR: reject. no', self.checks('judge')[0])
        self.assertEqual(len(self.checks('judge')), 2)
        self.assertIn('tells of both in 2', self.summary('4_2')['text'])

    def test_open_findings_last_until_the_text_changes(self):
        both = self.pair()
        self.plan(**self.written(sources=[{'findings': [self.grave(both)]}, {}], mend=[{'decisions': []}]))
        self.go('--rewrite', code=9, patch='import os; write_summaries.finish = lambda *a: os._exit(9)')  # cut off before the record
        self.assertIn('recording that', self.go())
        self.three('4_9')
        self.commit()
        self.plan()
        self.go()                                      # a run that has nothing to do with 4:2
        self.assertEqual([f['problem'] for f in self.result()['check']['left']], ['no sea'])
        self.assertIn('no sea', self.report())
        path = self.repo / 'Summary/Colossians 4_2.toml'
        path.write_text(path.read_text().replace('of the sea', 'of both'))
        self.three('4_10')
        self.commit()
        self.go()
        self.assertEqual(self.result()['check']['left'], [])

    def test_what_is_held_back_is_no_neighbour(self):
        both = self.three('4_1-3')
        self.put('Abel/Colossians 4_2.toml', block('for the second'))
        self.put('Abel/Colossians 4_3.toml', block('for the third'))
        self.old('4_1-3', [*both, 'for the second', 'for the third'], text='the old range')
        self.old('4_6', self.three('4_6'), text='the old one')
        self.three('4_8')
        flip = [edit(('.', '!')), edit(('!', '.'))] * 3
        self.plan(review={'4_3': flip, '4_6': [{'decision': 'decline', 'reason': 'one reading restated'}, {}]},
                  write={'4_6': [{'levels': {f'B0{i}': 'nothing' for i in (1, 2, 3)}}]})
        self.go('--rewrite')
        self.assertEqual({o['stem'][11:]: o['status'] for o in self.result()['outcomes']},
                         {'4_1-3': 'left', '4_1': 'left', '4_2': 'left', '4_3': 'unresolved', '4_6': 'left', '4_8': 'applied'})
        shown = self.checks('repeats')[0].split('## The summaries')[1]
        for words in ('Summary of 4:1-3 (published)\n<<<\nthe old range', 'Summary of 4:6 (published)\n<<<\nthe old one', 'Summary of 4:8\n'):
            self.assertIn(words, shown)
        self.assertNotIn('Summary of 4:2', shown)

    def test_lost_is_shown_every_verse_it_is_filed_on(self):
        far = 'filed twice' + LONG
        self.put('Basil/Colossians 4_1.toml', block(far))
        self.put('Basil/Colossians 4_9.toml', block(far))
        self.three('4_1')
        self.three('4_9')
        self.go(patch='write_summaries.CHECK_CHARS = 1')
        for prompt in (p for p in self.checks('lost') if 'filed twice' in p.split('## The commentaries')[1]):
            self.assertIn('Summary of 4:1\n', prompt)
            self.assertIn('Summary of 4:9\n', prompt)

    def test_the_same_question_is_not_asked_twice(self):
        self.pair()
        self.plan(**self.written(alone=[{'findings': [{'sentence': 'More.', 'problem': 'x', 'weight': 'minor'}]}, {}]))
        self.go('--jobs', '1')                         # rejected: no text has changed
        self.assertEqual([len(self.checks(k)) for k in ('repeats', 'alone', 'sources')], [1, 2, 1])

    def test_parts_of_a_division_know_of_each_other(self):
        self.pair()
        self.put('Abel/Colossians 4_1-2.toml', block('second on both' + LONG))
        self.go(patch='write_summaries.DIVIDE_CHARS = 1')
        asked = self.checks('divide')
        self.assertEqual((len(asked), '## Given already' in asked[0]), (2, False))
        self.assertIn('## Given already\n\n- 4:1: Abel: point of D01', asked[1])

    def test_a_published_neighbour_is_read_and_left_alone(self):
        both = self.pair()
        self.go('--verses', '1')
        before = self.summary('4_1')
        self.plan(**self.written(repeats=[self.repeat(both), {}], mend=[
            self.mend(('4:1', self.telling(1, both)['sentence'], ''), told=('4:2', self.telling(2, both)['sentence'])),
            self.mend(('4:2', self.telling(2, both)['sentence'], ''), told=('4:1', self.telling(1, both)['sentence']))]))
        self.go('--verses', '2')
        self.assertIn('### Summary of 4:1 (published)', self.checks('repeats')[0])
        self.assertIn('4:1 has no summary here that can be changed', self.checks('mend')[1])
        self.assertEqual(self.summary('4_1'), before)
        self.assertNotIn('the sea', self.summary('4_2')['text'])

    def test_the_check_resumes(self):
        both = self.pair()
        self.plan(**self.written(repeats=[self.repeat(both), {}], mend=[{'special': 'limit'}, self.mend(
            ('4:2', self.telling(2, both)['sentence'], ''), told=('4:1', self.telling(1, both)['sentence']))]))
        self.assertIn('resets Dec 22', self.go(code=3))
        self.assertEqual(self.commits(), ['files'])
        self.go()
        self.assertEqual([len(self.checks(k)) for k in ('divide', 'lost', 'mend', 'repeats')], [1, 1, 2, 2])
        self.assertNotIn('the sea', self.summary('4_2')['text'])

    def test_a_new_generation_is_written_anew(self):
        self.three()
        self.go()
        self.assertIn('nothing to write', self.go('--rewrite'))
        self.assertIn('1 to write', self.go('--dry-run', '--rewrite', patch='write_summaries.GENERATION += 1'))
        rows = self.decisions()
        self.assertEqual(rows[0].pop('generation'), ws.GENERATION)
        (self.pipe / 'decisions.jsonl').write_text(json.dumps(rows[0]) + '\n')  # as before there were any
        self.assertIn('1 to write', self.go('--dry-run', '--rewrite'))
        self.assertIn('nothing to write', self.go())

    def test_shares(self):
        check = object.__new__(ws.Check)
        check.names = [f'4:{i}' for i in range(1, 9)]
        check.text = dict.fromkeys(check.names, '')
        check.blocks = {k: {'quote': 'x' * 60_000} for k in 'abcd'}

        def f(source, *verses):
            return {'check': 'sources', 'source': source, 'tellings': [{'verse': v, 'sentence': 's'} for v in verses]}
        one, two, three, four = f('a', '4:1', '4:2'), f('b', '4:5'), f('c', '4:2', '4:3'), f('d', '4:3')
        self.assertEqual(check.shares([one, two, three, four]), [[[one, three], [four]], [[two]]])
        self.assertEqual(check.shares([two, one]), [[[one, two]]])

    # ---- the review

    def test_reviewer_finds_a_decline_wrong(self):
        one, *_ = self.three()
        self.plan(write={'4_1': [{'decline': 'one reading restated'}]},
                  review={'4_1': [{'decision': 'edit'}, {'decision': 'edit', 'summary': text(link(one))}, {}]})
        self.go()
        self.assertIn('give the full "summary"', self.calls('review')[1]['prompt'])
        self.assertEqual((self.kinds(), self.summary()['text'].strip()), ('write review review review', text(link(one))))

    def test_edit_goes_to_a_fresh_reviewer(self):
        one, two, _ = self.three()
        self.plan(write={'4_1': [{'summary': text(link(one), more=' It is so, so.')}]}, review={'4_1': [
            edit(('so', 'thus')), edit(('It is', 'It is')), edit(('It is', 'x'), ('is so,', 'y')), edit((link(one), 'He')),
            edit(('It is so', f'{link(two)} doubts it'), reason='he doubts'), {}]})
        self.go(patch='common.ANSWER_ATTEMPTS = 5')
        prompts = [c['prompt'] for c in self.calls('review')]
        self.assertEqual(len(prompts), 6)
        for words, prompt in zip(('is there 2 times', 'changes nothing', 'two edits overlap', 'has no link'), prompts[1:]):
            self.assertIn(words, prompt.split('REFUSED')[1])
        self.assertNotIn('# HISTORY', prompts[4])
        self.assertTrue(prompts[5].split('# HISTORY')[1].rstrip().endswith('Reason: he doubts'))
        self.assertIn('doubts it, so.', self.summary()['text'])

    def test_a_wrong_quotation_cannot_be_approved(self):
        one, *_ = self.three()
        self.plan(write={'4_1': [{'summary': text(link(one), more=' He says "one 4_1 long".')}]},
                  review={'4_1': [{'wrong': ['Q1']}, {'quotations': []}, {}]})
        self.go()
        self.assertIn('Q1 not "ok", so "approve" cannot be', self.calls('review')[1]['prompt'])
        self.assertIn('Q1: no "refers_to" given', self.calls('review')[2]['prompt'])
        self.assertEqual(len(self.result()['outcomes'][0]['reviews']), 1)

    def test_two_approvals(self):
        quotes = [f'n{i}' + LONG for i in range(13)]
        self.put('Abel/Colossians 4_1.toml', *map(block, quotes))
        draft = text(link(quotes[0]), words=125)
        self.plan(write={'4_1': [{'summary': draft}]}, review={'4_1': [{}, edit(('say', 'says')), {}]})
        self.go()
        prompts = [c['prompt'] for c in self.calls('review')]
        self.assertEqual(len(prompts), 4)
        self.assertEqual([p.index('### B01\n') < p.index('### B13\n') for p in prompts], [True, False, True, False])
        self.assertNotIn('# HISTORY', prompts[1])
        self.assertEqual(self.summary()['input_count'], 13)

    def test_at_most_four_edits(self):
        self.three()
        self.plan(review={'4_1': [edit(('.', '!')), edit(('!', '.')), edit(('.', '!')), edit(('!', '.')), edit(('.', '!'), reason='the fifth')]})
        self.go()
        self.assertEqual((len(self.calls('review')), self.summary(), self.commits()), (5, None, ['files']))
        tail = self.report().split('For the owner')[1]
        self.assertIn('the fifth', tail)
        self.assertIn('the last text: [Abel]', tail)
        self.go()
        self.assertEqual(len(self.calls('review')), 5)

    # ---- revising

    def test_revise(self):
        one, two, three = self.three('4_1', 'one ' + ' '.join(f'w{i}' for i in range(30)), 'two', 'three')
        self.plan(write={'4_1': [{'summary': text(link(one), link(two), link(three))}]})
        self.go()
        self.forget()
        new = one.replace('w9', 'nine')
        self.put('Abel/Colossians 4_1.toml', block(new), block(three))
        self.put('Basil/Colossians 4_1.toml', block('fresh' + LONG))
        self.commit()
        ok = {'edits': [{'old': link(one), 'new': link(new)}, {'old': f' and {link(two)}', 'new': ''}]}
        self.plan(write={'4_1': [{}, ok]})
        self.go()
        prompt = self.calls('write')[0]['prompt'].split('# YOUR TASK')[1]
        self.assertIn(f'(Abel) was #c-{common.quote_hash(one)}\n', prompt)
        self.assertRegex(prompt, r'- new: B0\d \(Basil\)')
        self.assertIn(f'- gone: #c-{common.quote_hash(two)} (Abel, T)', prompt)
        self.assertIn('is to no commentary', self.calls('write')[1]['prompt'])  # dead links must go
        self.assertEqual(self.summary()['text'].strip(), text(link(new), link(three)))
        self.assertIn('0 written, 1 revised', self.commits()[0])

    def test_revision_without_a_change(self):
        self.three()
        self.go('--model', 'old-model')
        self.put('Basil/Colossians 4_1.toml', block('new'))
        path = self.repo / 'Summary/Colossians 4_1.toml'
        path.write_text(path.read_text().replace(self.summary()['covering_hash'], '0' * 16))  # so what changed can't be told
        self.commit()
        before = self.summary()
        self.go()
        after = self.summary()
        self.assertIn('which blocks are new is not known', self.calls('write')[1]['prompt'])
        self.assertEqual((after['text'], after['model'], after['input_count']), (before['text'], 'old-model', 4))
        self.assertIn('nothing to write', self.go())

    # ---- writing afresh

    def old(self, stem, quotes, text='an old one', covering=None):
        h = ws.sha16('\n'.join(sorted(map(common.quote_hash, quotes))))
        self.put(f'Summary/Colossians {stem}.toml', f"[summary]\ngenerated = '2020-01-01'\nmodel = 'old'\ncovering_hash = '{covering or h}'\ntext = '''\n{text}\n'''\n")

    def test_rewrite(self):
        self.old('4_1', self.three('4_1'))
        self.old('4_2', self.three('4_2'), covering='stale')
        self.old('4_3', ['alone'])
        self.put('Abel/Colossians 4_3.toml', block('alone'))  # too little for the keep rule, but unchanged: left alone
        self.old('4_8-9', self.three('4_8-9'))
        self.three('4_5')
        out = self.go('--dry-run', '--rewrite')
        self.assertIn('4 to write, by number of commentaries: 4 with up to 4, 0 with up to 12, 0 with up to 30, 0 with up to 40, 0 with more', out)
        self.assertIn('Colossians 4_1: rewrite, 3 commentaries', out)
        self.assertIn('2 to write', self.go('--dry-run'))
        self.plan(write={'4_1': [{'decline': 'one reading restated'}, {}]},
                  review={'4_2': [{'decision': 'decline', 'reason': 'one reading restated'}, {}]})
        self.go('--rewrite')
        self.assertIn('4: 1 written, 3 rewritten, 0 revised, 0 removed', self.commits()[0])
        for c in self.calls():
            for words in ('an old one', 'published summary', 'YOUR TASK: a published', 'Faults the script'):
                self.assertNotIn(words, c['prompt'].split('# PACKET')[1])
        self.assertIn('is not open then', self.calls('write')[-1]['prompt'] + ''.join(c['prompt'] for c in self.calls('write')))
        self.assertEqual([self.summary(x)['model'] for x in ('4_1', '4_2', '4_3', '4_8-9')], [common.MODEL, common.MODEL, 'old', common.MODEL])
        self.forget()
        self.assertIn('nothing to write', self.go('--rewrite'))
        self.put('Basil/Colossians 4_1.toml', block('new'))      # revised by this tool: rewritten when asked
        self.commit()
        self.plan()
        self.go()
        self.assertEqual([('# YOUR TASK' in c['prompt'], c['ref']) for c in self.calls('write')], [(True, '4_1')])
        self.forget()
        self.go('--rewrite')
        self.assertEqual([('# YOUR TASK' in c['prompt'], c['ref']) for c in self.calls('write')], [(False, '4_1')])
        path = self.repo / 'Summary/Colossians 4_2.toml'         # changed by hand since
        path.write_text(path.read_text().replace(' word word', ' by hand', 1))
        self.commit()
        self.assertIn('1 to write', self.go('--dry-run', '--rewrite'))

    def test_rewrite_that_fails_leaves_the_old_one(self):
        self.old('4_1', self.three('4_1'))
        self.old('4_2', self.three('4_2'))
        edits = [edit(('.', '!')), edit(('!', '.'))] * 3
        self.plan(review={'4_1': edits, '4_2': [{'special': 'fail'}, {}]})
        self.go('--rewrite', code=1)
        self.assertEqual(self.commits(), ['files'])
        self.go('--rewrite')
        self.assertEqual((self.summary('4_1')['text'].strip(), self.summary('4_2')['model']), ('an old one', common.MODEL))
        self.assertIn('the published summary stays as it is', self.report())
        n = len(self.calls())
        self.assertEqual((n, self.kinds().split().count('write')), (2 + 5 + 2, 2))
        self.assertIn('left as the last run left it', self.go('--rewrite'))
        self.assertEqual(len(self.calls()), n)
        self.assertIn('nothing to write', self.go())

    def test_rewrite_takes_nothing_away(self):
        self.old('4_1', self.three('4_1'))
        self.old('4_3', self.three('4_3'), covering='stale')
        self.put('Abel/Colossians 4_3.toml', block('alone'))
        self.plan(write={'4_1': [{'levels': {f'B0{i}': 'nothing' for i in (1, 2, 3)}}]})
        self.go('--rewrite')
        self.assertEqual((self.commits(), [o['status'] for o in self.result()['outcomes']]), (['files'], ['left', 'left']))
        self.assertIn('too little: 0 of the 3', self.report().split('For the owner')[1])
        self.assertIn('nothing to write', self.go('--rewrite'))
        self.go()                                                # without it, the keep rule
        self.assertEqual([self.summary(x) is not None for x in ('4_1', '4_3')], [True, False])

    def test_rewrite_ends_when_commentaries_come_back(self):
        self.old('4_1', self.three('4_1'))
        self.go('--rewrite')
        self.put('Basil/Colossians 4_1.toml', block('new'))
        self.commit()
        self.go()
        (self.repo / 'Basil/Colossians 4_1.toml').unlink()
        self.commit()
        self.go('--rewrite')
        self.assertIn('nothing to write', self.go('--rewrite'))

    def test_rewrite_after_a_crash_before_the_record(self):
        self.three('4_1')
        self.go('--rewrite', code=9, patch='import os; write_summaries.finish = lambda *a: os._exit(9)')
        self.assertEqual((len(self.commits()), len(self.calls())), (2, 2))
        self.assertIn('nothing to write', self.go('--rewrite'))
        self.assertEqual((len(self.calls()), len(self.decisions())), (2, 1))

    def test_rewrite_splits_a_range(self):
        self.three('4_1-2')
        self.put('Abel/Colossians 4_2.toml', block('for the second only'))
        both = [f'{x} 4_1-2' + LONG for x in ('one', 'two', 'three')]
        self.old('4_1-2', [*both, 'for the second only'])
        self.commit()
        self.assertIn('nothing to write', self.go())
        h = ws.sha16('\n'.join(sorted(map(common.quote_hash, both))))  # a decline of old does not cost 4:1 its summary
        (self.pipe / 'decisions.jsonl').write_text(json.dumps(
            {'key': 'k', 'tool': 'write_summaries', 'status': 'declined', 'stem': 'Colossians 4_1', 'covering_hash': h}) + '\n')
        self.go('--rewrite', '--verses', '2')
        self.assertEqual([self.summary(x) is not None for x in ('4_1-2', '4_1', '4_2')], [False, True, True])
        self.assertIn('nothing to write', self.go('--rewrite'))

    # ---- publishing, stopping, resuming

    def test_no_apply_then_apply(self):
        self.three()
        self.go('--no-apply')
        self.assertEqual((self.commits(), self.result()['status']), (['files'], 'reviewed'))
        self.assertTrue((self.pipe / 'runs/sum_Colossians_4/draft_4_1.md').read_text().startswith('[Abel]'))
        self.go()
        self.assertEqual((self.kinds(), len(self.commits())), ('write review', 2))

    def test_stale_at_publish(self):
        self.three('4_1')
        self.three('4_2')
        self.go('--no-apply')
        code = 'import write_summaries as w; old = w.Apply.settle\ndef f(self):\n p = common.ROOT / "Abel/Colossians 4_1.toml"\n ' \
               'p.write_text(p.read_text().replace("two 4", "2 4"))\n common.git("commit", "-qam", "x")\n return old(self)\nw.Apply.settle = f'
        self.go(patch=code, code=1)
        self.assertEqual([o['status'] for o in self.result()['outcomes']], ['stale', 'applied'])
        self.assertIsNone(self.summary('4_1'))
        self.go()
        self.assertIsNotNone(self.summary('4_1'))

    def test_uncommitted_commentaries_stop_the_publishing(self):
        self.three('4_1-2')
        self.commit()
        self.put('Basil/Colossians 4_9.toml', block('of no matter here'))
        self.put('Basil/Colossians 4_2.toml', block('not committed'))
        self.assertIn('on these verses (another session at work?) in: Basil', self.go(code=1))
        self.assertEqual(self.commits(), ['files'])
        self.commit()
        self.go()
        self.assertIsNotNone(self.summary('4_2'))

    def test_failed_job_and_limit_publish_nothing(self):
        self.three('4_1')
        self.three('4_2')
        self.plan(review={'4_2': [{'special': 'fail'}, {'special': 'limit'}, {}]})
        self.go(code=1)
        self.assertEqual(self.commits(), ['files'])
        self.assertIn('resets Dec 22 at 6am', self.go(code=3))
        self.assertEqual(self.commits(), ['files'])
        self.go()
        self.assertEqual((len(self.calls('write')), len(self.calls('review')), len(self.commits())), (2, 4, 2))

    def test_crash_while_publishing(self):
        self.three('4_1')
        self.three('4_2')
        real = 'import os; real = write_summaries.put; seen = []\ndef put(f, t):\n seen.append(f)\n if len(seen) == 2: os._exit(9)\n ' \
               'real(f, t)\nwrite_summaries.put = put'
        self.go(code=9, patch=real)
        self.assertIsNotNone(self.summary('4_1'))
        out = self.go()
        self.assertIn('undoing that', out)
        self.assertEqual((self.kinds().split().count('write'), len(self.commits())), (2, 2))
        self.clean()

    def test_uncommitted_summary_stops_the_publishing(self):
        self.three()
        self.commit()
        self.put('Summary/Colossians 2_1.toml', '[summary]\n')
        self.assertIn('uncommitted changes', self.go(code=1))
        self.assertIsNone(self.summary())


class Pure(unittest.TestCase):
    def test_what_is_kept_is_tested_as_a_whole(self):
        check = object.__new__(ws.Check)
        check.verses, found = {'4:1': [(4, 1)]}, [{'check': 'alone', 'tellings': [{'verse': '4:1', 'sentence': x}]} for x in 'ab']
        answer = {'decisions': [{'finding': n, 'decision': 'fix', 'reason': '', 'told_at': {'verse': '', 'sentence': ''}} for n in (1, 2)], 'edits': []}
        check.edit_faults = lambda a, found, texts, numbers: ['not together'] if len(numbers) > 1 else []
        kept, wrong = check.sound_part(answer, found, {'4:1': 'a\n\nb'})
        self.assertEqual((kept, sorted(wrong)), ({'decisions': [], 'edits': []}, [1, 2]))

    def test_places(self):
        text = 'Say \u201cyes\u201d, he said; and yes, he said it.'
        self.assertEqual([text[a:b] for a, b in ws.places('yes, he said', text)], ['yes\u201d, he said', 'yes, he said'])
        self.assertEqual([text[a:b] for a, b in ws.places('say ... said it', text)], [text[:-1]])
        self.assertEqual((ws.places('it ... say', text), ws.places('sai', text), ws.places('...', text)), ([], [], []))

    def test_band(self):
        self.assertEqual([ws.band(n)[0] for n in (4, 5, 12, 13, 30, 31, 40, 41)], [40, 120, 120, 200, 200, 250, 250, 400])


def main():
    only = sys.argv[1] if len(sys.argv) > 1 else ''
    # (Tests also has those of the filing check, by its parent)
    tests = [c(name) for c in (Tests, Pure) for name in vars(c) if name.startswith('test') and only in f'{c.__name__}.{name}']
    t0 = time.time()

    def one(test):
        r = unittest.TestResult()
        test.run(r)
        return r
    with ThreadPoolExecutor(8) as pool:
        bad = [x for r in pool.map(one, tests) for x in r.failures + r.errors]
    for test, trace in bad:
        print(f'FAIL {test.id()}\n{trace}')
    print(f'{len(tests) - len({t.id() for t, _ in bad})} of {len(tests)} passed in {time.time() - t0:.1f} s')
    return bool(bad)


if __name__ == '__main__':
    sys.exit(main())
