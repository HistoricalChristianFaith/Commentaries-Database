#!/usr/bin/env python3
"""Run the three tools over a whole book, one after the other: check_filing, check_duplicates, write_summaries (see README.md).

    python3 .claude/pipeline/run_book.py "<Book>" [--rewrite] [--dry-run] [--jobs N] [--model M]
    python3 .claude/pipeline/run_book.py "<Book>" --keep <id> ...    # the owner keeps these things of the report as they are

A tool starts only when the one before has finished every chapter. At the plan's usage limit it waits for the reset and
goes on. It commits what the tools commit, and never pushes. The same command resumes after a stop: the tools skip what
is finished. Everything is in runs/book_<Book>/: log.txt, report.md, result.json.

Exit: 0 done, 1 stopped or something failed, 2 usage.
"""
import argparse
import collections
import datetime
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import traceback
import zoneinfo
from pathlib import Path

import check_duplicates
import check_filing
import common
import write_summaries
from common import ToolError, parse_range, read_json, read_jsonl

MODULES = {'check_filing': check_filing, 'check_duplicates': check_duplicates, 'write_summaries': write_summaries}
TOOL_DIR = common.HERE
MARGIN = datetime.timedelta(minutes=2)       # waited beyond a reset
JUST_RESET = datetime.timedelta(minutes=5)   # until the next try when the reset is less than GRACE ago, or has no date
GRACE = datetime.timedelta(hours=1)          # agents at work when the limit was met may outlast the reset
SESSION = datetime.timedelta(hours=5)        # the limit whose message has no date is never further ahead than this
UNKNOWN = datetime.timedelta(minutes=30)     # until the next try when the reset can't be told
GIVE_UP = datetime.timedelta(days=8)
BUSY, BUSY_GIVE_UP = datetime.timedelta(minutes=1), datetime.timedelta(hours=1)  # another run has the chapter
EXTRA_ROUNDS = 2                             # of the two checks, when what they changed gives them work again
CHECKS = ('check_filing', 'check_duplicates')
OPEN = ('unresolved', 'needs owner', 'stale', 'left')
stopping = False


def now():
    return datetime.datetime.now(datetime.timezone.utc)


sleep = time.sleep


def local(t):
    return f'{t.astimezone():%a %d %b %Y %H:%M}'


# ---------------------------------------------------------------- the usage limit

RESET_RE = re.compile(
    r'(?:(?P<month>[a-z]{3,9})\.? (?P<day>\d{1,2})(?:st|nd|rd|th)?(?:,? (?P<year>\d{4}))?)?'
    r'(?:(?:^|,? )(?:at )?(?P<hour>\d{1,2})(?::(?P<minute>\d\d))? ?(?P<half>[ap]m)?)?'
    r'(?: \(?(?P<zone>[a-z]+(?:/[a-z_+\-/0-9]+)?)\)?)?', re.I)
MONTHS = 'jan feb mar apr may jun jul aug sep oct nov dec'.split()


def reset_time(text, at):
    """The moment that a limit's message names ("Dec 22 at 6am (America/New_York)", "3am", "Dec 22"), as seen at the
    moment `at`; None if it can't be read. Without a zone it is this computer's time."""
    m = RESET_RE.fullmatch(' '.join(re.split('[\u00b7|]', text)[0].split()).rstrip('.'))
    if not m or not (m['month'] or m['hour']) or m['hour'] and not (m['minute'] or m['half']):
        return None
    try:
        zone = zoneinfo.ZoneInfo(m['zone']) if m['zone'] else None
        hour, minute = int(m['hour'] or 0), int(m['minute'] or 0)
        if m['half']:
            if not 1 <= hour <= 12:
                return None
            hour = hour % 12 + 12 * (m['half'].lower() == 'pm')
        here = at.astimezone(zone)
        if m['month']:
            month = MONTHS.index(m['month'][:3].lower()) + 1
            days = [(int(y), month, int(m['day'])) for y in ([m['year']] if m['year'] else range(here.year - 1, here.year + 2))]
        else:
            days = [(d.year, d.month, d.day) for d in (here + datetime.timedelta(days=n) for n in (-1, 0, 1))]
        found = []
        for d in days:
            try:
                found.append(datetime.datetime(*d, hour, minute, tzinfo=zone).astimezone(datetime.timezone.utc))
            except ValueError:  # 29 February
                pass
    except (ValueError, OSError, zoneinfo.ZoneInfoNotFoundError):
        return None
    if m['month']:
        return min(found, key=lambda t: abs(t - at), default=None)
    # A time alone is that of the 5-hour limit: one further ahead than that is today's or yesterday's, gone by already.
    return next((t for t in reversed(found) if t <= at + SESSION), None)


def next_try(text, at):
    """(when to try again, why then)."""
    reset = reset_time(text, at)
    if not reset:
        return at + UNKNOWN, f'the reset time cannot be read from "{text}"'
    if reset > at:
        return reset + MARGIN, f'it resets {text}'
    dated = re.match(r'[a-z]{3,9}\.? \d', text, re.I) and not text.lower().startswith('at ')
    return at + (UNKNOWN if dated and reset <= at - GRACE else JUST_RESET), f'the reset it names is past: {text}'


