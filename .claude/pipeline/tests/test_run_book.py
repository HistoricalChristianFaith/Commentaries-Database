#!/usr/bin/env python3
"""Tests of run_book.py, each in its own throwaway repo: with fake tools, and with the real ones and a fake `claude`.
Run this file to run them in parallel."""
import datetime
import json
import os
import signal
import subprocess
import sys
import time
import unittest
from concurrent.futures import ThreadPoolExecutor

import test_check_filing as filing
import test_write_summaries as summaries
from test_check_filing import TESTS, block, refile

import common
import run_book

RUNNER = '''
import sys
sys.dont_write_bytecode = True
sys.path.insert(0, sys.argv.pop(1))
import datetime, run_book
clock = [datetime.datetime(2026, 12, 20, 12, tzinfo=datetime.timezone.utc)]
def sleep(s):
    clock[0] += datetime.timedelta(seconds=s)
exec(sys.argv.pop(1))
sys.exit(run_book.main(sys.argv[1:]))
'''
CLOCK = 'run_book.now, run_book.sleep = lambda: clock[0], sleep\n'
FAKE_TOOLS = "run_book.TOOL_DIR = run_book.common.HERE / 'fake_tools'\n"
# steps.json: {tool: [step, ...]}: the n-th run of a tool does the n-th step (the last one repeats): exit with "code", print
# "lines", write "results" {chapter: {...}}. A chapter it says nothing of is "done", if the code is 0 or 1.
TOOL = r'''
import json, signal, sys, time
from pathlib import Path
here, tool, book = Path(__file__).parent, Path(__file__).stem, sys.argv[1]
calls = here / 'calls.jsonl'
n = sum(json.loads(x)['tool'] == tool for x in calls.read_text().splitlines()) if calls.exists() else 0
with calls.open('a') as f:
    f.write(json.dumps({'tool': tool, 'argv': sys.argv[1:]}) + '\n')
steps = json.loads((here / 'steps.json').read_text()).get(tool, [{}])
step = steps[min(n, len(steps) - 1)]
if 'sleep' in step:
    def stop(*_):
        (here / 'stopped').write_text('x')
        sys.exit(130)
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    (here / 'started').write_text('x')
    time.sleep(step['sleep'])
    signal.signal(signal.SIGTERM, stop)
    time.sleep(60)
prefix = {'check_filing': '', 'check_duplicates': 'dup_', 'write_summaries': 'sum_'}[tool]
for c, r in step.get('results', {}).items():
    d = here.parent / f'runs/{prefix}{book}_{c}'
    d.mkdir(parents=True, exist_ok=True)
    (d / 'result.json').write_text(json.dumps({'status': 'done', 'errors': [], 'outcomes': [], **r}))
lines = step.get('lines', [])
for x in lines:
    print('12:00:00 ' + x)
code = step.get('code', 0)
for c in range(1, 5):
    if code < 2 and not any(f'{book} {c}:' in x for x in lines) and str(c) not in step.get('results', {}) and c not in step.get('silent', []):
        print(f'12:00:00 {book} {c}: done; see report')
sys.exit(code)
'''
LIMIT = {'code': 3, 'lines': ['Colossians 1: done; see x', 'plan usage limit reached; resets {}. Everything finished is kept: run the same command again then.']}
ORDER = ['check_filing', 'check_duplicates', 'write_summaries']


def limit(text):
    return {**LIMIT, 'lines': [x.replace('{}', text) for x in LIMIT['lines']]}


class Book(filing.Case):
    def start(self, *args, patch=''):
        return subprocess.Popen([sys.executable, '-c', RUNNER, str(self.pipe), patch, 'Colossians', *args],
                                env=self.env, cwd=self.top, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)

    def file(self, name):
        return (self.pipe / 'runs/book_Colossians' / name).read_text()

    def result(self):
        return json.loads(self.file('result.json'))

    def until(self, there):
        end = time.time() + 20
        while not there():
            self.assertLess(time.time(), end)
            time.sleep(0.02)


