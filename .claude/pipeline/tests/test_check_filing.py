#!/usr/bin/env python3
"""Tests of check_filing.py, each in its own throwaway repo with a fake `claude`. Run this file to run them in parallel."""
import json
import os
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time
import tomllib
import unicodedata
import unittest
import unittest.mock
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.dont_write_bytecode = True
TESTS = Path(__file__).resolve().parent
PIPELINE = TESTS.parent
sys.path.insert(0, str(PIPELINE))
import check_filing  # noqa: E402  (only pure functions of these are used in this process)
import common  # noqa: E402

RUNNER = '''
import sys
sys.dont_write_bytecode = True
sys.path.insert(0, sys.argv.pop(1))
import common, check_filing
common.RETRY_DELAYS = common.RATE_LIMIT_DELAYS = [0.01] * 3
exec(sys.argv.pop(1))
sys.exit(check_filing.main(sys.argv[1:]))
'''
VERSES = {'colossians': [29, 23, 25, 18], 'ephesians': [23, 22, 21, 32, 33, 24], 'john': [51, 25], 'daniel': [21],
          'susanna': [64]}
URL = 'https://example.org/a'


def block(quote, url=URL, title='T', extra=''):
    return f"[[commentary]]\nquote='''\n{quote}\n'''\nsource_url=\"{url}\"\nsource_title=\"{title}\"\n{extra}"


def refile(*targets, evidence, reason='it is about that'):
    return {'action': 'refile', 'targets': list(targets), 'evidence': evidence, 'reason': reason}


def edit(*targets, evidence, reason='better so'):
    return {**refile(*targets, evidence=evidence, reason=reason), 'decision': 'edit'}


DENY = {'decision': 'deny', 'reason': 'it is fine'}