# ---------------------------------------------------------------- running a tool

class Log:
    def __init__(self, path):
        self.path = path

    def raw(self, line):
        with open(self.path, 'a', encoding='utf-8') as f:
            f.write(line + '\n')
        try:
            print(line, flush=True)
        except OSError:  # the terminal is gone
            pass

    def __call__(self, msg):
        self.raw(f'== {local(now())}: {msg}')


def load(path):
    """A JSON file of a run; {} if there is none or it is damaged."""
    try:
        r = read_json(path, {})
        return r if isinstance(r, dict) else {}
    except (ValueError, OSError):
        return {}


def agents_env(folder):
    """The environment for a tool in which each `claude` it starts leaves its process id in the folder `agents`."""
    real = shutil.which('claude')
    if not real:
        return dict(os.environ)  # the tool will say so
    shim = folder / 'bin/claude'
    try:
        shim.parent.mkdir(parents=True, exist_ok=True)
        # In a subshell: a redirection that fails would end the script itself.
        shim.write_text('#!/bin/sh\n( : > "$RUN_BOOK_AGENTS/$$" ) 2> /dev/null\nexec "$RUN_BOOK_CLAUDE" "$@"\n')
        shim.chmod(0o755)
        (folder / 'agents').mkdir(exist_ok=True)
    except OSError:  # only what a killed tool leaves can't be ended then
        if not os.access(shim, os.X_OK):
            return dict(os.environ)
    return {**os.environ, 'PATH': f'{shim.parent}{os.pathsep}{os.environ.get("PATH", "")}', 'RUN_BOOK_CLAUDE': real,
            'RUN_BOOK_AGENTS': str(folder / 'agents')}


def sweep(folder, log):
    """End the agents of this book's runs whose tool is gone (it was killed, so it could not do so itself)."""
    killed = 0
    for _ in range(20):
        noted = {int(f.name): f for f in (folder / 'agents').glob('[0-9]*')}
        if not noted:
            break
        rows = [x.split(None, 2) for x in subprocess.run(['ps', '-axo', 'pid=,ppid=,command='], capture_output=True, text=True,
                                                         errors='replace').stdout.splitlines()]
        # A number may have gone to another process since: an agent is told by its command line, one without its tool by its parent.
        agents = {int(r[0]): r[1] for r in rows if len(r) == 3 and '--no-session-persistence' in r[2]}
        orphans = [pid for pid in noted if agents.get(pid) == '1']
        for pid, f in noted.items():
            if pid not in agents:
                f.unlink(missing_ok=True)
        if not orphans:
            break
        for pid in orphans:
            try:
                os.killpg(pid, signal.SIGKILL)  # each leads a group of its own
                killed += 1
            except (ProcessLookupError, PermissionError):
                pass
        time.sleep(0.2)
    if killed:
        log(f'ended {killed} agents that a killed tool had left')


def launch(tool, args, folder, log):
    """(exit code, its output lines). Asked to stop, it asks the tool to, until it has."""
    p = subprocess.Popen([sys.executable, str(TOOL_DIR / f'{tool}.py'), *args], cwd=common.ROOT, stdin=subprocess.DEVNULL,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding='utf-8', errors='replace',
                         start_new_session=True, env=agents_env(folder))
    lines = []

    def read():
        for line in p.stdout:
            lines.append(line.rstrip('\n'))
            log.raw(lines[-1])
    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    asked = None
    while p.poll() is None:
        # More than once: a tool that is writing its changes ignores signals for some seconds.
        if stopping and (asked is None or time.monotonic() - asked > 3):
            p.terminate()
            asked = time.monotonic()
        time.sleep(0.1)
    if p.returncode < 0:
        time.sleep(0.5)  # an agent just being started has yet to leave its number
    sweep(folder, log)
    reader.join(30)
    return p.returncode, lines


def run_dir(tool, book, n):
    return common.RUNS / f'{MODULES[tool].Chapter.PREFIX}{book} {n}'.replace(' ', '_')


def result_times(tool, book, chapters):
    files = {n: run_dir(tool, book, n) / 'result.json' for n in chapters}
    return {n: f.stat().st_mtime_ns if f.is_file() else 0 for n, f in files.items()}


def outcome(tool, book, chapters, code, lines, before):
    """(the chapters a tool finished, {chapter: why it failed}), from what it printed and the results it wrote."""
    finished, failed = set(), {}
    for line in lines:
        m = re.match(rf'\S+ {re.escape(book)} (\d+): (.*)', line)
        if m and re.match('done; see|already done; see|nothing to write;', m[2]):
            finished.add(int(m[1]))
        elif m and re.match(r'FAILED: |NOT |APPLIED \(', m[2]):
            failed.setdefault(int(m[1]), []).append(m[2])
    after = result_times(tool, book, chapters)
    for n in chapters:
        if after[n] != before[n] and n not in failed:
            r = load(run_dir(tool, book, n) / 'result.json')
            if r.get('status') not in ('done', 'usage limit'):
                status = r.get('status', 'its result.json is damaged')
                failed[n] = [f'{status}: {e}' for e in r.get('errors', [])] or [status]
    finished -= set(failed)
    if code == 0:  # it says that all is well: only if every chapter does
        failed.update({n: ['the tool ended without a word on this chapter'] for n in chapters if n not in finished | set(failed)})
    return finished, failed