class Fake(Book):
    """With fake tools."""
    def setUp(self):
        super().setUp()
        self.tools = self.pipe / 'fake_tools'
        self.tools.mkdir()
        for t in ORDER:
            (self.tools / f'{t}.py').write_text(TOOL)
        self.steps()
        self.commit()

    def steps(self, **steps):
        (self.tools / 'steps.json').write_text(json.dumps(steps))

    def start(self, *args, patch=CLOCK):
        return super().start(*args, patch=FAKE_TOOLS + patch)

    def ran(self):
        return [c['tool'] for c in common.read_jsonl(self.tools / 'calls.jsonl')]

    def test_order_and_arguments(self):
        self.go('--rewrite', '--jobs', '3', '--model', 'm')
        calls = common.read_jsonl(self.tools / 'calls.jsonl')
        self.assertEqual([c['tool'] for c in calls], ORDER)
        same = ['Colossians', 'all', '--jobs', '3', '--model', 'm']
        self.assertEqual([c['argv'] for c in calls], [same, same, [*same, '--rewrite']])
        r = self.result()
        self.assertEqual((r['status'], [len(t['finished']) for t in r['tools']], r['waiting']), ('done', [4, 4, 4], []))
        self.assertIn('Status: done', self.file('report.md'))
        self.assertIn('Colossians 4: done; see report', self.file('log.txt'))

    def test_usage(self):
        self.go('--jobs', '0', code=2)
        self.go('Nonsense', code=2)
        self.assertEqual(self.ran(), [])

    def test_limit_waits_for_the_reset(self):
        self.steps(check_filing=[limit('Dec 22 at 6am (America/New_York)'), limit('3pm (UTC)'), {}])
        out = self.go(patch=CLOCK + 'import atexit; atexit.register(lambda: print("CLOCK", clock[0]))')
        self.assertEqual(self.ran(), ['check_filing'] * 3 + ORDER[1:])
        self.assertIn('it resets Dec 22 at 6am (America/New_York). Waiting until ' + run_book.local(
            datetime.datetime(2026, 12, 22, 11, 2, tzinfo=datetime.timezone.utc)), self.file('log.txt'))
        self.assertIn('CLOCK 2026-12-22 15:02:00', out)

    def test_limit_without_a_time_is_tried_again_for_eight_days(self):
        self.steps(check_filing=[limit('(time not given)')])
        out = self.go(code=1, patch=CLOCK + 'run_book.UNKNOWN = datetime.timedelta(hours=12)')
        self.assertEqual(len(self.ran()), 17)
        self.assertIn('gave up', out)
        self.assertNotIn('check_duplicates', self.ran())
        self.assertIn('To go on', self.file('report.md'))

    def test_failure_once_is_no_matter(self):
        self.steps(check_filing=[{'code': 1, 'lines': ['Colossians 2: FAILED: odd']}, {}])
        self.assertIn('chapters 2 not finished; running it once more', self.go())
        self.assertEqual(self.ran(), ['check_filing', *ORDER])
        self.assertEqual(self.result()['tools'][0]['failed'], {})

    def test_failure_twice_stops_before_the_next_tool(self):
        bad = {'code': 1, 'lines': ['Colossians 2: NOT APPLIED: uncommitted changes (another session at work?) in: Abel'],
               'results': {'3': {'status': 'failed', 'errors': ['Colossians 3 read_5: no such model']}}}
        self.steps(check_duplicates=[bad])
        self.go(code=1)
        self.assertEqual(self.ran(), ORDER[:2] + ['check_duplicates'])
        r = self.result()
        self.assertEqual([t['status'] for t in r['tools']], ['done', 'failed', 'not started'])
        self.assertEqual((r['status'], r['tools'][1]['finished'], sorted(r['tools'][1]['failed'])), ('failed', [1, 4], ['2', '3']))
        for words in ('Colossians 2: NOT APPLIED: uncommitted changes (another session at work?) in: Abel',
                      'Colossians 3: failed: Colossians 3 read_5: no such model', 'run_book.py "Colossians"`'):
            self.assertIn(words, self.file('report.md'))
        self.steps()
        self.go()  # the same command goes on
        self.assertEqual(self.result()['status'], 'done')

    def test_last_tool_fails(self):
        self.steps(write_summaries=[{'code': 1, 'lines': ['Colossians 1: done; see x', 'Colossians 1: NOT PUBLISHED, changed while this ran']}])
        self.go(code=1)
        self.assertEqual(self.result()['tools'][2]['finished'], [2, 3, 4])

    def test_silence_is_not_success(self):
        self.steps(check_filing=[{'silent': [3]}])
        self.assertIn('without a word', self.go(code=1))
        self.assertEqual(self.ran(), ['check_filing'] * 2)

    def test_crash_shows_the_last_lines(self):
        self.steps(check_filing=[{'code': 1, 'lines': ['Traceback', 'ValueError: odd'], 'silent': [1, 2, 3, 4]}])
        self.go(code=1)
        self.assertIn('ValueError: odd', self.file('report.md'))

    def test_refusal_stops_at_once(self):
        self.steps(check_filing=[{'code': 2, 'lines': ['ANTHROPIC_API_KEY is set']}])
        self.go(code=1)
        self.assertEqual(self.ran(), ['check_filing'])
        self.assertIn('ANTHROPIC_API_KEY is set', self.file('report.md'))

    def test_another_run_has_a_chapter(self):
        busy = {'code': 2, 'lines': ['ERROR: another run is working on this chapter']}
        self.steps(check_filing=[busy, busy, {}])
        self.assertIn('trying again in a minute', self.go())
        self.assertEqual(self.ran(), ['check_filing'] * 2 + ORDER)
        self.steps(check_filing=[busy])
        out = self.go(code=1, patch=CLOCK + 'run_book.BUSY = datetime.timedelta(minutes=20)')
        self.assertIn('stopped: another run of check_filing has kept a chapter', out)
        self.assertEqual(self.ran()[5:], ['check_filing'] * 4)

    def test_signals_and_lock(self):
        for sig in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
            self.steps(check_filing=[{'sleep': 0.5}])  # deaf at first, as a tool that is writing
            for f in ('started', 'stopped'):
                (self.tools / f).unlink(missing_ok=True)
            p = self.start()
            self.until((self.tools / 'started').exists)
            if sig == signal.SIGTERM:
                self.assertIn('being run already', self.go(code=2))
                self.assertIn('Status: running', self.file('report.md'))
            p.send_signal(sig)
            p.communicate(timeout=20)
            self.assertEqual(p.returncode, 1)
            self.assertTrue((self.tools / 'stopped').exists())
            self.assertEqual((self.result()['status'], self.result()['why']), ('stopped', 'it was interrupted'))
        self.assertEqual(set(self.ran()), {'check_filing'})

    def test_signal_while_waiting(self):
        self.steps(check_filing=[limit('Dec 22 at 6am')])
        p = self.start(patch='')  # the real clock
        log = self.pipe / 'runs/book_Colossians/log.txt'
        self.until(lambda: log.exists() and 'Waiting until' in log.read_text())
        p.terminate()
        p.communicate(timeout=20)
        self.assertEqual((p.returncode, self.result()['status']), (1, 'stopped'))