class Case(unittest.TestCase):
    def setUp(self):
        self.top = Path(tempfile.mkdtemp(prefix='check_filing_'))
        self.addCleanup(shutil.rmtree, self.top, True)
        self.repo, self.fake = self.top / 'repo', self.top / 'fake'
        self.pipe = self.repo / '.claude/pipeline'
        (self.fake / 'calls').mkdir(parents=True)
        (self.top / 'bin').mkdir()
        (self.top / 'bin/claude').symlink_to(TESTS / 'fake_claude.py')
        shutil.copytree(PIPELINE, self.pipe, ignore=shutil.ignore_patterns('runs', 'decisions.jsonl', '__pycache__', 'tests'))
        (self.repo / 'book_names.json').write_text(json.dumps(
            {'canonical_names': ['Colossians', 'Ephesians', 'John', '1 John', 'Daniel']}))
        con = sqlite3.connect(self.top / 'kjv.sqlite')
        con.execute('create table bible_kjv (book, txt_location integer, txt)')
        con.executemany('insert into bible_kjv values (?,?,?)', [
            (b, c * 1_000_000 + v, f'{b} {c}:{v} text') for b, cs in VERSES.items()
            for c, n in enumerate(cs, 1) for v in range(1, n + 1)])
        con.commit()
        con.close()
        self.env = {**{k: v for k, v in os.environ.items() if k not in common.BILLING_VARS},
                    'PATH': f'{self.top / "bin"}:{os.environ["PATH"]}', 'FAKE_DIR': str(self.fake),
                    'KJV_SQLITE': str(self.top / 'kjv.sqlite'), 'GIT_CONFIG_GLOBAL': '/dev/null', 'CLAUDE_JUNK': '1',
                    'AI_AGENT': '1', **{f'GIT_{w}_{k}': 'x@x' for w in ('AUTHOR', 'COMMITTER') for k in ('NAME', 'EMAIL')}}
        for f in ('Abel', 'Basil', 'CS Lewis', 'Summary'):
            self.put(f'{f}/metadata.toml', '')
        self.plan()

    def git(self, *args):
        r = subprocess.run(['git', *args], cwd=self.repo, env=self.env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def put(self, file, *blocks):
        p = self.repo / file
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes('\n'.join(blocks).encode())

    def commit(self):
        if not (self.repo / '.git').exists():
            self.git('init', '-q', '-b', 'master')
        self.git('add', '-A')
        self.git('commit', '-q', '-m', 'files')

    def plan(self, read=None, review=None):
        (self.fake / 'plan.json').write_text(json.dumps({'read': read or {}, 'review': review or {}}))

    def start(self, *args, patch='', chapter='4'):
        return subprocess.Popen([sys.executable, '-c', RUNNER, str(self.pipe), patch, 'Colossians', chapter, *args],
                                env=self.env, cwd=self.top, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)

    def go(self, *args, code=0, **kw):
        if not (self.repo / '.git').exists():
            self.commit()
        p = self.start(*args, **kw)
        out = p.communicate(timeout=50)[0]
        self.assertEqual(p.returncode, code, out)
        return out

    def calls(self, kind=None):
        found = [json.loads(f.read_text()) for f in sorted((self.fake / 'calls').glob('*.json'), key=os.path.getmtime)]
        return [c for c in found if kind in (None, c['kind'])]

    def quotes(self, file):
        p = self.repo / file
        return [c['quote'].strip() for c in tomllib.loads(p.read_bytes().decode())['commentary']] if p.exists() else None

    def result(self, chapter=4):
        return json.loads((self.pipe / f'runs/Colossians_{chapter}/result.json').read_text())

    def report(self):
        return (self.pipe / 'runs/Colossians_4/report.md').read_text()

    def decisions(self):
        return common.read_jsonl(self.pipe / 'decisions.jsonl')

    def statuses(self):
        return [o['status'] for o in self.result()['outcomes']]

    def commits(self):
        return self.git('log', '--format=%s').splitlines()

    def clean(self):
        self.assertEqual(self.git('status', '--porcelain'), '')

    # ---- reading

    def test_batches(self):
        self.put('Abel/Colossians 4_1-5.toml', block('one to five'))
        self.put('Abel/Colossians 4_2-5.toml', block('two to five'))
        self.put('Basil/Colossians 4_1.toml', block('just one'), block('one again'))
        self.put('Abel/Colossians 3_24-4_2.toml', block('from three'))
        self.put('Abel/Colossians 4_18.toml', block('last'))
        self.put('CS Lewis/Colossians 4_1.toml', block('from our own day'))
        self.put('Summary/Colossians 4_1.toml', '[summary]\ntext="s"\n')
        self.commit()
        out = self.go('--dry-run')
        self.assertIn('5 blocks', out)
        self.assertEqual(self.calls(), [])
        self.go()
        packets = {c['prompt'].split('starts at ')[1].split('\n')[0]: c for c in self.calls()}
        self.assertEqual(sorted(packets), ['Colossians 4:1', 'Colossians 4:18', 'Colossians 4:2'])
        first = packets['Colossians 4:1']
        self.assertEqual(first['labels'], ['B01', 'B02', 'B03'])
        for words in ('one to five', 'just one', 'one again', '* 4:1 colossians 4:1 text', '  3:25 colossians'):
            self.assertIn(words, first['prompt'])
        for words in ('two to five', 'from three', 'our own day'):
            self.assertNotIn(words, first['prompt'])
        self.go(chapter='3')
        self.assertIn('from three', self.calls()[-1]['prompt'])
        self.assertEqual(self.commits(), ['files'])

    def test_command_line_and_environment(self):
        self.put('Abel/Colossians 4_1.toml', block('one'))
        self.go()
        c = self.calls()[0]
        self.assertEqual(c['env'], [])
        self.assertEqual(Path(c['cwd']).resolve(), self.repo.resolve())
        self.assertEqual(c['argv'][c['argv'].index('--tools') + 1], 'Read,Grep,Glob')
        self.env['ANTHROPIC_API_KEY'] = 'k'
        self.assertIn('ANTHROPIC_API_KEY', self.go(code=2))
        del self.env['ANTHROPIC_API_KEY']
        self.go(code=2, chapter='9')
        self.go('--jobs', '0', code=2)
        self.go(code=2, chapter='x')

    def test_big_verse_is_shared_out(self):
        self.put('Abel/Colossians 4_1.toml', *[block(f'n{i} ' + 'word ' * 20) for i in range(5)])
        self.go(patch='check_filing.PACKET_CHARS = 250')
        self.assertEqual(sorted(len(c['labels']) for c in self.calls()), [1, 2, 2])

    def test_bad_answers_are_asked_again_alone(self):
        self.put('Abel/Colossians 4_1.toml', block('good one'), block('missing one'), block('wrong one'), block('moves'))
        self.plan({'missing one': [{'special': 'missing'}, {}],
                   'wrong one': [refile('Colossians 4_19', evidence='wrong one'), refile('Colossians 4_2', evidence='not there'),
                                 refile('Colossians 4_2', evidence='wrong  one')],
                   'moves': [refile('Colossians 4_3', evidence='moves')]})
        self.go()
        self.assertEqual([c['labels'] for c in self.calls('read')], [['B01', 'B02', 'B03', 'B04'], ['B02', 'B03'], ['B03']])
        self.assertIn('4:19 is not a KJV verse', self.calls('read')[1]['prompt'])
        self.assertEqual(self.quotes('Abel/Colossians 4_2.toml'), ['wrong one'])

    def test_answer_never_valid_blocks_apply(self):
        self.put('Abel/Colossians 4_1.toml', block('bad one'))
        self.put('Abel/Colossians 4_2.toml', block('moves'))
        self.plan({'bad one': [refile('Colossians 4_1', evidence='bad one')], 'moves': [refile('Colossians 4_3', evidence='moves')]})
        self.go(code=1)
        self.assertEqual(len(self.calls('read')), 4)
        self.assertIn('changes nothing', self.result()['errors'][0])
        self.assertEqual(self.commits(), ['files'])

    def test_ok_that_contradicts_itself_is_asked_once_more(self):
        def ok(*addresses):
            return {'verdict': 'ok', 'addresses': list(addresses)}
        self.put('Abel/Colossians 4_3.toml', *[block(w) for w in ('stands', 'edge', 'other book', 'known', 'yields', 'babbles')])
        self.put('Abel/Colossians 4_9.toml', block('known'))
        self.plan({'stands': [ok('Colossians 4:9')], 'edge': [ok('Colossians 4:2-4')], 'other book': [ok('John 1:1', 'nonsense')],
                   'known': [ok('Colossians 4:9')], 'yields': [ok('Colossians 4:3', 'Colossians 4:5'), refile('Colossians 4_5', evidence='yields')],
                   'babbles': [ok('Colossians 4:9'), refile('Colossians 9_9', evidence='babbles')]})
        self.go()
        three = [c for c in self.calls('read') if 'stands' in c['prompt'] or 'babbles' in c['prompt']]
        self.assertEqual([c['labels'] for c in three], [[f'B0{i}' for i in range(1, 7)], ['B01', 'B05', 'B06'], ['B06'], ['B06']])
        self.assertIn('Colossians 4:9, outside the filing', three[1]['prompt'])
        self.assertEqual(self.quotes('Abel/Colossians 4_5.toml'), ['yields'])

    def test_answers_are_read_generously(self):
        self.put('Abel/Colossians 4_1.toml', block('He said \u2014 \u201cwell-known\u201d words\u2026 and more of it'), block('a long text with short proof'))
        self.plan({'He said': [refile('Colossians 4:2\u20134', 'John 1_1.toml', evidence='...said - "well\u2011known" words... and\u2026')],
                   'a long': [refile('Colossians 4_2', evidence='short proof'), refile('Colossians 4_2', evidence='a long text with')]},
                  {'a long': [edit('Colossians 4:1', evidence='a long text with'), DENY]})
        self.go()
        self.assertIn('four words or more', self.calls('read')[1]['prompt'])
        self.assertIn('that is "deny"', [c for c in self.calls('review') if 'a long' in c['seen']][1]['prompt'])
        self.assertEqual(sorted(self.statuses()), ['applied', 'denied'])
        self.assertIsNotNone(self.quotes('Abel/Colossians 4_2-4.toml'))
        self.assertIsNotNone(self.quotes('Abel/John 1_1.toml'))

    # ---- what the father already has

    def test_a_shared_quotation_does_not_cover_an_address(self):
        verse = ' '.join(f'verse{i}' for i in range(30))
        self.put('Abel/Colossians 4_3.toml', block('one sermon says ' + verse))
        self.put('Abel/Colossians 4_9.toml', block('another text quotes ' + verse))
        ok = {'verdict': 'ok', 'addresses': ['Colossians 4:9']}
        self.plan({'one sermon': [ok, ok]})
        self.go()
        self.assertEqual(len([c for c in self.calls('read') if 'one sermon' in c['prompt']]), 2)

    def test_related_filings_are_shown(self):
        def w(a, b):
            return ' '.join(f'word{i}' for i in range(a, b))
        self.put('Abel/Colossians 4_1.toml', block(w(0, 60)), block('unrelated here'))
        self.put('Abel/John 1_5.toml', block('Word3, "word4" ' + w(5, 15)))              # an excerpt
        self.put('Abel/John 1_3-4.toml', block('longer first ' + w(0, 60) + ' and more'))
        self.put('Abel/John 1_9.toml', block('sharing ' + w(30, 55) + ' then other things'))
        self.put('Abel/John 1_11.toml', block(w(30, 45) + ' too little in common'), block('x ' * 300 + 'THE END'))
        self.put('Abel/Ephesians 1_1.toml', block(w(0, 60).upper()))
        self.put('Basil/John 1_7.toml', block(w(0, 60)))
        self.plan({'word0 ': [refile('Colossians 4_1', 'John 1_10', evidence=w(0, 5))]},
                  {'word0 ': [edit('Colossians 4_1', 'John 1_5', evidence=w(0, 5)), {}]})
        self.go('--no-apply')
        lines = """this father's other filings of this passage:
- Ephesians 1_1: the same text
- John 1_3-4: a longer version, with all of this text
- John 1_5: an excerpt of this text
- John 1_9: shares 25 of its 29 words with this text of 60
<<<"""
        self.assertIn(lines, self.calls('read')[0]['prompt'])
        one, two = [c['prompt'].split('beside each new target\n')[1].split('## The commentary')[0] for c in self.calls('review')]
        self.assertIn('Target John 1_10:\n- John 1_9 (T), shares 25 of its 29 words with this text of 60: "sharing word30', one)
        self.assertIn('- John 1_11 (T), another text: "x x', one)
        for words in ('THE END', 'John 1_5', 'Target Colossians 4_1', 'John 1_7'):
            self.assertNotIn(words, one)
        self.assertIn('Target John 1_5:\n- John 1_3-4 (T), a longer version, with all of this text: "longer first word0', two)
        self.assertIn('- John 1_5 (T), an excerpt of this text: "Word3', two)
        self.assertNotIn('John 1_9', two)
        self.put('Abel/John 1_6.toml', block('newly there'))  # the database changed beside the second target
        self.commit()
        self.go('--no-apply')
        self.assertEqual((len(self.calls('read')), len(self.calls('review'))), (1, 3))
        self.go()
        self.assertIn('Abel/John 1_5.toml also has another block there: an excerpt of this text', self.report())

    # ---- reviewing

    def test_review_loop(self):
        e = dict(evidence='of all this text')
        self.put('Abel/Colossians 4_1.toml', *[block(f'{w} of all this text') for w in ('yes', 'no', 'fixed', 'never', 'back', 'odd')])
        self.plan({w: [refile('Colossians 4_2', **e)] for w in ('yes', 'no', 'fixed', 'never', 'back', 'odd')},
                  {'no': [DENY], 'fixed': [edit('Colossians 4_3', **e), {}],
                   'never': [edit(f'Colossians 4_{n}', **e) for n in (5, 6, 7, 8, 9)],
                   'back': [edit('Colossians 4_3', **e), edit('Colossians 4_2', **e), {}],
                   'odd': [edit('Colossians 4_2', **e), edit('Colossians 4_3', **e), DENY]})
        self.go()
        got = {o['first']['evidence'] + o['hash']: o for o in self.result()['outcomes']}
        by = {c: o for o in got.values() for c in ('yes', 'no', 'fixed', 'never', 'back', 'odd')
              if o['hash'] == common.quote_hash(f'{c} of all this text')}
        self.assertEqual({c: (o['status'], len(o['reviews'])) for c, o in by.items()},
                         {'yes': ('applied', 1), 'no': ('denied', 1), 'fixed': ('applied', 2), 'never': ('unresolved', 4),
                          'back': ('applied', 3), 'odd': ('denied', 2)})  # its first edit changed nothing: asked again
        self.assertEqual(self.quotes('Abel/Colossians 4_1.toml'), ['no of all this text', 'never of all this text', 'odd of all this text'])
        self.assertEqual(self.quotes('Abel/Colossians 4_2.toml'), ['yes of all this text', 'back of all this text'])
        self.assertEqual(self.quotes('Abel/Colossians 4_3.toml'), ['fixed of all this text'])
        third = [c['prompt'] for c in self.calls('review') if 'back' in c['seen']][2]
        for words in ('The reader proposed: move Colossians 4_1 -> Colossians 4_2', 'Reviewer 1 changed it to',
                      'Reviewer 2 changed it to', 'better so'):
            self.assertIn(words, third)
        self.assertIn(str(self.repo.resolve() / 'Abel/Colossians 4_1.toml'), self.report())
        self.assertIn('refile 3, split 0, remove 0', self.commits()[0])
        self.assertEqual(len(self.decisions()), 6)

    def test_past_rulings_go_to_the_reviewer_only(self):
        self.put('Abel/Colossians 4_1.toml', block('mine'))
        old = self.repo / '.claude/skills/verse-summary/decisions.jsonl'
        old.parent.mkdir(parents=True)
        old.write_text(json.dumps({'date': '2026-01-01', 'status': 'rejected', 'action': 'move', 'targets': ['Colossians 4_9'],
                                   'file': 'Abel/Colossians 4_1.toml', 'hash': common.quote_hash('mine'),
                                   'reason': 'OLDREASON'}) + '\n')
        self.plan({'mine': [refile('Colossians 4_7', evidence='mine')]}, {'mine': [DENY]})
        self.go()
        self.assertNotIn('OLDREASON', self.calls('read')[0]['prompt'])
        self.assertIn('rejected: move Colossians 4_1 -> Colossians 4_9 (the proposer\'s argument, which the reviewer '
                      'rejected: OLDREASON)', self.calls('review')[0]['prompt'])
        self.put('Abel/Colossians 4_1.toml', block('mine'), block('new'))  # only then is the verse read again
        self.commit()
        self.go()
        self.assertEqual((len(self.calls('read')), len(self.calls('review'))), (2, 1))

    # ---- stopping and resuming

    def test_resume_after_kill_and_interrupt(self):
        self.put('Abel/Colossians 4_1.toml', block('quick'))
        self.put('Abel/Colossians 4_2.toml', block('slow'))
        self.commit()
        for sig, code in ((signal.SIGKILL, -9), (signal.SIGINT, 130), (signal.SIGTERM, 130), (signal.SIGHUP, 130)):
            self.plan({'slow': [{'special': 'sleep'}]})
            before = len(self.calls())
            p = self.start()
            saved = self.pipe / 'runs/Colossians_4/read_1.json'
            end = time.time() + 20
            while time.time() < end and not (saved.exists() and any('slow' in c['seen'] for c in self.calls()[before:])):
                time.sleep(0.02)
            p.send_signal(sig)
            p.communicate(timeout=10)
            self.assertEqual(p.returncode, code)
            slow = [c['pid'] for c in self.calls() if 'slow' in c['seen']][-1]
            if sig == signal.SIGKILL:
                os.kill(slow, signal.SIGKILL)  # nothing can clean up after a SIGKILL
            else:
                self.assertRaises(ProcessLookupError, os.kill, slow, 0)
        self.plan()
        self.go()
        self.assertEqual(sum('quick' in c['prompt'] for c in self.calls()), 1)

    def test_usage_limit(self):
        for v in (1, 2, 3):
            self.put(f'Abel/Colossians 4_{v}.toml', block(f'words{v}'))
        self.plan({'words2': [{'special': 'limit'}]})
        out = self.go('--jobs', '1', code=3)
        self.assertIn('resets Dec 22 at 6am (America/New_York)', out)
        self.assertEqual(len(self.calls()), 2)
        self.assertEqual(self.result()['status'], 'usage limit')
        self.plan()
        self.go()
        self.assertEqual(len(self.calls()), 4)

    def test_failed_job_blocks_apply_and_flaky_one_does_not(self):
        self.put('Abel/Colossians 4_1.toml', block('moves'))
        self.put('Abel/Colossians 4_2.toml', block('other'))
        moves = {'moves': [refile('Colossians 4_3', evidence='moves')]}
        self.plan({**moves, 'other': [{'special': 'fail'}]})
        self.go(code=1)
        self.assertEqual((len(self.calls()), self.commits(), self.result()['status']), (2, ['files'], 'failed'))
        self.plan({**moves, 'other': [{}, {'special': 'flaky'}, {'special': 'flaky'}, {}]})
        self.go()
        self.assertEqual((len(self.calls('read')), self.statuses()), (5, ['applied']))
        self.plan()

    # ---- applying

    def test_refile_kinds(self):
        other = "[[commentary]]\nquote='''stays'''\nsource_url=\"u\"\n\n# a remark\n"
        self.put('Abel/Colossians 4_1.toml', block('goes far', extra='time=399\nappend_to_author_name=" (x)"\n'), other, block('copied'))
        self.put('Abel/Colossians 4_2.toml', block('alone'))
        self.put('Abel/Colossians 4_3.toml', "[[commentary]]\nquote='''no newline at the end'''")
        self.plan({'goes far': [refile('Ephesians 6_1-3', 'Daniel 13_22', evidence='goes far')],
                   'copied': [refile('Colossians 4_1', 'John 1_51-2_1', evidence='copied')],
                   'alone': [refile('Colossians 4_3', evidence='alone')]})
        self.go()
        far = tomllib.loads((self.repo / 'Abel/Ephesians 6_1-3.toml').read_text())['commentary'][0]
        self.assertEqual(far, {'quote': 'goes far\n', 'source_url': URL, 'source_title': 'T', 'time': 399, 'append_to_author_name': ' (x)'})
        self.assertEqual((self.repo / 'Abel/Colossians 4_1.toml').read_text(), other + '\n' + block('copied'))
        self.assertEqual(self.quotes('Abel/Daniel 13_22.toml'), ['goes far'])
        self.assertEqual(self.quotes('Abel/John 1_51-2_1.toml'), ['copied'])
        self.assertIsNone(self.quotes('Abel/Colossians 4_2.toml'))
        self.assertEqual(self.quotes('Abel/Colossians 4_3.toml'), ['no newline at the end', 'alone'])
        self.clean()
        body = self.git('log', '-1', '--format=%B').strip()
        self.assertEqual(body, 'check filing colossians 4: refile 3, split 0, remove 0 (each approved by its own reviewer)')

    def test_split(self):
        text = "First about it's sense. Then\nthe second \\ part 'quoted'"
        self.put('Abel/Colossians 4_1-2.toml', block(text), block('stays'))
        self.put('Abel/Colossians 4_3.toml', '[[commentary]]\nsource_url="u"\nquote="""\nAlpha \\"x\\" \'\'\' one. Beta\\ttwo"""\ntime=5\n')
        self.plan({'First about': [{'action': 'split', 'reason': 'r', 'evidence': 'sense. Then the second', 'pieces': [
                      {'starts_with': '', 'targets': ['Colossians 4_1']},
                      {'starts_with': 'Then the second', 'targets': ['Colossians 4_2', 'Ephesians 1_1']}]}],
                   'Alpha': [{'action': 'split', 'reason': 'r', 'evidence': 'Alpha "x" \'\'\' one. Beta', 'pieces': [
                      {'starts_with': '', 'targets': ['Colossians 4_3']}, {'starts_with': 'Beta', 'targets': ['Colossians 4_4']}]}]})
        self.go()
        self.assertEqual(self.quotes('Abel/Colossians 4_1.toml'), ["First about it's sense."])
        for f in ('Colossians 4_2', 'Ephesians 1_1'):
            self.assertEqual(self.quotes(f'Abel/{f}.toml'), ["Then\nthe second \\ part 'quoted'"])
        self.assertEqual(self.quotes('Abel/Colossians 4_1-2.toml'), ['stays'])
        self.assertEqual(self.quotes('Abel/Colossians 4_3.toml'), ['Alpha "x" \'\'\' one.'])
        four = tomllib.loads((self.repo / 'Abel/Colossians 4_4.toml').read_text())['commentary'][0]
        self.assertEqual(four, {'source_url': 'u', 'quote': 'Beta\ttwo\n', 'time': 5})
        self.assertIn('split 2', self.commits()[0])

    def test_remove(self):
        self.put('Abel/Colossians 4_1.toml', block('kept elsewhere'), block('nowhere else'), block('twin words'))
        self.put('Abel/John 2_1.toml', block('Kept, elsewhere!'))
        self.put('Abel/Colossians 4_2.toml', block('twin words'))
        self.put('Basil/John 2_1.toml', block('nowhere else'))
        self.plan({w: [{'action': 'remove', 'reason': 'r', 'evidence': w}] for w in ('kept elsewhere', 'nowhere else', 'twin words')})
        self.go('--no-apply')
        self.assertEqual(sorted(self.statuses()), ['approved', 'approved', 'needs owner', 'needs owner'])
        owner = self.report().split('## For the owner')[1]
        for words in ('approved, but the only copy: not applied, your decision', 'commentary 2 of 3, "nowhere else"'):
            self.assertIn(words, owner)
        self.assertEqual((self.commits(), self.decisions()), (['files'], []))
        self.go()
        self.assertEqual(sorted(self.statuses()), ['applied', 'applied', 'needs owner', 'needs owner'])
        left = (self.quotes('Abel/Colossians 4_1.toml'), self.quotes('Abel/Colossians 4_2.toml'))
        self.assertEqual(sum('twin words' in (q or []) for q in left), 1)
        self.assertIn('nowhere else', left[0])
        self.assertNotIn('kept elsewhere', left[0])
        self.assertIn('For the owner', self.report())

    def test_dirty_folder_staged_index_and_other_folder(self):
        self.put('Abel/Colossians 4_1.toml', block('moves'))
        self.plan({'moves': [refile('Colossians 4_3', evidence='moves')]})
        self.commit()
        self.put('Abel/John 1_1.toml', block('someone else at work'))
        self.assertIn('uncommitted changes (another session at work?) in: Abel', self.go(code=1))
        self.assertEqual((self.statuses(), self.result()['status']), (['approved'], 'not applied'))
        (self.repo / 'Abel/John 1_1.toml').unlink()
        self.put('Basil/John 1_1.toml', block('x'))
        self.git('add', 'Basil')
        self.assertIn('staged changes', self.go(code=1))
        self.assertEqual(self.quotes('Abel/Colossians 4_1.toml'), ['moves'])
        self.git('reset', '-q')
        self.go()  # another father's untracked file is no obstacle, and stays out of the commit
        self.assertEqual(self.git('status', '--porcelain').split(), ['??', '"Basil/John', '1_1.toml"'])
        self.assertEqual(len(self.calls()), 2)

    def test_no_apply_then_apply_then_rerun(self):
        self.put('Abel/Colossians 4_1.toml', block('moves'))
        self.plan({'moves': [refile('Colossians 4_3', evidence='moves')]})
        self.go('--no-apply')
        self.assertEqual((self.commits(), self.result()['status']), (['files'], 'reviewed'))
        self.go()
        self.assertEqual(len(self.commits()), 2)
        for _ in range(2):
            self.assertIn('already done', self.go())
        self.assertEqual((len(self.calls()), len(self.commits()), len(self.decisions())), (2, 2, 1))

    def test_chapter_done_under_an_earlier_prompt(self):
        self.put('Abel/Colossians 4_1.toml', block('one'))
        self.go()
        path = self.pipe / 'runs/Colossians_4/result.json'
        done = self.result()
        for signature, kept in ((check_filing.Chapter.STILL_GOOD[0], True), ('0' * 16, False)):
            path.write_text(json.dumps({**done, 'signature': signature}))
            self.assertEqual('already done' in self.go('--no-apply'), kept)
        path.write_text(json.dumps({**done, 'signature': check_filing.Chapter.STILL_GOOD[0]}))
        self.put('Abel/Colossians 4_2.toml', block('new'))  # a new block is still read
        self.commit()
        self.assertNotIn('already done', self.go())
        self.assertIn('new', self.calls()[-1]['prompt'])

    def test_new_block_under_a_new_prompt(self):
        """Only the new block is read, also when the first try stops at the usage limit."""
        self.put('Abel/Colossians 4_1.toml', block('one'))
        self.put('Abel/Colossians 4_9.toml', block('nine'))
        self.go()
        path = self.pipe / 'runs/Colossians_4/result.json'
        path.write_text(json.dumps({**self.result(), 'signature': check_filing.Chapter.STILL_GOOD[0]}))
        prompt = self.pipe / 'prompts/read.md'
        prompt.write_text(prompt.read_text() + '\nchanged\n')
        self.put('Abel/Colossians 4_2.toml', block('new'))
        self.commit()
        before = {c['prompt'] for c in self.calls()}
        self.plan({'new': [{'special': 'limit'}, {}]})
        self.go(code=3)
        self.go()
        asked = ''.join(c['prompt'] for c in self.calls() if c['prompt'] not in before)
        self.assertEqual([w in asked for w in ('<<<\none', '<<<\nnine', '<<<\nnew')], [False, False, True])
        self.assertIn('already done', self.go())
        self.assertEqual([len(self.result()['covered'])], [3])
        prompt.write_text(prompt.read_text() + '\nchanged again\n')  # and the prompts since then are not still good
        before = {c['prompt'] for c in self.calls()}
        self.go()
        asked = ''.join(c['prompt'] for c in self.calls() if c['prompt'] not in before)
        self.assertEqual([w in asked for w in ('<<<\none', '<<<\nnine', '<<<\nnew')], [True] * 3)

    def test_stopped_under_a_prompt_that_is_still_good(self):
        """A stop at the usage limit, then another change of prompt; the one before is still good too."""
        self.put('Abel/Colossians 4_1.toml', block('one'))
        self.go()
        path = self.pipe / 'runs/Colossians_4/result.json'
        path.write_text(json.dumps({**self.result(), 'signature': check_filing.Chapter.STILL_GOOD[0]}))
        prompt = self.pipe / 'prompts/read.md'
        prompt.write_text(prompt.read_text() + '\nchanged\n')
        self.put('Abel/Colossians 4_2.toml', block('new'))
        self.commit()
        self.plan({'new': [{'special': 'limit'}, {}]})
        before = {c['prompt'] for c in self.calls()}
        self.go(code=3)
        also = self.result()['signature']
        prompt.write_text(prompt.read_text() + '\nchanged again\n')
        self.go(patch=f'check_filing.Chapter.STILL_GOOD += ({also!r},)')
        asked = ''.join(c['prompt'] for c in self.calls() if c['prompt'] not in before)
        self.assertEqual([w in asked for w in ('<<<\none', '<<<\nnew')], [False, True])

    def test_blocks_from_the_duplicate_check_are_known(self):
        self.put('Abel/Colossians 4_1.toml', block('one'))
        self.go()
        done = self.result()
        self.put('Abel/Colossians 4_2.toml', block('re-cut'))
        self.commit()
        row = {'key': 'k', 'tool': 'other', 'now': [['Abel/Colossians 4_2.toml', common.quote_hash('re-cut')]]}
        ledger, left = self.pipe / 'decisions.jsonl', [{'file': row['now'][0][0], 'hash': row['now'][0][1]}]
        for tool, were, known in (('other', [], False), ('check_duplicates', left, False), ('check_duplicates', [], True)):
            ledger.write_text(json.dumps({**row, 'tool': tool, 'blocks_were': were}) + '\n')
            self.assertEqual('already done' in self.go('--no-apply'), known)
            if not known:  # as it was before that run
                (self.pipe / 'runs/Colossians_4/result.json').write_text(json.dumps(done))
        self.put('Abel/Colossians 4_3.toml', block('new'))
        self.commit()
        self.assertNotIn('already done', self.go())
        self.assertIn('new', self.calls()[-1]['prompt'])

    def test_stale_block(self):
        self.put('Abel/Colossians 4_1.toml', block('moves'))
        self.put('Abel/Colossians 4_2.toml', block('goes'))
        self.plan({w: [refile('Colossians 4_3', evidence=w)] for w in ('moves', 'goes')})
        self.commit()
        # another session changes and commits a block between the reading and the apply
        self.go(patch=f'''
import subprocess
real = check_filing.Apply.run
def run(self):
    p = common.ROOT / "Abel/Colossians 4_1.toml"
    p.write_text(p.read_text().replace("moves", "moved on"))
    subprocess.run(["git", "commit", "-qam", "theirs"], cwd=common.ROOT, check=True)
    real(self)
check_filing.Apply.run = run''')
        self.assertEqual(sorted(self.statuses()), ['applied', 'stale'])
        self.assertEqual(self.quotes('Abel/Colossians 4_1.toml'), ['moved on'])
        self.assertEqual(self.quotes('Abel/Colossians 4_3.toml'), ['goes'])

    def test_target_already_has_the_passage(self):
        self.put('Abel/Colossians 4_1.toml', block('Aa words'), block('Bb words'), block('Cc words'), block('Dd words'),
                 block('Ee words', extra='append_to_author_name=" (dub.)"\n'))
        self.put('Abel/Colossians 4_9.toml', block('ee words'))
        self.put('Abel/Colossians 4_7.toml', block('aa words!'))
        self.put('Abel/Colossians 4_8.toml', block('bb words', url=''))
        self.put('Abel/Colossians 4_6-8.toml', block('cc words'))
        self.plan({'Ee': [refile('Colossians 4_9', evidence='Ee words')], 'Aa': [refile('Colossians 4_7', evidence='Aa words')], 'Bb': [refile('Colossians 4_8', evidence='Bb words')],
                   'Cc': [refile('Colossians 4_7', evidence='Cc words')], 'Dd': [refile('Colossians 4_7', evidence='Dd words')]})
        self.go()
        self.assertIsNone(self.quotes('Abel/Colossians 4_1.toml'))
        self.assertEqual(self.quotes('Abel/Colossians 4_7.toml'), ['aa words!', 'Cc words', 'Dd words'])
        self.assertEqual(self.quotes('Abel/Colossians 4_8.toml'), ['bb words', 'Bb words'])
        self.assertEqual(self.quotes('Abel/Colossians 4_9.toml'), ['ee words', 'Ee words'])
        report = self.report()
        for words in ('already had this passage: not added again', 'now there twice', 'also in the overlapping Abel/Colossians 4_6-8.toml'):
            self.assertIn(words, report)

    def test_blocks_trading_places(self):
        self.put('Abel/Colossians 4_1.toml', block('same words', title='one'))
        self.put('Abel/Colossians 4_2.toml', block('same words', title='two'))
        self.plan({'same words': [refile('Colossians 4_2', evidence='same words')]})
        self.commit()
        # 4_1 -> 4_2 while 4_2 -> 4_1: neither may take the other, which is leaving, for a copy that stays
        self.go('--jobs', '1', code=1)
        self.plan({'same words': [refile('Colossians 4_2', evidence='same words'), refile('Colossians 4_1', evidence='same words')]})
        shutil.rmtree(self.pipe / 'runs')
        shutil.rmtree(self.fake / 'calls')
        (self.fake / 'calls').mkdir()
        self.go('--jobs', '1')
        titles = [tomllib.loads((self.repo / f'Abel/Colossians 4_{v}.toml').read_text())['commentary'][0]['source_title'] for v in (1, 2)]
        self.assertEqual(titles, ['two', 'one'])

    def test_odd_quotes_and_line_endings(self):
        odd = '[[commentary]]\nquote="a \'\'\' and \\"\\"\\" and \\\\ back"\nsource_url="u"\n'
        crlf = block('crlf one\nline two').replace('\n', '\r\n')
        self.put('Abel/Colossians 4_1.toml', odd, block('back\\slash "" text'))
        (self.repo / 'Abel/Colossians 4_2.toml').write_bytes((crlf + '\r\n' + block('stays').replace('\n', '\r\n')).encode())
        self.put('Abel/Colossians 4_3.toml', block('there'))
        self.plan({' and ': [refile('Colossians 4_3', evidence="a ''' and \"\"\" and \\ back")],
                   'slash': [refile('Colossians 4_3', evidence='back\\slash "" text')],
                   'crlf one': [{'action': 'split', 'reason': 'r', 'evidence': 'crlf one line two', 'pieces': [
                       {'starts_with': '', 'targets': ['Colossians 4_4']}, {'starts_with': 'line two', 'targets': ['Colossians 4_5']}]}]})
        self.go()
        self.assertEqual((self.repo / 'Abel/Colossians 4_3.toml').read_text(),
                         block('there') + '\n' + odd + '\n' + block('back\\slash "" text'))
        self.assertEqual((self.repo / 'Abel/Colossians 4_2.toml').read_bytes(), block('stays').replace('\n', '\r\n').encode())
        self.assertEqual((self.repo / 'Abel/Colossians 4_5.toml').read_bytes(), block('line two').replace('\n', '\r\n').encode())

    def test_identical_blocks_in_one_file(self):
        self.put('Abel/Colossians 4_1.toml', block('twice'), block('middle'), block('twice'))
        self.plan({'twice': [refile('Colossians 4_2', evidence='twice')]})
        self.go()
        self.assertEqual(self.statuses(), ['applied', 'applied'])
        self.assertEqual(self.quotes('Abel/Colossians 4_1.toml'), ['middle'])
        self.assertEqual(self.quotes('Abel/Colossians 4_2.toml'), ['twice'])

    def crash(self, patch):
        self.put('Abel/Colossians 4_1.toml', block('moves'), block('stays'))
        self.put('Abel/Colossians 4_2.toml', block('goes'))
        self.plan({'moves': [refile('Colossians 4_3', evidence='moves')], 'goes': [refile('Ephesians 1_1', evidence='goes')]})
        self.go(code=9, patch='import os\n' + patch)
        self.assertTrue((self.pipe / 'runs/Colossians_4/journal.json').exists())

    def settled(self):
        self.go()
        self.assertEqual((len(self.commits()), len(self.decisions()), len(self.calls())), (2, 2, 4))
        self.assertEqual(self.quotes('Abel/Colossians 4_1.toml'), ['stays'])
        self.assertEqual(self.quotes('Abel/Colossians 4_3.toml'), ['moves'])
        self.assertEqual((self.result()['status'], self.statuses()), ('done', ['applied', 'applied']))
        self.assertEqual(self.result()['commit'], self.git('rev-parse', 'HEAD').strip())
        self.clean()
        self.assertIn('already done', self.go())

    def test_crash_while_writing(self):
        self.crash('real = check_filing.put\ndef put(f, t):\n    real(f, t)\n    os._exit(9)\ncheck_filing.put = put')
        self.settled()

    GIT = 'real = common.git\ndef git(*a, **k):\n    {}\ncommon.git = git'

    def test_crash_between_write_and_commit(self):
        self.crash(self.GIT.format('if a[0] == "commit": os._exit(9)\n    return real(*a, **k)'))
        self.assertNotEqual(self.git('status', '--porcelain'), '')
        self.settled()

    def test_crash_just_after_commit(self):
        self.crash(self.GIT.format('out = real(*a, **k)\n    if a[0] == "commit": os._exit(9)\n    return out'))
        self.settled()

    def test_crash_then_someone_elses_edit(self):
        self.crash(self.GIT.format('if a[0] == "commit": os._exit(9)\n    return real(*a, **k)'))
        self.put('Abel/Colossians 4_3.toml', block('someone else'))
        self.assertIn('settle by hand', self.go(code=1))
        self.assertEqual(self.quotes('Abel/Colossians 4_3.toml'), ['someone else'])

    def test_crash_then_someone_else_commits_our_changes(self):
        self.crash(self.GIT.format('if a[0] == "commit": os._exit(9)\n    return real(*a, **k)'))
        self.git('add', '-A')
        self.git('commit', '-q', '-m', 'theirs')
        self.settled()

    def test_failure_after_the_commit(self):
        self.put('Abel/Colossians 4_1.toml', block('moves'))
        self.plan({'moves': [refile('Colossians 4_3', evidence='moves')]})
        out = self.go(code=1, patch='def broken(*a):\n    raise OSError("disk full")\ncheck_filing.finish = broken')
        self.assertIn('APPLIED (commit ', out)
        self.assertNotIn('NOT APPLIED', out)
        self.assertEqual((self.result()['status'], self.result()['commit'], self.statuses()),
                         ('applied, but not recorded', self.git('rev-parse', 'HEAD').strip(), ['applied']))
        self.assertIn('Status: applied, but not recorded, commit', self.report())
        self.go()
        self.assertEqual((self.result()['status'], len(self.commits()), len(self.decisions())), ('done', 2, 1))

    def test_accented_folder(self):
        nfc = 'Vincent of L\u00e9rins'
        nfd = unicodedata.normalize('NFD', nfc)
        self.put(f'{nfd}/metadata.toml', '')
        self.put(f'{nfd}/Colossians 4_1.toml', block('moves'))
        self.plan({'moves': [refile('Colossians 4_3', evidence='moves')]})
        self.commit()
        self.put(f'{nfd}/John 1_1.toml', block('someone else'))
        self.assertIn('another session', self.go(code=1))
        (self.repo / nfd / 'John 1_1.toml').unlink()
        self.go()
        self.clean()
        self.assertEqual(self.result()['outcomes'][0]['file'], f'{nfc}/Colossians 4_1.toml')
        self.assertEqual(self.quotes(f'{nfd}/Colossians 4_3.toml'), ['moves'])

    def test_failed_commit_restores_everything(self):
        self.put('Abel/Colossians 4_1.toml', block('moves'))
        self.plan({'moves': [refile('Colossians 4_3', evidence='moves')]})
        self.commit()
        hook = self.repo / '.git/hooks/pre-commit'
        hook.parent.mkdir(exist_ok=True)
        hook.write_text('#!/bin/sh\nexit 1\n')
        hook.chmod(0o755)
        self.go(code=1)
        self.clean()
        self.assertEqual((self.statuses(), self.decisions()), (['approved'], []))
        hook.unlink()
        self.go()
        self.assertEqual(len(self.commits()), 2)

    def test_check_catches_a_lost_block(self):
        self.put('Abel/Colossians 4_1.toml', block('moves'), block('bystander'))
        self.plan({'moves': [refile('Colossians 4_3', evidence='moves')]})
        out = self.go(code=1, patch='real = check_filing.common.cut_block\n'
                      'def cut(text, raw):\n    pre, blocks = common.split_blocks(text)\n    return pre\n'
                      'common.cut_block = cut')
        self.assertIn('would be lost', out)
        self.clean()

    def test_chapters_in_order(self):
        self.put('Abel/Colossians 1_1.toml', block('moves'))
        self.put('Abel/Colossians 2_1.toml', block('two'))
        self.plan({'moves': [refile('Colossians 2_2', evidence='moves'), {}]})
        self.go(chapter='1-2')
        self.assertEqual(len(self.calls('read')), 3)
        before = len(self.calls())
        self.assertEqual(self.go(chapter='all').count('already done'), 2)  # 3 and 4 are empty
        self.assertEqual(len(self.calls()), before)

    def test_unreadable_file_fails_its_chapter_only(self):
        self.put('Basil/Colossians 2_1.toml', block('two'))
        for bad in (b"[[commentary]]\nquote='''cut off", b'\xff\xfe', b'\xef\xbb\xbf' + block('bom').encode(), b'# a header only\n', b'',
                    block('one').encode() + b'\n [[commentary]]\nquote="indented"\n'):
            self.put('Abel/Colossians 1_1.toml')
            (self.repo / 'Abel/Colossians 1_1.toml').write_bytes(bad)
            self.assertIn('Abel/Colossians 1_1.toml: cannot be read', self.go(chapter='1-2', code=1))
            self.assertEqual(self.result(2)['status'], 'done')


class Pure(unittest.TestCase):
    def test_which_commentary(self):
        b = {'quote': 'one two three four five six seven eight nine\nten eleven', 'index': 1, 'count': 3}
        self.assertEqual(check_filing.which(b), 'commentary 2 of 3, "one two three four five six seven eight nine ten ..."')
        self.assertEqual(check_filing.which({'quote': 'short', 'index': 0, 'count': 1}), '"short"')

    def test_vanished_file_is_no_match(self):
        gone = Path(tempfile.gettempdir()) / 'nowhere' / 'John 1_1.toml'
        index = [(gone, 0, common._bare('some words here'))]
        self.assertEqual(common.filings_of(index, 'Some words, here'), [])
        self.assertEqual(common.related(index, [('k', gone, 1, 'Some words, here')]), {'k': []})
        self.assertEqual(common._bare_blocks(str(gone), 0, 0), ())

    def test_shared_run_is_found_wherever_it_stands(self):
        run = ' '.join('abcdefghijklmnopqrstuvwxyz'[i % 26] * 3 + str(i) for i in range(20))
        for n in range(40):
            other = 'z' * n + ' ' + run + ' tail'
            self.assertIn('shares 20 of', common.relation('head of it ' + run + ' end', other)[0])
            with unittest.mock.patch.object(common, '_quotes', lambda f: [other]):
                got = common.related([('f', 0, common._bare(other))], [('k', 'g', 0, 'head of it ' + run + ' end')])
            self.assertEqual(len(got['k']), 1)

    def test_find_once(self):
        self.assertEqual(check_filing.find_once('breathe the air', 'the air'), 8)
        self.assertEqual(check_filing.find_once('breathe the', 'the'), 8)
        self.assertIsNone(check_filing.find_once('the one, the other', 'the'))

    def test_limit_messages(self):
        for s in ("You've hit your 5-hour limit", 'Claude AI usage limit reached|1', '5-hour limit reached'):
            self.assertTrue(common.LIMIT_RE.search(s))
        self.assertFalse(common.LIMIT_RE.search('API rate limit reached'))

    def test_unescape(self):
        self.assertEqual(common.unescape({'a': ['say \\"x\\"']}), {'a': ['say "x"']})

    def test_ranges(self):
        self.assertTrue(common.overlap('John 1_50-2_1', 'John 2_1'))
        self.assertFalse(common.overlap('John 1_1-3', 'John 1_4'))
        self.assertFalse(common.overlap('John 1_1', '1 John 1_1'))


def main():
    only = sys.argv[1] if len(sys.argv) > 1 else ''
    tests = [t for c in (Case, Pure) for t in unittest.defaultTestLoader.loadTestsFromTestCase(c) if only in t.id()]
    t0 = time.time()

    def one(test):
        r = unittest.TestResult()
        test.run(r)
        return r
    with ThreadPoolExecutor(8) as pool:
        results = list(pool.map(one, tests))
    bad = [x for r in results for x in r.failures + r.errors]
    for test, trace in bad:
        print(f'FAIL {test.id()}\n{trace}')
    print(f'{len(tests) - len(bad)} of {len(tests)} passed in {time.time() - t0:.1f} s')
    return bool(bad)


if __name__ == '__main__':
    sys.exit(main())