def work_left(tool, book, n, model, jobs):
    """What a tool would have to do in a chapter now, '' for nothing."""
    try:
        c = MODULES[tool].Chapter(book, n, common.Claude(model), jobs)
        if tool == 'write_summaries':
            return ', '.join(u['stem'] for u in to_write(c))
        return 'commentaries it has not judged' if c.blocks and not c.already_done() else ''
    except Exception as e:  # whatever it is, the chapter can't be called finished
        return f'cannot be looked at: {e!r}'


def still_whole(o):
    """Whether the blocks of an outcome of check_duplicates are all as they were."""
    return all(there(b['file'], b['hash']) for b in o['blocks_were'])


def ask_afresh(book, chapters, log):
    """Where check_duplicates could not carry a proposal through although its blocks are as they were, the source page (or another
    filing) has changed. Its reader's answer is kept by the blocks alone, so it would come back for ever: put it aside."""
    for n in chapters:
        folder = run_dir('check_duplicates', book, n)
        for o in load(folder / 'result.json').get('outcomes', []):
            if o['status'] == 'stale' and still_whole(o):
                name = re.escape(f'read_{o["father"]}'.replace(' ', '_'))
                for f in [f for f in folder.glob('read_*.json') if re.fullmatch(rf'{name}(_part\d+)?\.json', common.nfc(f.name))]:
                    os.replace(f, f.with_suffix('.json.old'))
                    log(f'{book} {n}, {o["father"]}: the source page (or another of his filings) has changed since a proposal was made, '
                        'so his commentaries will be read afresh')


def unjudged(tool, book, chapters, model, jobs):
    """{chapter: why} where a check left a proposal undone because a commentary changed under it, and has not judged that since."""
    out = {}
    for n in chapters if tool in CHECKS else []:
        stale = [o for o in load(run_dir(tool, book, n) / 'result.json').get('outcomes', []) if o['status'] == 'stale']
        if stale and work_left(tool, book, n, model, jobs):
            whole = [o for o in stale if 'blocks_were' in o and still_whole(o)]
            files = dict.fromkeys(f for o in stale if o not in whole for f in ([o['file']] if 'file' in o else [b['file'] for b in o['blocks_were']]))
            out[n] = [f'changed by someone else while it was being judged, so not judged: {", ".join(files)}'] if files else []
            out[n] += [f'{o["father"]}, {o["blocks_were"][0]["file"]}: not settled; {"; ".join(o["notes"])}' for o in whole]
    return out


def wait_until(until):
    """False if asked to stop meanwhile. By the clock, in short sleeps: the computer may sleep in between."""
    while not stopping and now() < until:
        sleep(min(5, max(0.01, (until - now()).total_seconds())))
    return not stopping


def good_calls(book, chapters):
    return sum(bool(x['ok']) for t in MODULES for n in chapters for x in read_jsonl(run_dir(t, book, n) / 'jobs.jsonl'))


def stage(tool, args, a, chapters, folder, log):
    """Run a tool until it has finished the book: (status, why, the chapters finished, {chapter: why it failed}).
    The status is 'done', 'failed' or 'stopped'."""
    book, failures, since, busy, calls = a.book, 0, None, None, good_calls(a.book, chapters)
    while True:
        before = result_times(tool, book, chapters)
        code, lines = launch(tool, args, folder, log)
        finished, failed = outcome(tool, book, chapters, code, lines, before)
        if tool == 'check_duplicates':
            ask_afresh(book, chapters, log)
        if stopping or code == 130:
            return 'stopped', 'it was interrupted', finished, failed
        if code == 2 and any('another run is working on this chapter' in x for x in lines):
            busy = busy or now()
            if now() + BUSY > busy + BUSY_GIVE_UP:
                return 'stopped', f'another run of {tool} has kept a chapter of {book} for an hour', finished, failed
            log(f'another run of {tool} is working on a chapter of {book}; trying again in a minute')
            if not wait_until(now() + BUSY):
                return 'stopped', 'it was interrupted', finished, failed
            continue
        busy = None
        if code == 0 and (undone := unjudged(tool, book, chapters, a.model, a.jobs)):
            finished, failed = finished - set(undone), {**failed, **undone}
        if code == 2:
            return 'stopped', f'{tool} refused: ' + ' '.join([x for x in lines if x.strip()][-1:]), finished, failed
        if code == 3:
            if (n := good_calls(book, chapters)) > calls:  # it got on since the last limit
                since, calls = None, n
            at = now()
            since = since or at
            text = next((m[1] for x in reversed(lines) if (m := re.search(r'usage limit reached; resets (.*?)\. Everything', x))), '')
            until, why = next_try(text, at)
            if until > since + GIVE_UP:
                return 'stopped', f'plan usage limit ({why}): gave up, {GIVE_UP.days} days are the most it waits', finished, {}
            log(f'plan usage limit; {why}. Waiting until {local(until)}, then going on')
            if not wait_until(until):
                return 'stopped', 'it was interrupted while waiting for the usage limit to reset', finished, {}
            log(f'going on with {tool}')
            continue
        if code == 0 and not failed:
            return 'done', '', finished, {}
        failures += 1
        if failures == 2:
            tail = '' if failed else ': ' + ' / '.join(lines[-3:])
            return 'failed', f'{tool} failed twice (exit {code}){tail}', finished, failed
        log(f'{tool} ended with exit {code}' + (f', chapters {", ".join(map(str, sorted(failed)))} not finished' if failed else '')
            + '; running it once more')
        for n, x in sorted(failed.items()):
            log(f'  {book} {n}: {"; ".join(x)}')


