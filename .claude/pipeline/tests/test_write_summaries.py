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
FAKE = r'''#!/usr/bin/env python3
import json, os, re, sys, time, uuid
from pathlib import Path
home, prompt = Path(os.environ['FAKE_DIR']), sys.stdin.read()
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
        for kind, words in (('write', '- up to 12: 120-440 words'), ('review', 'the usual length is 40-240: a target, not a limit')):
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