class Real(Book):
    """With the real tools and a fake `claude`, which has a plan of its own for the summaries."""
    def setUp(self):
        super().setUp()
        (self.fake / 'sum/calls').mkdir(parents=True)
        (self.fake / 'sum/plan.json').write_text('{}')
        (self.top / 'sum_claude').write_text(summaries.FAKE)
        fake = self.top / 'bin/claude'
        fake.unlink()
        fake.write_text(f"""#!{sys.executable}
import os, subprocess, sys
prompt = sys.stdin.read()
hook = {str(self.top / 'hook.py')!r}
if os.path.exists(hook):
    exec(open(hook).read())
script = {str(TESTS / 'fake_claude.py')!r}
if prompt.startswith(('# Summary', '# Who tells what\\n', '# Checker: ', '# Editor\\n', '# Reviewer of the edits\\n', '# The lead of', '# Reviewer of a lead')):
    script = {str(self.top / 'sum_claude')!r}
    os.environ['FAKE_DIR'] += '/sum'
sys.exit(subprocess.run([sys.executable, script, *sys.argv[1:]], input=prompt, text=True).returncode)
""")
        fake.chmod(0o755)

    def agents(self):
        return len(self.calls()) + len(list((self.fake / 'sum/calls').glob('*.json')))

    def a_book(self):
        self.long = 'twice said ' + 'x ' * 30
        self.put('Abel/Colossians 1_1.toml', block('this is for abroad'))
        self.put('Abel/Colossians 2_1.toml', block('no comment at all'))
        self.put('Abel/Colossians 4_1.toml', block(self.long))
        self.put('Abel/Colossians 4_1-2.toml', block(self.long, title=''))
        big = [q + summaries.LONG for q in ('one', 'two', 'three')]
        self.put('Basil/Colossians 3_1.toml', *map(block, big))
        self.commit()
        self.plan({'for abroad': [refile('Ephesians 1_1', evidence='this is for abroad')],
                   'no comment': [{'action': 'remove', 'evidence': 'no comment at all', 'reason': 'it holds none'}],
                   'twice said': [{}, {'same': [['B01', 'B02']], 'proposals': [{
                       'blocks': ['B01', 'B02'], 'reason': 'once is enough', 'filings': [
                           {'from': 'B01', 'starts_with': '', 'ends_with': '', 'targets': ['Colossians 4_1-3']}]}]}]})
        (self.fake / 'sum/plan.json').write_text(json.dumps({'write': {'3_1': [
            {'summary': summaries.link(big[0], 'Basil') + ' says' + ' word' * 400 + '.'}]}}))

    def test_the_whole_book_and_again(self):
        self.a_book()
        self.go()
        r = self.result()
        self.assertEqual([(t['tool'], t['applied'], len(t['finished']), len(t['commits'])) for t in r['tools']],
                         [('check_filing', 1, 4, 1), ('check_duplicates', 1, 4, 1), ('write_summaries', 1, 4, 1)])
        self.assertEqual([t['calls'] for t in r['tools']], [6, 3, 5])  # the summary: written, reviewed, and three checkers
        self.assertEqual(r['other_books'], [['Ephesians', 1, 1]])
        self.assertEqual([(w['tool'], w['chapter'], w['kind']) for w in r['waiting']],
                         [('check_filing', 2, 'only copy'), ('write_summaries', 3, 'LONG summary')])
        self.assertEqual(self.quotes('Abel/Colossians 4_1-3.toml'), [self.long.strip()])
        for words in (f'`{self.repo.resolve()}/Abel/Colossians 2_1.toml`', 'remove from Colossians 2_1', 'it holds none', '- Ephesians 1: 1'):
            self.assertIn(words, self.file('report.md'))
        self.clean()
        n, report = self.agents(), self.result()['tools']
        self.go()
        self.assertEqual(self.agents(), n)
        self.assertEqual(self.result()['tools'], report)
        self.assertEqual(len(self.commits()), 4)
        (self.repo / 'Abel/Colossians 2_1.toml').unlink()  # the owner decides
        self.commit()
        self.go()
        self.assertEqual([w['kind'] for w in self.result()['waiting']], ['LONG summary'])
        self.go('--rewrite')  # what this tool wrote is not written again
        self.assertEqual(self.agents(), n)

    def test_dirty_folder_then_resume(self):
        self.a_book()
        self.put('Abel/Colossians 1_9.toml', block('somebody is at work'))
        out = self.go(code=1)
        self.assertIn('in: Abel', out)
        r = self.result()
        self.assertEqual((sorted(r['tools'][0]['failed']), r['tools'][0]['finished'], r['tools'][1]['status']), (['1'], [2, 3, 4], 'not started'))
        self.assertIn('Colossians 1: NOT APPLIED: uncommitted changes', self.file('report.md'))
        n = self.agents()
        self.commit()
        self.go()
        r = self.result()
        self.assertEqual((r['status'], r['tools'][0]['applied'], r['tools'][0]['calls']), ('done', 1, n))  # counted from the first start
        self.assertEqual(sum(c['prompt'].startswith('# Filing') for c in self.calls()), n)

    def test_limit_with_the_real_tools(self):
        self.put('Abel/Colossians 4_1.toml', block('one'))
        self.plan({'one': [{'special': 'limit'}, {}]})
        self.go(patch=CLOCK)
        self.assertIn('it resets Dec 22 at 6am (America/New_York). Waiting until', self.file('log.txt'))
        self.assertEqual(self.result()['status'], 'done')

    def test_stopping_leaves_no_agent(self):
        self.put('Abel/Colossians 4_1.toml', block('slow'))
        self.commit()
        self.plan({'slow': [{'special': 'sleep'}, {}]})
        p = self.start()
        self.until(self.calls)
        p.terminate()
        p.communicate(timeout=20)
        self.assertEqual((p.returncode, self.result()['status']), (1, 'stopped'))
        self.assertRaises(ProcessLookupError, os.kill, self.calls()[0]['pid'], 0)
        self.go()
        self.assertEqual((self.result()['status'], self.agents()), ('done', 2))

    def change_under_review(self, times):
        """Somebody edits the commentary while its filing is reviewed, so many times."""
        f = self.repo / 'Abel/Colossians 1_1.toml'
        (self.top / 'hook.py').write_text(f"""
if prompt.startswith('# Filing reviewer') and 'for abroad' in prompt:
    text = open({str(f)!r}).read()
    if text.count('again') < {times}:
        open({str(f)!r}, 'w').write(text.replace('for abroad', 'for abroad again'))
""")

    def test_a_block_changed_while_judged_is_judged_again(self):
        self.a_book()
        self.change_under_review(1)
        out = self.go(code=1)  # the second time it is judged; then the folder has uncommitted changes
        self.assertIn('changed by someone else while it was being judged', out)
        self.commit()
        self.go()
        self.assertEqual(self.quotes('Abel/Ephesians 1_1.toml'), ['this is for abroad again'])

    def test_a_block_changed_again_and_again_stops_the_run(self):
        self.a_book()
        self.change_under_review(9)
        self.go(code=1)
        r = self.result()
        self.assertEqual((r['status'], list(r['tools'][0]['failed']), r['tools'][1]['status']), ('failed', ['1'], 'not started'))
        self.assertIn('not judged: Abel/Colossians 1_1.toml', self.file('report.md'))

    def test_the_checks_run_until_they_settle(self):
        self.a_book()
        plan = json.loads((self.fake / 'plan.json').read_text())
        plan['read']['twice said'].append({})
        (self.fake / 'plan.json').write_text(json.dumps(plan))
        self.put('Abel/Colossians 4_3.toml', block('another matter'))  # beside the new 4_1-3 only
        self.commit()
        self.assertIn('gives the checks work again: check_duplicates in chapter 4', self.go())
        n = self.agents()
        self.go()
        self.assertEqual(self.agents(), n)

    def test_checks_that_do_not_settle_are_not_done(self):
        self.a_book()
        self.put('Abel/Colossians 4_3.toml', block('another matter'))
        self.commit()
        self.go(code=1, patch='run_book.EXTRA_ROUNDS = 0')
        r = self.result()
        self.assertEqual((r['status'], r['tools'][2]['status']), ('failed', 'done'))
        self.assertIn('there is work again: check_duplicates in chapter 4', r['why'])

    def test_a_report_in_spite_of_damaged_files(self):
        self.a_book()
        self.put('Summary/Colossians 4_1.toml', '[summary')
        self.commit()
        self.go(code=1)
        report = self.file('report.md')
        for words in ('Status: failed: write_summaries failed twice', 'Colossians 4: FAILED', 'the summaries of Colossians 4: ToolError', 'only copy'):
            self.assertIn(words, report)
        (self.repo / 'Summary/Colossians 4_1.toml').unlink()
        self.commit()
        self.go()
        f = self.pipe / 'runs/Colossians_2/result.json'
        f.write_text(f.read_text()[:100])
        self.go(code=1)
        self.assertIn('Status: failed: check_filing failed twice', self.file('report.md'))
        self.assertIn('only copy', self.file('report.md'))  # by the ledger

    def test_a_report_in_spite_of_a_bug(self):
        self.a_book()
        self.go(patch="run_book.waiting_filing = lambda *a: 1 / 0")
        self.assertIn('the filing check of Colossians 1: ZeroDivisionError', self.file('report.md'))
        self.assertIn('LONG summary', self.file('report.md'))
        self.go(patch="run_book.run_tools = lambda *a: 1 / 0", code=1)
        self.assertIn('Status: failed: run_book.py itself failed: ZeroDivisionError', self.file('report.md'))
        self.assertIn('Traceback', self.file('log.txt'))

    def test_keep_and_what_stays_listed(self):
        def kinds():
            return [w['kind'] for w in self.result()['waiting']]
        self.a_book()
        self.go()
        self.assertEqual(kinds(), ['only copy', 'LONG summary'])
        ids = [w['id'] for w in self.result()['waiting']]
        self.assertIn(f'1. `{ids[0]}` Colossians 2, check_filing, only copy', self.file('report.md'))
        self.assertIn('not in the report', self.go('--keep', ids[0], 'nonsense', code=2))
        self.go('--keep', ids[0])
        self.assertEqual(kinds(), ['LONG summary'])
        self.assertNotIn('only copy', self.file('report.md'))
        self.assertIn('Status: done', self.file('report.md'))
        self.put('Basil/Colossians 3_9.toml', *[block(q + summaries.LONG) for q in ('four', 'five', 'six')])  # the same chapter
        self.commit()
        self.go()
        self.assertEqual((kinds(), self.result()['kept']), (['LONG summary'], 1))
        self.put('Abel/Colossians 2_1.toml', block('no comment at all, he says'))
        self.commit()
        self.go()
        self.assertEqual((kinds(), self.result()['kept']), (['only copy', 'LONG summary'], 0))

    def test_what_waits_stays_listed_when_only_new_blocks_are_read(self):
        """A chapter finished under an earlier prompt gets a new block: the proposals left to the owner there are still listed."""
        self.a_book()
        self.go()
        for path in self.pipe.glob('runs/Colossians_*/result.json'):
            path.write_text(json.dumps({**json.loads(path.read_text()), 'signature': 'c3ae7661ec154cd3'}))
        prompt = self.pipe / 'prompts/read.md'
        prompt.write_text(prompt.read_text() + '\nchanged\n')
        self.put('Basil/Colossians 2_9.toml', block('a newcomer'))
        self.commit()
        self.go()
        self.assertIn('only copy', [w['kind'] for w in self.result()['waiting']])

    def test_agents_of_a_killed_tool_are_ended(self):
        self.put('Abel/Colossians 4_1.toml', block('slow'))
        self.commit()
        self.plan({'slow': [{'special': 'sleep'}, {}]})
        p = self.start()
        self.until(self.calls)
        tool = subprocess.run(['pgrep', '-P', str(p.pid), '-f', 'check_filing.py'], capture_output=True, text=True).stdout.split()
        self.assertEqual(len(tool), 1)
        other = subprocess.Popen(['sleep', '60'])  # a number that has gone to something else
        self.addCleanup(other.wait)
        self.addCleanup(other.kill)
        (self.pipe / f'runs/book_Colossians/agents/{other.pid}').touch()
        os.kill(int(tool[0]), signal.SIGKILL)
        out = p.communicate(timeout=40)[0]
        self.assertEqual(p.returncode, 0, out)
        self.assertIn('ended 1 agents that a killed tool had left', out)
        self.assertRaises(ProcessLookupError, os.kill, self.calls()[0]['pid'], 0)
        self.assertIsNone(other.poll())

    def test_a_changed_source_page_is_read_afresh(self):
        self.env['WRITINGS_DB'] = str(self.top / 'writings')
        page = self.top / 'writings/Abel/Page.html'
        page.parent.mkdir(parents=True)
        page.write_text('<p>Here is what he told us at length.</p>')
        self.put('Abel/Colossians 4_1.toml', block('twice said and more'))
        self.put('Abel/Colossians 4_1-2.toml', block('twice said and more'))
        self.commit()
        cut = {'same': [['B01', 'B02']], 'proposals': [{'blocks': ['B01', 'B02'], 'reason': 'the page has it', 'filings': [
            {'from': 'source', 'source_file': 'Abel/Page.html', 'source_title': 'Page', 'starts_with': 'Here is what', 'ends_with': 'at length',
             'targets': ['Colossians 4_1-2']}]}]}
        other = json.loads(json.dumps(cut).replace('Here is what', 'Now he says').replace('at length', 'in brief'))
        self.plan({'twice said': [{}, cut, other]}, {'twice said': [{'special': 'fail'}, {'special': 'fail'}, {}]})
        self.go(code=1)
        reads = self.pipe / 'runs/dup_Colossians_4'
        (reads / 'read_Abel_the_Great.json').write_text('{}')
        page.write_text('<p>Now he says it in brief.</p>')
        out = self.go()
        self.assertIn('Colossians 4, Abel: the source page (or another of his filings) has changed since', out)
        self.assertRegex(out, r'Colossians 4: Abel, Abel/Colossians 4_1(-2)?\.toml: not settled; the database or the source page has changed')
        self.assertEqual(self.quotes('Abel/Colossians 4_1-2.toml'), ['Now he says it in brief.'])
        self.assertTrue((reads / 'read_Abel_the_Great.json').exists())
        self.assertEqual(self.result()['status'], 'done')

    def test_another_proposal_on_a_kept_block_comes_back(self):
        self.a_book()
        self.go()
        self.go('--keep', self.result()['waiting'][0]['id'])
        f = self.pipe / 'runs/Colossians_2/result.json'
        f.write_text(f.read_text().replace('"needs owner"', '"unresolved"').replace('"action": "remove"', '"action": "refile"').replace(
            '"targets": []', '"targets": ["Colossians 2_2"]'))
        self.go()
        self.assertEqual([w['kind'] for w in self.result()['waiting']], ['unresolved', 'LONG summary'])

    def test_agents_start_without_the_folder_for_their_numbers(self):
        self.put('Abel/Colossians 4_1.toml', block('one'))
        self.commit()
        folder = self.pipe / 'runs/book_Colossians'
        folder.mkdir(parents=True)
        (folder / 'agents').write_text('a file')  # so nothing can be written in it
        self.go()
        self.assertEqual((self.result()['status'], self.agents()), ('done', 1))

    def test_dry_run(self):
        self.a_book()
        out = self.go('--dry-run')
        self.assertIn('check_filing: 4 of 4 chapters have work; 7 blocks to read', out)
        self.assertIn('check_duplicates: 2 of 4 chapters have work; 5 blocks', out)
        self.assertIn('1 summaries to write, by number of commentaries: 1 with up to 4', out)
        self.assertIn('no estimate', out)
        self.assertEqual((self.agents(), (self.pipe / 'runs').exists()), (0, False))
        self.go()
        self.put('Abel/Colossians 1_9.toml', block('new'))
        out = self.go('--dry-run')
        self.assertIn('check_filing: 1 of 4 chapters have work; 1 blocks to read', out)
        self.assertIn('about $0 at list price', out)
        self.assertIn('write_summaries: 0 of 4 chapters have work', out)

    def test_what_the_chapter_check_leaves(self):
        self.a_book()
        plan = json.loads((self.fake / 'sum/plan.json').read_text())
        said = plan['write']['3_1'][0]['summary']

        def finding(problem, weight):
            return {'sentence': said, 'problem': problem, 'weight': weight}
        def changed(a, b):
            return {'decision': 'edit', 'reason': 'no good', 'edits': [{'verse': '3:1', 'old': a, 'new': b}]}
        told = {'verse': '', 'sentence': ''}
        (self.fake / 'sum/plan.json').write_text(json.dumps({
            **plan, 'alone': [{'findings': [finding('says what?', 'misleads'), finding('a trifle', 'minor')]}],
            'mend': [{'decisions': [{'finding': i, 'decision': 'fix', 'reason': 'so', 'told_at': told} for i in (1, 2)],
                      'edits': [{'finding': 1, 'verse': '3:1', 'old': ' says', 'new': ' said'}]}],
            'judge': [changed(' said', ' told'), changed(' told', ' said')] * 3}))  # so the edits are never approved
        self.go()
        waits = [w for w in self.result()['waiting'] if w['kind'].startswith('chapter check')]
        self.assertEqual([(w['kind'], w['why']) for w in waits], [('chapter check: alone', 'says what?')])
        self.assertIn('a trifle', (self.pipe / 'runs/sum_Colossians_3/report.md').read_text())
        out = self.go('--keep', waits[0]['id'])
        self.assertNotIn('says what?', (self.pipe / 'runs/book_Colossians/report.md').read_text(), out)

    def test_the_estimate_counts_the_work_on_the_chapter(self):
        self.a_book()
        self.go()
        jobs = common.read_jsonl(self.pipe / 'runs/sum_Colossians_3/jobs.jsonl')
        self.assertTrue({'Colossians 3_1 draft', 'Colossians 3 check lost_1_1 check'} <= {x['job'] for x in jobs})
        code = "import run_book, json; print(json.dumps(run_book.averages('write_summaries')[0]))"
        p = subprocess.run([sys.executable, '-c', f'import sys; sys.path.insert(0, {str(self.pipe)!r}); {code}'], env=self.env, capture_output=True, text=True)
        cost = json.loads(p.stdout)['0'][0]
        self.assertAlmostEqual(cost, sum(x['cost_usd'] for x in jobs))
        self.put('Basil/Colossians 3_2.toml', *[block(q + summaries.LONG) for q in ('four', 'five', 'six')])
        self.commit()
        self.go()                                      # one more of the same kind: the mean stays what it was, more or less
        p = subprocess.run([sys.executable, '-c', f'import sys; sys.path.insert(0, {str(self.pipe)!r}); {code}'], env=self.env, capture_output=True, text=True)
        self.assertLess(json.loads(p.stdout)['0'][0], 1.5 * cost)