# ---------------------------------------------------------------- what waits for the owner

def there(file, wanted):
    """Whether a commentary file still has a block with this hash."""
    try:
        return any(common.quote_hash(common.parse_block(b)['quote']) == wanted
                   for b in common.split_blocks(common.read_text(common.ROOT / file))[1])
    except ToolError:
        return True


def item(tool, n, kind, about, files, proposed, why):
    """`about`: what an owner's decision on it holds for (the text, and what is proposed); when that changes, the thing is another one."""
    return {'id': common.sha16(json.dumps([tool, *about]))[:8], 'tool': tool, 'chapter': n, 'kind': kind,
            'files': [str(f) for f in files], 'proposed': proposed, 'why': ' '.join(why.split())}


def reasons(o):
    last = [f'the last reviewer: {o["reviews"][-1]["reason"]}'] if o['reviews'] else []
    return '; '.join(filter(None, [*o['notes'], o.get('reason', ''), *last]))


def newest(rows, key):
    """The last row of each thing."""
    return list({key(o): o for o in rows}.values())


def settled_rows(tool, book, n, ledger, key):
    """A check's outcomes in a chapter: of its last finished run, with those of earlier runs whose blocks it did not read again;
    before that has ended, by the ledger."""
    r, old = (load(run_dir(tool, book, n) / f) for f in ('result.json', 'earlier.json'))
    if r.get('status') != 'done':
        return newest(ledger, key)
    return newest([*old['outcomes'], *r['outcomes']], key) if old.get('signature') == r['signature'] else r['outcomes']


def waiting_filing(book, n, ledger):
    return [item('check_filing', n, 'only copy' if o['status'] == 'needs owner' else o['status'],
                 [o['file'], o['hash'], o['status'], check_filing.describe(o, '')], [common.ROOT / o['file']],
                 f'{check_filing.describe(o, Path(o["file"]).stem)}; {o["which"]}', reasons(o))
            for o in settled_rows('check_filing', book, n, ledger, lambda o: (o['file'], o['hash']))
            if o['status'] in OPEN and there(o['file'], o['hash'])]


def waiting_duplicates(book, n, ledger):
    def key(o):
        return tuple(sorted((b['file'], b['hash']) for b in o['blocks_were']))
    out = []
    for o in settled_rows('check_duplicates', book, n, ledger, key):
        were = o['blocks_were']
        if o['status'] in OPEN and all(there(b['file'], b['hash']) for b in were):
            out.append(item('check_duplicates', n, o['status'], [*key(o), o['status'], o['what']], dict.fromkeys(common.ROOT / b['file'] for b in were),
                            o['what'] + '; ' + '; '.join(f'{b["label"]}: {b["which"]}' for b in were), reasons(o)))
    for o in ledger:
        for w in o.get('wording', []) if o['status'] == 'applied' else []:
            files = [f'{o["father"]}/{t}.toml' for t in o['filings'][w['filing'] - 1]['targets']]
            if w['page'] and (found := [(f, h) for f, h in o['now'] if f in files and there(f, h)]):
                out.append(item('check_duplicates', n, 'wording to check in the source', ['wording', w['page'], *found, w['differences']],
                                [w['page'], *(common.ROOT / f for f in files)], 'nothing: see whether the page has a slip',
                                '; '.join(x.strip(' -') for x in check_duplicates.show_wording(w, 'the page', ''))))
    return out


def waiting_summaries(book, n, ledger, model, jobs):
    """By the ledger: a run of this tool looks only at the verses that have work."""
    ws, out = write_summaries, []
    chapter = None if stopping else ws.Chapter(book, n, common.Claude(model), jobs)  # stopping has to be quick

    def published(o):
        file = common.ROOT / o['file']
        return ws.read_summary(common.read_text(file), file)['text'].strip() if file.is_file() else ''
    for o in newest([o for o in ledger if o['status'] == 'applied'], lambda o: o['stem']):
        words, usual = len(ws.plain(o['text']).split()), ws.band(len(o['counted']))
        if o['text'] and words > ws.LONG * usual[1] and published(o) == o['text']:
            out.append(item('write_summaries', n, 'LONG summary', ['LONG', o['stem'], o['text']], [common.ROOT / o['file']],
                            f'{o["stem"]}: nothing, it is published as it is', f'{words} words, where {usual[0]}-{usual[1]} are usual'))
    for o in newest(ledger, lambda o: o['stem']):
        if o['status'] not in OPEN or o['state'] == 'too large' or o['text'] and published(o) == o['text']:
            continue
        if chapter:
            verses = common.bible(book).around(*parse_range(o['stem'])[1:], 0)
            if ws.set_hash(ws.covering(chapter.blocks, verses)) != o['covering_hash']:
                continue  # its commentaries have changed since
        draft = run_dir('write_summaries', book, n) / f'draft_{o["stem"].split(" ")[-1]}.md'
        proposed = (f'a summary of {len(ws.plain(o["text"]).split())} words (the draft)' if o['text'] else f'no summary: {o["decline"]}'
                    if o['decline'] else 'removing the summary' if o['state'] == 'remove' else 'nothing')
        out.append(item('write_summaries', n, 'held back' if any('held back' in x or 'kept until' in x for x in o['notes']) else o['status'],
                        [o['stem'], o['covering_hash'], o['status'], o['text'], o['decline']], [common.ROOT / o['file'], *([draft] if o['text'] else [])],
                        f'{o["stem"]}: {proposed}', reasons(o)))
    check = read_json(run_dir('write_summaries', book, n) / 'result.json', {}).get('check') or {}
    for f in [f for f in check.get('left', []) if f.get('weight') != 'minor']:  # the minor ones are in the chapter's report
        if ws.still_stands(book, f):
            told = [[t['verse'], t['sentence']] for t in f['tellings']] or [[f['verse'], f['source']]]
            verses = list(dict.fromkeys(v for v, _ in told))
            out.append(item('write_summaries', n, f'chapter check: {f["check"]}', ['check', f['check'], f['problem'], *told],
                            [common.ROOT / f'{common.SUMMARY_FOLDER}/{book} {v.replace(":", "_")}.toml' for v in verses],
                            f'{", ".join(verses)}: nothing, published as it is', f['problem']))
    for u in chapter.units if chapter else []:
        if u['state'] == 'too large':
            out.append(item('write_summaries', n, 'too large', [u['stem'], u['covering_hash']], [common.ROOT / u['file']],
                            f'{u["stem"]}: nothing; to have it written: write_summaries.py "{book}" {n} --verses '
                            f'{u["ref"].split("_")[1]}' + (' --rewrite' if chapter.afresh else ''),
                            f'{ws.size(u["labels"].values())[1]:,} characters of commentary'))
    return out


def waiting(a, chapters, attempt):
    """Everything that waits for the owner. attempt(what, function): its result, or [] if it fails, which goes into the report."""
    rows, out = collections.defaultdict(list), []
    for e in read_jsonl(common.DECISIONS):
        if e.get('book') == a.book:
            rows[e.get('tool'), e.get('chapter')].append(e)
    for n in chapters:
        out += attempt(f'the filing check of {a.book} {n}', lambda: waiting_filing(a.book, n, rows['check_filing', n]))
        out += attempt(f'the duplicate check of {a.book} {n}', lambda: waiting_duplicates(a.book, n, rows['check_duplicates', n]))
        out += attempt(f'the summaries of {a.book} {n}', lambda: waiting_summaries(a.book, n, rows['write_summaries', n], a.model, a.jobs))
    return sorted({w['id']: w for w in out}.values(), key=lambda w: list(MODULES).index(w['tool']))


def other_books(book):
    """[(book, chapter, how many)] of the passages that check_filing has filed from this book into others."""
    filed = {(f, h) for e in read_jsonl(common.DECISIONS) if e.get('tool') == 'check_filing' and e['book'] == book
             and e['status'] == 'applied' for f, h in e['now']}
    order = common.canonical_books()
    n = collections.Counter((pr[0], pr[1][0]) for f, h in filed if (pr := parse_range(Path(f).stem)) and pr[0] != book and there(f, h))
    return [[b, c, k] for (b, c), k in sorted(n.items(), key=lambda x: (order.index(x[0][0]), x[0][1]))]


# ---------------------------------------------------------------- the report

def numbers(tool, book, chapters, start):
    rows = [e for e in read_jsonl(common.DECISIONS)[start['ledger']:] if e.get('tool') == tool and e['book'] == book]
    jobs = [x for n in chapters for x in read_jsonl(run_dir(tool, book, n) / 'jobs.jsonl') if x['time'] >= start['started']]
    count = collections.Counter(e['status'] for e in rows)
    return {'applied': count['applied'], 'denied': count['denied'], 'declined': count['declined'],
            'commits': list(dict.fromkeys(e['commit'] for e in rows if e.get('commit'))), 'calls': len(jobs),
            'agent_minutes': round(sum(x['seconds'] for x in jobs) / 60, 1),
            'cost_usd': round(sum(x['cost_usd'] or 0 for x in jobs), 2)}