class Pure(unittest.TestCase):
    def test_reset_time(self):
        def utc(*a):
            return datetime.datetime(*a, tzinfo=datetime.timezone.utc)
        at = utc(2026, 12, 20, 12)  # 7 am in New York
        ny = ' (America/New_York)'
        for text, want in (
                ('Dec 22 at 6am' + ny, utc(2026, 12, 22, 11)), ('Dec 22, 6:30pm' + ny + '.', utc(2026, 12, 22, 23, 30)),
                ('December 22, 2026 at 18:30 UTC', utc(2026, 12, 22, 18, 30)), ('Dec 22' + ny, utc(2026, 12, 22, 5)),
                ('Jan 2 at 12am' + ny, utc(2027, 1, 2, 5)), ('3am' + ny, utc(2026, 12, 20, 8)), ('12pm' + ny, utc(2026, 12, 20, 17)), ('12:01pm' + ny, utc(2026, 12, 19, 17, 1)),
                ('at 3:15 pm (UTC)', utc(2026, 12, 20, 15, 15)), ('12pm (UTC) \u00b7 /upgrade', at), ('11:30am (UTC)', utc(2026, 12, 20, 11, 30)),
                ('Dec 19 at 6am (UTC)', utc(2026, 12, 19, 6)), ('6am (Europe/Berlin)', utc(2026, 12, 20, 5)),
                ('(time not given)', None), ('', None), ('Monday 3am', None), ('3am (Mars/Base)', None), ('Dec 32', None),
                ('13pm (UTC)', None), ('25:00 (UTC)', None), ('7', None), ('Foo 3 at 6am', None), ('in 3 hours', None)):
            self.assertEqual(run_book.reset_time(text, at), want, text)
        here = datetime.datetime(2026, 12, 21, 3).astimezone()
        self.assertEqual(run_book.reset_time('Dec 21 at 3am', at), here)

    def test_next_try(self):
        at = datetime.datetime(2026, 12, 20, 12, tzinfo=datetime.timezone.utc)
        for text, minutes in (('1pm (UTC)', 62), ('11:30am (UTC)', 5), ('Dec 19 (UTC)', 30), ('8:40am (UTC)', 5), ('6pm (UTC)', 5), ('Dec 20 at 11:30am (UTC)', 5), ('Dec 20 at 6pm (UTC)', 362), ('soon', 30)):
            self.assertEqual((run_book.next_try(text, at)[0] - at).total_seconds(), minutes * 60, text)


def main():
    only = sys.argv[1] if len(sys.argv) > 1 else ''
    tests = [c(name) for c in (Fake, Real, Pure) for name in vars(c) if name.startswith('test') and only in f'{c.__name__}.{name}']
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