def render(r):
    out = [f'# {r["book"]}: filing, duplicates, summaries', '', f'Status: {r["status"]}' + (f': {r["why"]}' if r['why'] else ''),
           f'Started {r["started"]}, ended {r["ended"]}. The counts are of this time only; the lists are of the whole book as it is now.']
    if r['status'] != 'done':
        out.append(f'To go on (what is finished is kept): `{r["command"]}`')
    out += ['', '## The tools', '']
    for t in r['tools']:
        c = t['commits']
        out.append(f'- {t["tool"]}: ' + ('not started' if t['status'] == 'not started' else
                   f'{t["status"]}, {len(t["finished"])} of {r["chapters"]} chapters finished') + f'; {t["applied"]} applied, {t["denied"]} denied, '
                   + (f'{t["declined"]} declined, ' if t['declined'] else '') + f'{sum(w["tool"] == t["tool"] for w in r["waiting"])} waiting for the owner; '
                   + (f'{len(c)} commits, {c[0][:10]}..{c[-1][:10]}' if len(c) > 1 else f'commit {c[0][:10]}' if c else 'no commits')
                   + f'; {t["calls"]} agent calls, {t["agent_minutes"]:.0f} agent-minutes, ${t["cost_usd"]:.2f} at list price (the plan pays)')
    failed = [(t['tool'], n, why) for t in r['tools'] for n, why in t['failed'].items()]
    if failed:
        out += ['', f'## Failed ({len(failed)})', '', *(f'- {tool}, {r["book"]} {n}: {"; ".join(why)}' for tool, n, why in failed)]
    out += ['', f'## Waiting for the owner ({len(r["waiting"])})', '']
    for i, w in enumerate(r['waiting'], 1):
        out += [f'{i}. `{w["id"]}` {r["book"]} {w["chapter"]}, {w["tool"]}, {w["kind"]}: ' + ', '.join(f'`{f}`' for f in w['files']),
                f'   - proposed: {w["proposed"]}', f'   - why: {w["why"]}']
    out += [] if r['waiting'] else ['nothing']
    if r['kept']:
        out += ['', f'{r["kept"]} more are kept as they are, by the owner\'s decision.']
    if r['problems']:
        out += ['', '## Could not be looked at, so this report lacks it', '', *(f'- {x}' for x in r['problems'])]
    if r['other_books']:
        out += ['', '## Filed into other books, by this and earlier runs', '', 'The summaries there may be out of date now.', '',
                *(f'- {b} {c}: {n}' for b, c, n in r['other_books'])]
    return '\n'.join(out) + '\n'


# ---------------------------------------------------------------- --dry-run

def band_of(n):
    return next(i for i, (most, *_) in enumerate(write_summaries.BANDS) if n <= most)


def averages(tool):
    """({size: (cost, seconds) of one block or summary}, the runs they come from); only summaries have more sizes than 0."""
    prefix, total, units, names = MODULES[tool].Chapter.PREFIX, collections.defaultdict(lambda: [0, 0]), collections.Counter(), []
    for f in sorted(common.RUNS.glob('*/jobs.jsonl')):
        r, name = load(f.parent / 'result.json'), f.parent.name
        if r.get('status') not in ('done', 'reviewed') or name != f'{prefix}{r["book"]} {r["chapter"]}'.replace(' ', '_'):
            continue
        size = {o['stem']: band_of(o['covering']) for o in r['outcomes']} if tool == 'write_summaries' else {}
        used, whole, drafted = set(), [0, 0], set()
        for x in read_jsonl(f):
            key = 0
            if tool == 'write_summaries':
                if x['job'].startswith((f'{r["book"]} {r["chapter"]} divide ', f'{r["book"]} {r["chapter"]} check ')):
                    whole = [whole[0] + (x['cost_usd'] or 0), whole[1] + x['seconds']]  # work on the chapter, for all its summaries
                    continue
                stem = re.sub(r' (draft|quotations|lead|(lead )?review \d+)$', '', x['job'])
                drafted.add(stem)  # by any run: the log has the work on the chapter of all of them
                if stem not in size:
                    continue
                key = size[stem]
                used.add(stem)
            total[key][0] += x['cost_usd'] or 0
            total[key][1] += x['seconds']
        for s in used:
            for i in (0, 1):
                total[size[s]][i] += whole[i] / len(drafted)
        units.update([size[s] for s in used] if size else {0: r['blocks']} if tool != 'write_summaries' else {})
        names.append(name)
    return {k: (cost / units[k], seconds / units[k]) for k, (cost, seconds) in total.items() if units[k]}, names


def to_write(chapter):
    """The units of a chapter that write_summaries would work on (the script removes some without an agent)."""
    last = read_json(chapter.dir / 'result.json', {})
    settled = {tuple(x) for x in last.get('covered', [])} if last.get('signature') == chapter.signature() else set()
    return [u for _, u in chapter.read_jobs() if u['state'] != 'too large' and tuple(chapter.mark(u)) not in settled]


def dry_run(book, chapters, a):
    code, cost, hours, unknown = 0, 0, 0, False
    for tool, module in MODULES.items():
        work, amount, chars, other = [], collections.Counter(), 0, collections.Counter()
        for n in chapters:
            try:
                c = module.Chapter(book, n, common.Claude(a.model), a.jobs)
            except ToolError as e:
                print(f'{tool}: {book} {n} CANNOT BE READ: {e}')
                code = 1
                continue
            if tool == 'write_summaries':
                units = to_write(c)
                sizes = [band_of(write_summaries.size(u['labels'].values())[0]) for u in units if u['state'] in write_summaries.TO_WRITE]
                amount.update(sizes)
                other.update(u['state'] for u in units if u['state'] == 'remove')
                other.update(u['state'] for u in c.units if u['state'] == 'too large')
                if units:
                    work.append(n)
            elif not c.already_done() and c.blocks:
                work.append(n)
                amount[0] += len(c.blocks)
                chars += sum(len(b['quote']) for b in c.blocks)
        mean, names = averages(tool)
        if tool == 'write_summaries':
            what = f'{sum(amount.values())} summaries to write' + (', by number of commentaries: ' + ', '.join(
                f'{amount[i]} with {"up to " + str(most) if most < 10 ** 9 else "more"}'
                for i, (most, *_) in enumerate(write_summaries.BANDS)) if amount else '') + ''.join(f'; {k} {s}' for s, k in other.items())
        else:
            what = f'{amount[0]:,} {"blocks" if tool == "check_filing" else "blocks in overlapping filings"} to read, {chars:,} characters'
        print(f'{tool}: {len(work)} of {len(chapters)} chapters have work; {what}')
        if not amount:
            continue
        if not mean:
            print('  no estimate: no earlier run to go by')
            unknown = True
            continue
        near = {k: mean[min(mean, key=lambda j: abs(j - k))] for k in amount}
        c, h = (sum(near[k][i] * n for k, n in amount.items()) for i in (0, 1))
        cost, hours = cost + c, hours + h / 3600
        print(f'  about ${c:.0f} at list price and {h / 3600:.1f} agent-hours, by the averages of {", ".join(names)}')
    print(f'{book}, all together: about ${cost:.0f} at list price (the plan pays) and {hours:.1f} agent-hours, so {hours / a.jobs:.1f} hours '
          f'or more with {a.jobs} at a time, and any waits for the usage limit' + (', without what has no estimate' if unknown else '') + '.')
    print('It is rough: work saved in chapters begun already is counted again, repeated trials are in the averages, and what the first two '
          'tools change makes more work or less for the next.')
    return code


# ---------------------------------------------------------------- the book

def begin(folder):
    """Where the counts of this run start: where an unfinished run before it began, or here."""
    last = load(folder / 'result.json')
    here = {'started': f'{datetime.datetime.now():%Y-%m-%dT%H:%M:%S}', 'ledger': len(read_jsonl(common.DECISIONS))}
    old = {k: last[k] for k in here} if all(k in last for k in here) else None
    if old and last['status'] != 'done' and old['ledger'] <= here['ledger']:
        return old, None
    return here, old


def run_book(a, chapters):
    folder = common.RUNS / f'book_{a.book}'.replace(' ', '_')
    folder.mkdir(parents=True, exist_ok=True)
    log = Log(folder / 'log.txt')
    start, earlier = begin(folder)
    had = good_calls(a.book, chapters), len(read_jsonl(common.DECISIONS))
    options = [*(['--rewrite'] if a.rewrite else []), *(['--jobs', str(a.jobs)] if a.jobs != 6 else []),
               *(['--model', a.model] if a.model != common.MODEL else [])]
    base = {'book': a.book, 'chapters': len(chapters), 'rewrite': a.rewrite, **start,
            'command': ' '.join(['python3', '.claude/pipeline/run_book.py', f'"{a.book}"', *options])}
    common.write_json(folder / 'result.json', {**base, 'status': 'running', 'why': ''})
    common.write_atomic(folder / 'report.md', f'# {a.book}\n\nStatus: running (or cut off without a word: see {log.path})\n')
    log(f'{a.book}, {len(chapters)} chapters' + (', every summary afresh' if a.rewrite else ''))
    stages, problems = {}, []

    def attempt(what, fn, default=()):
        try:
            return fn()
        except Exception as e:
            log.raw(traceback.format_exc())
            problems.append(f'{what}: {e!r}')
            return list(default)
    try:
        status, why = run_tools(a, chapters, folder, stages, log)
    except Exception as e:
        log.raw(traceback.format_exc())
        status, why = 'failed', f'run_book.py itself failed: {e!r}'
    kept = load(folder / 'kept.json')
    waits = attempt('what waits for the owner', lambda: waiting(a, chapters, attempt))
    if earlier and status == 'done' and (good_calls(a.book, chapters), len(read_jsonl(common.DECISIONS))) == had:
        log('there was nothing to do; the report keeps the counts of the run before')
        start = earlier
    nothing = {'applied': 0, 'denied': 0, 'declined': 0, 'commits': [], 'calls': 0, 'agent_minutes': 0, 'cost_usd': 0}
    tools = []
    for t in MODULES:
        state, _, finished, failed = stages.get(t, ('not started', '', [], {}))
        tools.append({'tool': t, 'status': state, 'finished': sorted(finished), 'failed': {str(n): failed[n] for n in sorted(failed)},
                      **(attempt(f'the counts of {t}', lambda: numbers(t, a.book, chapters, start)) or nothing)})
    result = {**base, **start, 'ended': f'{datetime.datetime.now():%Y-%m-%dT%H:%M:%S}', 'status': status, 'why': why, 'tools': tools,
              'waiting': [w for w in waits if w['id'] not in kept], 'kept': sum(w['id'] in kept for w in waits),
              'other_books': attempt('the passages filed into other books', lambda: other_books(a.book)), 'problems': problems}
    common.write_atomic(folder / 'report.md', render(result))
    common.write_json(folder / 'result.json', result)
    log(f'{status}{": " + why if why else ""}. {len(result["waiting"])} things wait for the owner; see {folder / "report.md"}')
    return 0 if status == 'done' else 1


def run_tools(a, chapters, folder, stages, log):
    """(status, why) of the whole; `stages` gets what stage() returns of each tool."""
    def run(tool):
        log(f'{tool} starts')
        args = [a.book, 'all', '--jobs', str(a.jobs), '--model', a.model, *(['--rewrite'] if a.rewrite and tool == 'write_summaries' else [])]
        status, why, finished, failed = stages[tool] = stage(tool, args, a, chapters, folder, log)
        log(f'{tool}: {status}, {len(finished)} of {len(chapters)} chapters finished' + (f'; {why}' if why else ''))
        for n, x in sorted(failed.items()):
            log(f'  {a.book} {n}: {"; ".join(x)}')
        return status == 'done'

    def left(tools):
        return [f'{t} in chapter {n} ({x})' for t in tools for n in chapters if not stopping
                and (x := work_left(t, a.book, n, a.model, a.jobs))]
    sweep(folder, log)  # of a run that was cut off
    for extra in range(EXTRA_ROUNDS + 1):
        for tool in CHECKS:
            if not run(tool):
                return stages[tool][:2]
        if not (more := left(CHECKS)):
            break
        log('what was changed gives the checks work again: ' + '; '.join(more)
            + ('; once more' if extra < EXTRA_ROUNDS else '; going on to the summaries all the same'))
    if not run('write_summaries'):
        return stages['write_summaries'][:2]
    if more := left(MODULES):  # commentaries that came in meanwhile, or checks that don't settle
        return 'failed', 'every tool ran, but there is work again: ' + '; '.join(more)
    return ('stopped', 'it was interrupted') if stopping else ('done', '')


def keep(a):
    """Record that the owner keeps some things of the report as they are, and take them out of it."""
    folder = common.RUNS / f'book_{a.book}'.replace(' ', '_')
    r, kept = load(folder / 'result.json'), read_json(folder / 'kept.json', {})
    waits = {w['id']: w for w in r.get('waiting', [])}
    if unknown := [x for x in a.keep if x not in waits and x not in kept]:
        raise ToolError(f'not in the report of {a.book}: {", ".join(unknown)}; nothing was recorded')
    new = {x: {'date': datetime.date.today().isoformat(), **waits[x]} for x in a.keep if x in waits}
    common.write_json(folder / 'kept.json', {**kept, **new})
    if new:
        r.update(waiting=[w for w in r['waiting'] if w['id'] not in new], kept=r['kept'] + len(new))
        common.write_atomic(folder / 'report.md', render(r))
        common.write_json(folder / 'result.json', r)
    print(f'{len(new)} kept as they are; {len(r.get("waiting", []))} still wait for the owner')
    return 0


def stop(*_):
    global stopping
    stopping = True


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('book')
    ap.add_argument('--rewrite', action='store_true', help='write published summaries afresh too')
    ap.add_argument('--dry-run', action='store_true', help='show the work and a rough cost, launch nothing')
    ap.add_argument('--jobs', type=int, default=6, help='agents at a time (default 6)')
    ap.add_argument('--model', default=common.MODEL)
    ap.add_argument('--keep', nargs='+', metavar='ID', help='things in the report that the owner keeps as they are: not listed again')
    a = ap.parse_args(argv)
    if a.jobs < 1 or a.book not in common.canonical_books():
        ap.error('--jobs must be 1 or more' if a.jobs < 1 else f'"{a.book}" is not a name in book_names.json')
    write_summaries.Chapter.afresh = a.rewrite
    try:
        chapters = common.chapter_list(a.book, 'all')
        if a.dry_run:
            return dry_run(a.book, chapters, a)
        if a.keep:
            with common.lock(f'book_{a.book}.lock'.replace(' ', '_'), wait=False):
                return keep(a)
    except (ToolError, ValueError) as e:
        print('ERROR: ' + (f'{a.book} is being run' if 'another run is working' in str(e) else str(e)), file=sys.stderr)
        return 2
    for s in common.STOP_SIGNALS:
        if signal.getsignal(s) != signal.SIG_IGN:  # ignored under nohup
            signal.signal(s, stop)
    awake = None
    if sys.platform == 'darwin' and shutil.which('caffeinate'):  # ends with this process, however that ends
        awake = subprocess.Popen(['caffeinate', '-i', '-w', str(os.getpid())], start_new_session=True,
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        with common.lock(f'book_{a.book}.lock'.replace(' ', '_'), wait=False):
            return run_book(a, chapters)
    except ToolError as e:
        busy = 'another run is working' in str(e)
        print(f'ERROR: {f"{a.book} is being run already" if busy else e}', file=sys.stderr)
        return 2 if busy else 1
    finally:
        if awake:
            awake.terminate()
            awake.wait()


if __name__ == '__main__':
    sys.exit(main())
