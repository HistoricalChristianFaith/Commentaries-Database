#!/usr/bin/env python3
"""Find and fix misfiled commentaries, a chapter at a time (see README.md).

    python3 .claude/pipeline/check_filing.py "<Book>" <5 | 5-8 | all> [--jobs N] [--dry-run] [--no-apply] [--model M]

1. READ    one agent per verse reads every commentary whose filed range starts there and proposes fixes.
2. REVIEW  a fresh adversarial reviewer per proposal approves, edits or denies it; an edit goes to another one.
3. APPLY   this script applies the approved ones and makes one commit per chapter. It never pushes.

The same command resumes after a stop. Exit: 0 done, 1 something failed or was not applied, 2 usage or refusal,
3 plan usage limit, 130 interrupted.
"""
import argparse
import collections
import contextlib
import datetime
import fcntl
import json
import os
import re
import shutil
import signal
import sys
import tomllib
from pathlib import Path

import common
from common import JobFailed, Stopped, ToolError, UsageLimit, bible, norm, parse_block, quote_hash, say, sha16

MODEL = 'claude-opus-5-6'
READ_EFFORT = 'high'
REVIEW_EFFORT = 'high'
PACKET_CHARS = 300_000  # quote text per read job
ANSWER_ATTEMPTS = 3
MAX_REVIEWS = 4
STOP_SIGNALS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)
DECISIONS = common.HERE / 'decisions.jsonl'
OLD_DECISIONS = common.ROOT / '.claude/skills/verse-summary/decisions.jsonl'

STRINGS = {'type': 'array', 'items': {'type': 'string'}}
PROPOSAL_FIELDS = {
    'action': {'enum': ['refile', 'split', 'remove']},
    'targets': STRINGS,
    'pieces': {'type': 'array', 'items': {
        'type': 'object', 'additionalProperties': False, 'required': ['starts_with', 'targets'],
        'properties': {'starts_with': {'type': 'string'}, 'targets': STRINGS}}},
    'evidence': {'type': 'string'}}
READ_SCHEMA = {'type': 'object', 'additionalProperties': False, 'required': ['blocks'], 'properties': {
    'blocks': {'type': 'array', 'items': {
        'type': 'object', 'additionalProperties': False, 'required': ['id', 'about', 'addresses', 'verdict'],
        'properties': {'id': {'type': 'string'}, 'about': {'type': 'string'}, 'addresses': STRINGS,
                       'verdict': {'enum': ['ok', 'propose']}, 'reason': {'type': 'string'}, **PROPOSAL_FIELDS}}}}}
REVIEW_SCHEMA = {'type': 'object', 'additionalProperties': False, 'required': ['addresses', 'reason', 'decision'],
                 'properties': {'addresses': STRINGS, 'reason': {'type': 'string'},
                                'decision': {'enum': ['approve', 'edit', 'deny']}, **PROPOSAL_FIELDS}}


# ---------------------------------------------------------------- proposals

def squeeze(s):
    """For verbatim checks: no whitespace; quote marks, dashes and ellipses in one plain form."""
    s = re.sub('[\u2010-\u2015\u2212-]+', '-', s.replace('\u2026', '...'))
    return re.sub(r'\s+|\\(?=")', '', s.translate(str.maketrans('\u2018\u2019\u201c\u201d', '\'\'""')))


def find_once(text, phrase):
    """Where `phrase` stands in `text` (any whitespace between words); None unless exactly once."""
    marks = {"'": "['\u2018\u2019]", '\u2018': "['\u2018\u2019]", '\u2019': "['\u2018\u2019]",
             '"': '["\u201c\u201d]', '\u201c': '["\u201c\u201d]', '\u201d': '["\u201c\u201d]'}
    pattern = r'\s+'.join(''.join(marks.get(c, re.escape(c)) for c in w) for w in phrase.split())
    start = r'(?<!\w)' if re.match(r'\w', phrase.strip()) else ''
    hits = [m.start() for m in re.finditer(f'{start}(?={pattern})', text)] if pattern else []
    return hits[0] if len(hits) == 1 else None


def target_problems(targets):
    if not targets:
        return ['"targets" is empty']
    bad = [x for x in map(common.range_problem, targets) if x]
    if bad:
        return bad
    if len(set(targets)) < len(targets):
        return ['a target is listed twice']
    return [f'"{a}" and "{b}" overlap: that would file the passage twice'
            for i, a in enumerate(targets) for b in targets[i + 1:] if common.overlap(a, b)]


def check_proposal(a, block):
    """(the proposal in an answer, [what is wrong with it])."""
    p = {'action': a.get('action'), 'targets': [], 'pieces': [], 'reason': (a.get('reason') or '').strip(),
         'evidence': (a.get('evidence') or '').strip()}
    bad = []
    if not p['reason']:
        bad.append('"reason" is missing')
    if not p['evidence']:
        bad.append('"evidence" is missing')
    elif squeeze(p['evidence']).strip('.') not in squeeze(block['quote']):
        bad.append('"evidence" is not in the text: copy one unbroken run of words exactly')
    elif len(norm(p['evidence']).split()) < 4 and norm(p['evidence']) != norm(block['quote']):
        bad.append('"evidence" is too short: copy four words or more')
    if p['action'] == 'refile':
        p['targets'] = [common.tidy_range(t) for t in a.get('targets') or []]
        bad += target_problems(p['targets'])
        if p['targets'] == [block['stem']]:
            bad.append('the targets are the present filing alone, which changes nothing')
    elif p['action'] == 'split':
        p['pieces'] = [{'starts_with': x['starts_with'].strip(), 'targets': [common.tidy_range(t) for t in x['targets']]}
                       for x in a.get('pieces') or []]
        starts = [x['starts_with'] for x in p['pieces']]
        if len(starts) < 2 or starts[0] != '':
            bad.append('a split needs two or more pieces, the first with "starts_with": ""')
        else:
            at = [0] + [find_once(block['quote'], s) for s in starts[1:]]
            if None in at:
                bad.append('each later "starts_with" must occur exactly once in the text: '
                           + '; '.join(f'"{s}" does not' for s, i in zip(starts, at) if i is None))
            elif any(y <= x for x, y in zip(at, at[1:])):
                bad.append('the pieces are not in the order of the text')
        for x, y in zip(p['pieces'], p['pieces'][1:]):
            if sorted(x['targets']) == sorted(y['targets']):
                bad.append('two neighbouring pieces have the same targets: they are one piece')
        bad += [m for x in p['pieces'] for m in target_problems(x['targets'])]
    elif p['action'] != 'remove':
        bad.append('"action" must be refile, split or remove')
    return p, bad


def same_change(p, q):
    def change(x):
        return x['action'], sorted(x['targets']), [(squeeze(y['starts_with']), sorted(y['targets'])) for y in x['pieces']]
    return change(p) == change(q)


def split_quote(p, quote):
    at = [0] + [find_once(quote, x['starts_with']) for x in p['pieces'][1:]] + [len(quote)]
    return [quote[i:j].strip() for i, j in zip(at, at[1:])]


def describe(p, stem):
    if p['action'] == 'remove':
        return f'remove from {stem}'
    if p['action'] == 'split':
        return f'split {stem}: ' + '; '.join(
            (f'from "{x["starts_with"]}"' if x['starts_with'] else 'the beginning') + ' -> ' + ' + '.join(x['targets'])
            for x in p['pieces'])
    if stem in p['targets']:
        return f'keep {stem} and also file under ' + ' + '.join(t for t in p['targets'] if t != stem)
    return f'move {stem} -> ' + ' + '.join(p['targets'])


# ---------------------------------------------------------------- one chapter

@contextlib.contextmanager
def lock(name, wait):
    common.RUNS.mkdir(parents=True, exist_ok=True)
    with open(common.RUNS / name, 'w') as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            if not wait:
                raise ToolError('another run is working on this chapter')
            say('waiting for another run to finish applying')
            fcntl.flock(f, fcntl.LOCK_EX)
        yield


def cv(v):
    return f'{v[0]}:{v[1]}'


class Chapter:
    def __init__(self, book, number, claude, jobs):
        self.book, self.number, self.claude, self.jobs = book, number, claude, jobs
        self.name = f'{book} {number}'
        self.dir = common.RUNS / self.name.replace(' ', '_')
        self.prompts = {n: (common.HERE / f'prompts/{n}.md').read_text('utf-8') for n in ('read', 'review')}
        self.related, self.modern = {}, 0
        self.blocks = self.scan()

    def scan(self):
        """Every block whose filed range starts in this chapter, in verse order."""
        blocks = []
        for folder in common.father_folders():
            father = common.nfc(folder.name)
            for f in sorted(folder.glob(f'{self.book} {self.number}_*.toml')):
                texts = common.read_blocks(f)
                if father in common.PROTECTED_FOLDERS:
                    self.modern += len(texts)
                    continue
                if problem := common.range_problem(f.stem):
                    raise ToolError(f'{f}: {problem}')
                seen = collections.Counter()
                for i, t in enumerate(texts):
                    c = parse_block(t, f)
                    raw = t.rstrip()
                    seen[raw] += 1
                    file = f'{father}/{f.name}'
                    blocks.append({'id': sha16(f'{file}|{raw}|{seen[raw]}'), 'father': father, 'file': file,
                                   'index': i, 'count': len(texts), 'stem': f.stem, 'raw': raw, 'quote': c['quote'].strip(),
                                   'hash': quote_hash(c['quote']), 'url': c.get('source_url', ''),
                                   'title': c.get('source_title', '')})
        return sorted(blocks, key=lambda b: common.parse_range(b['stem'])[1:])  # stable: fathers stay in order

    def read_jobs(self):
        """[(name, verse, blocks)]: a job per verse, more when its quotes pass PACKET_CHARS."""
        out = []
        for v in sorted({common.parse_range(b['stem'])[1] for b in self.blocks}):
            parts, size = [[]], 0
            for b in self.blocks:
                if common.parse_range(b['stem'])[1] == v:
                    if parts[-1] and size + len(b['quote']) > PACKET_CHARS:
                        parts.append([])
                        size = 0
                    parts[-1].append(b)
                    size += len(b['quote'])
            out += [(f'read_{v[1]}' + (f'_part{i}' if len(parts) > 1 else ''), v, p) for i, p in enumerate(parts, 1)]
        return out

    def find_related(self):
        """self.related: for each block, this father's other filings of the same passage, in Bible order."""
        order = {b: i for i, b in enumerate(common.canonical_books())}
        for father in sorted({b['father'] for b in self.blocks}):
            mine = [(b['id'], common.ROOT / b['file'], b['index'], b['quote']) for b in self.blocks if b['father'] == father]
            for key, found in common.related(common.father_index(father), mine).items():
                rows = [(common.parse_range(f.stem), i, f.stem, rel) for f, i, rel in found if common.parse_range(f.stem)]
                rows.sort(key=lambda r: (order[r[0][0]], r[0][1:], r[1]))
                self.related[key] = [(stem, rel) for _, _, stem, rel in rows]

    def show_block(self, b, label):
        others = [f'- {stem}{" (this same file)" if stem == b["stem"] else ""}: {rel}' for stem, rel in self.related[b['id']]]
        return '\n'.join([
            f'### {label}', f'father: {b["father"]}', f'filed under: {b["stem"]}',
            f'source: {b["title"] or "(no title)"}',
            f'source file: {common.writings_path(b["url"]) or "(none)"}',
            'this father\'s other filings of this passage:' + ('' if others else ' (none)'), *others,
            '<<<', b['quote'], '>>>', ''])

    # -------- read

    def read(self, job):
        name, verse, blocks = job
        labels = {f'B{i:02}': b for i, b in enumerate(blocks, 1)}
        bib = bible(self.book)
        ends = [common.parse_range(b['stem'])[2] for b in blocks]
        verses = bib.around((self.number, min(v for c, v in bib.order if c == self.number)),
                            max([v for v in bib.order if v[0] == self.number] + ends), 3)
        kjv = '\n'.join(f'{"*" if v == verse else " "} {cv(v)} {bib.text[v]}' for v in verses)
        head = f'# PACKET: commentaries whose filing starts at {self.book} {cv(verse)}\n\n## KJV (* = your verse)\n{kjv}\n'
        shown = {k: self.show_block(b, k) for k, b in labels.items()}
        key = sha16('|'.join([self.claude.model, READ_EFFORT, self.prompts['read'], head, *shown.values()]))
        path = self.dir / f'{name}.json'
        saved = common.read_json(path, {})
        if saved.get('key') != key:
            saved = {'key': key, 'verse': cv(verse), 'answers': {}, 'problems': {}, 'doubted': {}}
        cached, failures = len(saved['answers']) == len(labels), collections.Counter()
        while todo := [k for k in labels if k not in saved['answers'] and failures[k] < ANSWER_ATTEMPTS]:
            again = ''.join(f'- {k}: {saved["problems"][k]}\n' for k in todo if k in saved['problems'])
            if again:
                again = f'\n## About an earlier answer for these blocks; answer them afresh\n{again}'
            answer = self.claude.ask(f'{self.name} {name}', f'{self.prompts["read"]}\n{head}{again}\n## Commentaries: '
                                     f'{len(todo)} ({", ".join(todo)})\n\n' + '\n'.join(shown[k] for k in todo),
                                     READ_SCHEMA, READ_EFFORT)
            for k in todo:
                got = [x for x in answer.get('blocks', []) if x['id'].strip() == k]
                p, bad = None, [] if len(got) == 1 else ['answered more than once' if got else 'not answered']
                if not bad and got[0]['verdict'] == 'propose':
                    p, bad = check_proposal(got[0], labels[k])
                if bad:
                    failures[k] += 1
                    saved['problems'][k] = '; '.join(bad)
                    if failures[k] == ANSWER_ATTEMPTS and k in saved['doubted']:
                        saved['answers'][k] = saved['doubted'][k]
                    continue
                result = {'block': labels[k]['id'], 'about': got[0]['about'], 'addresses': got[0]['addresses'], 'proposal': p}
                beyond = [] if p or k in saved['doubted'] else self.beyond(labels[k], got[0]['addresses'])
                if beyond:  # asked once more, which is no failure: a second "ok" stands
                    saved['doubted'][k] = result
                    saved['problems'][k] = (f'you said "ok", but your "addresses" has {", ".join(beyond)}, outside the filing: '
                                            'propose, or leave it out of "addresses" if it is only cited')
                else:
                    saved['answers'][k] = result
            common.write_json(path, saved)
        if missing := [k for k in labels if k not in saved['answers']]:
            raise JobFailed('no valid answer for ' + '; '.join(f'{k}: {saved["problems"][k]}' for k in missing))
        found = [(labels[k], a['proposal']) for k, a in sorted(saved['answers'].items()) if a['proposal']]
        say(f'{self.name}: {name} done: {len(blocks)} blocks, {len(found)} proposals' + (' (saved)' if cached else ''))
        return found

    def beyond(self, b, addresses):
        """The addresses in this book that go more than a verse past the block's filing, and that no other filing
        of the same passage covers (one that only shares words with it may be another text quoting the same verse)."""
        _, a, z = common.parse_range(b['stem'])
        near = bible(self.book).around(a, z, 1)
        spans = [(near[0], near[-1])] + [common.parse_range(s)[1:] for s, rel in self.related[b['id']]
                                         if s.startswith(self.book + ' ') and not rel.startswith('shares')]
        out = []
        for x in addresses:
            pr = common.parse_range(common.tidy_range(x))
            if pr and pr[0] == self.book and not any(lo <= pr[1] and pr[2] <= hi for lo, hi in spans):
                out.append(x)
        return out

    # -------- review

    def past_rulings(self, b):
        out = []
        for e in common.read_jsonl(OLD_DECISIONS) + common.read_jsonl(DECISIONS):
            file, status, action = e.get('file') or '', e.get('status'), e.get('action')
            if e.get('hash') != b['hash'] or common.nfc(file).split('/')[0] != b['father'] or action == 'flag':
                continue
            if e.get('tool'):
                out.append(f'- {e["date"]}, {status}: {describe(e, Path(file).stem)}. The last reviewer: '
                           f'{e["reviews"][-1]["reason"]}')
                continue
            # The verse-summary skill's rows keep only the proposer's reason, not the reviewer's.
            if status == 'edited':
                was, now = (' '.join(e.get(k, '?').split('|')[::3]) for k in ('signature', 'now'))
                out.append(f'- {e.get("date", "?")}: a reviewer changed the proposal "{was}" to "{now}"')
            elif action:
                what = f'{action} {Path(file).stem}' + (f' -> {" + ".join(e["targets"])}' if e.get('targets') else '')
                rejected = ', which the reviewer rejected' if status == 'rejected' else ''
                out.append(f'- {e.get("date", "?")}, {status}: {what} (the proposer\'s argument{rejected}: {e.get("reason", "")})'
                           + (f' Note: {e["note"]}' if e.get('note') else ''))
        return out

    def review(self, item):
        """Send one proposal to fresh reviewers until one approves or denies it: its outcome."""
        block, first = item
        path = self.dir / f'review_{block["id"]}.json'
        saved = common.read_json(path, {'rounds': []})['rounds']
        current, rounds = first, []
        history = [f'- The reader proposed: {describe(first, block["stem"])}\n  Reason: {first["reason"]}\n'
                   f'  Evidence: "{first["evidence"]}"']
        name = f'{self.name} review {block["father"]}, {block["stem"]}'
        while True:
            shown = self.review_packet(block, current, history, [first] + [r['proposal'] for r in rounds])
            key = sha16('|'.join([self.claude.model, REVIEW_EFFORT, self.prompts['review'], shown]))
            n = len(rounds)
            if n < len(saved) and saved[n]['key'] == key:
                r = saved[n]
            else:
                r = {'key': key, **self.one_review(name, block, current, shown)}
            rounds.append(r)
            if r is not (saved[n] if n < len(saved) else None):
                saved = list(rounds)
                common.write_json(path, {'file': block['file'], 'first': first, 'rounds': rounds})
            if r['decision'] != 'edit':
                status = {'approve': 'approved', 'deny': 'denied'}[r['decision']]
                break
            current = r['proposal']
            history.append(f'- Reviewer {n + 1} changed it to: {describe(current, block["stem"])}\n'
                           f'  Reason: {r["reason"]}\n  Evidence: "{current["evidence"]}"')
            if len(rounds) == MAX_REVIEWS:
                status = 'unresolved'
                break
        say(f'{name}: {status} after {len(rounds)} review(s)')
        return {'block': block, 'proposal': current, 'status': status, 'first': first,
                'reviews': [{k: r[k] for k in ('decision', 'reason', 'proposal')} for r in rounds], 'notes': []}

    def already_there(self, block, p):
        """What this father has now in filings that overlap or touch each target of a proposal."""
        out = []
        targets = [*p['targets'], *(t for x in p['pieces'] for t in x['targets'])]
        for target in [t for t in dict.fromkeys(targets) if t != block['stem']]:
            out.append(f'Target {target}:')
            book, a, z = common.parse_range(target)
            near = bible(book).around(a, z, 1)
            files = [(pr[1:], f) for f in (common.ROOT / block['father']).glob(f'{book} *.toml')
                     if (pr := common.parse_range(f.stem)) and pr[1] <= near[-1] and near[0] <= pr[2]]
            rows = []
            for _, f in sorted(files):
                own = f.stem == block['stem']
                for raw in common.split_blocks(common.read_text(f))[1]:
                    if own and raw.rstrip() == block['raw']:
                        own = False  # the block itself
                        continue
                    c = parse_block(raw, f)
                    text, rel = c['quote'].strip(), common.relation(block['quote'], c['quote'].strip())
                    if rel and rel[0] == 'the same text':
                        shown = ''
                    else:
                        start, end = (max(0, rel[1] - 200), min(rel[2] + 200, rel[1] + 3000)) if rel else (0, 400)
                        shown = (': "' + '[...] ' * (start > 0) + ' '.join(text[start:end].split())
                                 + ' [...]' * (end < len(text)) + '"')
                    rows.append(f'- {f.stem} ({c.get("source_title") or "no title"}), '
                                f'{rel[0] if rel else "another text"}{shown}')
            out += rows or ['- nothing']
        return out or ['(no new targets)']

    def review_packet(self, block, current, history, proposals):
        stems = {block['stem']}.union(*[[*p['targets'], *(t for x in p['pieces'] for t in x['targets'])]
                                        for p in proposals if p])
        kjv = []
        spans = collections.defaultdict(set)
        for book, a, b in map(common.parse_range, stems):
            spans[book].update(bible(book).around(a, b, 3))
        for book in sorted(spans, key=lambda x: (x != self.book, x)):
            kjv += [f'{book} {cv(v)} {bible(book).text[v]}' for v in sorted(spans[book])]
        return '\n'.join(['# PACKET', '', '## The proposal to judge', describe(current, block['stem']),
                          f'Reason: {current["reason"]}', f'Evidence: "{current["evidence"]}"', '',
                          '## History, oldest first', *history, '',
                          '## KJV around the filings named', *kjv, '',
                          '## What this father already has at or beside each new target', *self.already_there(block, current), '',
                          '## The commentary', self.show_block(block, 'the block')])

    def one_review(self, name, block, current, shown):
        rulings = self.past_rulings(block)  # not in the key: recording this chapter's outcomes must not undo its reviews
        prompt = f'{self.prompts["review"]}\n{shown}\n## Past rulings on this block\n' + ('\n'.join(rulings) or '(none)')
        problem = ''
        for _ in range(ANSWER_ATTEMPTS):
            a = self.claude.ask(name, prompt + problem, REVIEW_SCHEMA, REVIEW_EFFORT)
            p, bad = None, [] if a['reason'].strip() else ['"reason" is missing']
            if a['decision'] == 'edit':
                p, bad = check_proposal(a, block)
                if p['action'] == 'refile' and p['targets'] == [block['stem']]:
                    bad = ['your edit is the present filing: that is "deny"']
                if not bad and same_change(p, current):
                    bad = ['your edit is the proposal as it stands: that is "approve"']
            if not bad:
                return {'decision': a['decision'], 'reason': a['reason'].strip(), 'proposal': p}
            problem = '\n\n## An earlier answer was not usable; judge it afresh\n- ' + '\n- '.join(bad)
        raise JobFailed('no valid review: ' + '; '.join(bad))

    # -------- the whole chapter

    def signature(self):
        return sha16('|'.join([self.claude.model, READ_EFFORT, REVIEW_EFFORT, *self.prompts.values()]))

    def already_done(self):
        """Every block here was judged by a finished run (or put here by an applied proposal)."""
        r = common.read_json(self.dir / 'result.json', {})
        if r.get('status') != 'done' or r.get('signature') != self.signature():
            return False
        known = {tuple(x) for x in r['covered']}
        known |= {tuple(x) for e in common.read_jsonl(DECISIONS) for x in e.get('now', [])}
        return all((b['file'], b['hash']) in known for b in self.blocks)

    def run(self, apply):
        """Exit code of the chapter."""
        self.claude.log = self.dir / 'jobs.jsonl'
        if self.already_done():
            say(f'{self.name}: already done; see {self.dir / "report.md"}')
            return 0
        jobs = self.read_jobs()
        say(f'{self.name}: {len(self.blocks)} blocks, {len(jobs)} read jobs')
        say(f'{self.name}: indexing the filings of {len({b["father"] for b in self.blocks})} fathers')
        self.find_related()
        got = self.claude.each(self.read, jobs, self.jobs)
        if code := self.stopped([f'{self.name} {j[0]}' for j in jobs], got):
            return code
        items = [x for found in got for x in found]
        say(f'{self.name}: every verse read; {len(items)} proposals to review')
        outcomes = self.claude.each(self.review, items, self.jobs)
        if code := self.stopped([f'review of {b["file"]}' for b, _ in items], outcomes):
            return code
        if not apply:
            errors = []
            try:
                Apply(self, outcomes).settle()
            except (ToolError, OSError) as e:
                errors = [f'would not apply: {e}']
            for o in outcomes:
                if o['status'] == 'approved':
                    o['notes'] = []
            self.write_result('reviewed', outcomes, errors)
            say(f'{self.name}: reviewed, not applied (--no-apply); see {self.dir / "report.md"}')
            return 0
        try:
            work = Apply(self, outcomes)
            with lock('apply.lock', wait=True):
                work.run()
        except (ToolError, OSError) as e:
            if work.commit:
                say(f'{self.name}: APPLIED (commit {work.commit}), but recording it failed: {e}. '
                    'Run the same command to finish the record.')
                with contextlib.suppress(ToolError, OSError):
                    self.write_result('applied, but not recorded', outcomes, [str(e)], commit=work.commit)
                return 1
            for o in outcomes:
                if o['status'] == 'applied':  # planned, but not carried out
                    o.update(status='approved', now=[], notes=[])
            self.write_result('not applied', outcomes, [str(e)])
            say(f'{self.name}: NOT APPLIED: {e}')
            return 1
        say(f'{self.name}: done; see {self.dir / "report.md"}')
        return 0

    def stopped(self, names, results):
        if self.claude.stop.is_set():
            self.write_result('usage limit', [], [f'resets {self.claude.limit or "(time not given)"}'])
            return 3
        errors = [f'{n}: {r}' for n, r in zip(names, results) if isinstance(r, Exception)]
        for e in errors:
            say(f'FAILED {e}')
        if errors:
            self.write_result('failed', [r for r in results if isinstance(r, dict)], errors)
            return 1
        return 0

    def write_result(self, status, outcomes, errors=(), commit=None, covered=()):
        result = {'book': self.book, 'chapter': self.number, 'status': status, 'commit': commit,
                  'signature': self.signature(), 'blocks': len(self.blocks), 'errors': list(errors),
                  'counts': dict(collections.Counter(o['status'] for o in outcomes)),
                  'outcomes': [decision_row(self, o) for o in outcomes], 'covered': list(covered)}
        common.write_atomic(self.dir / 'report.md', report(self, result))
        common.write_json(self.dir / 'result.json', result)


def decision_row(chapter, o):
    b, p = o['block'], o['proposal']
    row = {'tool': 'check_filing', 'date': datetime.date.today().isoformat(), 'book': chapter.book,
           'chapter': chapter.number, 'status': o['status'], 'father': b['father'], 'file': b['file'], 'hash': b['hash'],
           **p, 'first': o['first'], 'reviews': o['reviews'], 'notes': o['notes'], 'now': o.get('now', [])}
    return {'key': sha16(json.dumps([b['id'], {k: v for k, v in row.items() if k != 'date'}])), **row, 'which': which(b)}


def which(b):
    """Which commentary of its file a block is (when read), by place and opening words."""
    words = b['quote'].split()
    place = f'commentary {b["index"] + 1} of {b["count"]}, ' if b.get('count', 1) > 1 else ''
    return f'{place}"{" ".join(words[:10])}{" ..." if len(words) > 10 else ""}"'


def report(chapter, r):
    rows = r['outcomes']
    out = [f'# Filing check: {chapter.name}', '', f'Status: {r["status"]}' + (f', commit {r["commit"]}' if r['commit'] else '')]
    out += [f'- {e}' for e in r['errors']]

    def section(title, statuses, full=True):
        chosen = [o for o in rows if o['status'] in statuses]
        if not chosen:
            return
        out.extend(['', f'## {title} ({len(chosen)})', ''])
        for o in chosen:
            path = common.ROOT / o['file']
            what, last = describe(o, Path(o['file']).stem), o['reviews'][-1]
            if not full:
                out.append(f'- {o["father"]}: {what} ({o["which"]}). Denied: {" ".join(last["reason"].split())}')
                continue
            out.append(f'- `{path}`' + (f' ({o["status"]})' if len(statuses) > 1 else ''))
            out.append(f'  - {o["which"]}\n  - {what}\n  - why: {o["reason"]}\n  - evidence: "{" ".join(o["evidence"].split())}"')
            out.extend(f'  - review {i}: {x["decision"]}: {x["reason"]}' for i, x in enumerate(o['reviews'], 1))
            out.extend(f'  - note: {n}' for n in o['notes'])
    section('Applied', ['applied'])
    section('Approved, not yet applied', ['approved'])
    section('For the owner: left as they are', ['unresolved', 'needs owner', 'stale'])
    section('Denied', ['denied'], full=False)
    log = common.read_jsonl(chapter.dir / 'jobs.jsonl')
    seconds = sum(x['seconds'] for x in log)
    out += ['', '## Stats', '', f'- {len(chapter.blocks)} blocks read; {chapter.modern} by modern authors left alone',
            f'- {len(log)} agent calls (failed or repeated ones included), {seconds / 60:.0f} agent-minutes',
            f'- tokens: {sum(x["input_tokens"] + x["cache_tokens"] for x in log):,} in, '
            f'{sum(x["output_tokens"] for x in log):,} out; reported cost ${sum(x["cost_usd"] or 0 for x in log):.2f} '
            '(list price; the plan is what pays)']
    return '\n'.join(out) + '\n'


# ---------------------------------------------------------------- apply

class Apply:
    """Applies a chapter's approved proposals: worked out and checked in memory first, then written and committed."""

    def __init__(self, chapter, outcomes):
        self.chapter, self.outcomes = chapter, outcomes
        self.before = {}  # file -> its text on disk ('' = none)
        self.indexes = {}
        self.commit = None

    def disk(self, file):
        if file not in self.before:
            self.before[file] = common.read_text(common.ROOT / file)
        return self.before[file]

    def arrivals(self, o):
        """[(file, block text, quote)] that a proposal files anew."""
        b, p = o['block'], o['proposal']
        if p['action'] == 'split':
            return [(f'{b["father"]}/{t}.toml', common.replace_quote(b['raw'], q), q)
                    for x, q in zip(p['pieces'], split_quote(p, b['quote'])) for t in x['targets']]
        return [(f'{b["father"]}/{t}.toml', b['raw'], b['quote']) for t in p['targets'] if t != b['stem']]

    @staticmethod
    def leaves(o):
        return o['proposal']['action'] != 'refile' or o['block']['stem'] not in o['proposal']['targets']

    def build(self, chosen):
        """{file: new text} after every cut, then every append; notes go on the outcomes."""
        now = {}
        for o in chosen:
            o['notes'] = []
            file = o['block']['file']
            now.setdefault(file, self.disk(file))
            if self.leaves(o):
                now[file] = common.cut_block(now[file], o['block']['raw'])
        for o in chosen:
            for file, raw, quote in self.arrivals(o):
                text = now.setdefault(file, self.disk(file))
                same = [c for c in map(parse_block, common.split_blocks(text)[1]) if norm(c['quote']) == norm(quote)]
                author = parse_block(raw).get('append_to_author_name', '')
                if any((c.get('source_url') or not o['block']['url']) and c.get('append_to_author_name', '') == author
                       for c in same):
                    o['notes'].append(f'{file} already had this passage: not added again')
                    continue
                if same:
                    o['notes'].append(f'{file} already had this passage, but unsourced or with another author name; it is now there twice '
                                      '(for the duplicate checker)')
                now[file] = common.append_block(text, raw)
        return {f: text if common.split_blocks(text)[1] else '' for f, text in now.items()}

    def holders(self, father, quote, now):
        """Every file of a father that has the passage once `now` is written."""
        if father not in self.indexes:
            self.indexes[father] = common.father_index(father)
        found = {f'{father}/{f.name}' for f in common.filings_of(self.indexes[father], quote)} - set(now)
        return sorted(found | {f for f, text in now.items() if f.startswith(father + '/') and any(
            norm(parse_block(b)['quote']) == norm(quote) for b in common.split_blocks(text)[1])})

    def check(self, chosen, now):
        """Conservation, from the proposals alone: nothing lost, nothing added, nothing else changed."""
        gone, coming = collections.Counter(), collections.defaultdict(list)
        for o in chosen:
            if self.leaves(o):
                gone[o['block']['file'], o['block']['raw']] += 1
            for file, _, quote in self.arrivals(o):
                fields = {k: v for k, v in parse_block(o['block']['raw']).items() if k != 'quote'}
                coming[file].append((norm(quote), fields))
        for file, text in now.items():
            if text.strip():
                whole = tomllib.loads(text)
            pre0, old = common.split_blocks(self.disk(file))
            pre1, new = common.split_blocks(text)
            if text.strip() and len(whole['commentary']) != len(new):
                raise ToolError(f'check failed: {file} does not parse into its blocks')
            stay = collections.Counter(b.rstrip() for b in old)
            stay.subtract({raw: n for (f, raw), n in gone.items() if f == file})
            have = collections.Counter(b.rstrip() for b in new)
            if min(stay.values(), default=0) < 0 or any(have[b] < n for b, n in stay.items()):
                raise ToolError(f'check failed: a block of {file} would be lost')
            if new and pre0.strip() != pre1.strip():
                raise ToolError(f'check failed: the head of {file} would change')
            have.subtract(stay)
            for raw in have.elements():
                c = parse_block(raw)
                if (norm(c.pop('quote')), c) not in coming[file]:
                    raise ToolError(f'check failed: {file} would gain a block nobody proposed')
            texts = {norm(parse_block(b)['quote']) for b in new}
            if any(q not in texts for q, _ in coming[file]):
                raise ToolError(f'check failed: a passage did not reach {file}')

    def settle(self):
        """(the approved outcomes that can be applied, {file: new text}); the others become stale or the owner's."""
        chosen = [o for o in self.outcomes if o['status'] == 'approved']
        room = collections.Counter()
        for o in list(chosen):
            b = o['block']
            room[b['file'], b['raw']] += 1
            there = [x.rstrip() for x in common.split_blocks(self.disk(b['file']))[1]].count(b['raw'])
            if there < room[b['file'], b['raw']]:
                o['status'] = 'stale'
                o['notes'] = ['the block changed or went away after it was read: nothing was done']
                chosen.remove(o)
        while True:
            now = self.build(chosen)
            # A removal needs the passage to stay under another filing. One at a time: of two copies, one can go.
            alone = next((o for o in chosen if o['proposal']['action'] == 'remove' and not set(self.holders(
                o['block']['father'], o['block']['quote'], now)) - {o['block']['file']}), None)
            if not alone:
                return chosen, now
            alone['status'] = 'needs owner'
            alone['notes'] = ['approved, but the only copy: not applied, your decision']
            chosen.remove(alone)

    def run(self):
        chosen, now = self.settle()
        self.check(chosen, now)
        for o in chosen:
            o['status'] = 'applied'
            o['now'] = []
            for file, _, quote in self.arrivals(o):
                o['now'] += [[file, quote_hash(parse_block(b)['quote'])] for b in common.split_blocks(now[file])[1]
                             if norm(parse_block(b)['quote']) == norm(quote)]
                twice = [f for f in self.holders(o['block']['father'], quote, now)
                         if f != file and common.overlap(Path(f).stem, Path(file).stem)]
                if twice:
                    o['notes'].append(f'{file}: the same passage is also in the overlapping {", ".join(twice)} '
                                      '(for the duplicate checker)')
                for raw in common.split_blocks(now[file])[1]:
                    rel = common.relation(quote, parse_block(raw)['quote'])
                    if rel and rel[0] != 'the same text':
                        o['notes'].append(f'{file} also has another block there: {rel[0]} (for the duplicate checker)')
        n = collections.Counter(o['proposal']['action'] for o in chosen)
        message = (f'check filing {self.chapter.name.lower()}: refile {n["refile"]}, split {n["split"]}, '
                   f'remove {n["remove"]} (each approved by its own reviewer)')
        covered = [[b['file'], b['hash']] for b in self.chapter.blocks
                   if not any(o['status'] == 'stale' and o['block'] is b for o in self.outcomes)]
        files = {f: [self.disk(f), text if text.strip() else ''] for f, text in now.items() if text != self.disk(f)}
        journal = {'message': message, 'files': files, 'outcomes': self.outcomes, 'covered': covered}
        if files:
            self.write(journal)
        finish(self.chapter, journal, self.commit)

    def write(self, journal):
        files = journal['files']
        if staged := common.git('diff', '--cached', '--name-only').splitlines():
            raise ToolError('the git index has staged changes (commit or unstage them, then rerun): '
                            + ', '.join(staged[:5]))
        dirty = {p.split('/')[0] for p in common.git_changes()} & {f.split('/')[0] for f in files}
        if dirty:
            raise ToolError('uncommitted changes (another session at work?) in: ' + ', '.join(sorted(dirty)))
        if changed := [f for f, (before, _) in files.items() if common.read_text(common.ROOT / f) != before]:
            raise ToolError(f'{changed[0]} changed while applying')
        journal['head'] = common.git('rev-parse', 'HEAD').strip()
        old = {s: signal.signal(s, signal.SIG_IGN) for s in STOP_SIGNALS}  # a few seconds
        try:
            common.write_json(self.chapter.dir / 'journal.json', journal)
            try:
                for f, (_, after) in files.items():
                    put(f, after)
                for f, (_, after) in files.items():
                    if common.read_text(common.ROOT / f) != after:
                        raise ToolError(f'{f} was not written as planned')
                paths = '\0'.join(files)
                common.git('add', '-A', '--pathspec-from-file=-', '--pathspec-file-nul', stdin=paths)
                common.git('commit', '-q', '-m', journal['message'], '--pathspec-from-file=-', '--pathspec-file-nul',
                           stdin=paths)
                self.commit = 'HEAD'
            except BaseException:
                self.commit = committed(journal)
                if not self.commit:
                    put_back(self.chapter, journal)
                    raise
            self.commit = committed(journal) or self.commit
        finally:
            for s, handler in old.items():
                signal.signal(s, handler)


def put(file, text):
    path = common.ROOT / file
    if text:
        common.write_atomic(path, text)
    elif path.is_file():
        path.unlink()


def committed(journal):
    """The commit that holds a journal's changes (this tool's, or someone else's that took them along), or None."""
    since = f'{journal["head"]}..HEAD'
    for line in common.git('log', '--format=%H%x09%s', since).splitlines():
        if line.split('\t', 1)[1] == journal['message']:
            return line.split('\t')[0]
    if all(common.in_head(f, after) for f, (_, after) in journal['files'].items()):
        return common.git('log', '-1', '--format=%H', since, '--', *journal['files']).strip() or None
    return None


def put_back(chapter, journal):
    """Undo a half-made apply; refuses if someone else has changed one of its files since."""
    texts = {f: common.read_text(common.ROOT / f) for f in journal['files']}
    foreign = [f for f, t in texts.items() if t not in journal['files'][f]]
    for f, (before, after) in journal['files'].items():
        if texts[f] == after != before:
            put(f, before)
    common.git('reset', '-q', '--pathspec-from-file=-', '--pathspec-file-nul', stdin='\0'.join(journal['files']))
    if foreign:
        raise ToolError(f'an apply was undone except in {", ".join(foreign)}, changed since by someone else: settle '
                        f'by hand, then delete {chapter.dir / "journal.json"} (it has the earlier texts)')
    (chapter.dir / 'journal.json').unlink()


def finish(chapter, journal, commit):
    """Record a finished chapter; safe to repeat."""
    outcomes = journal['outcomes']
    known = {e.get('key') for e in common.read_jsonl(DECISIONS)}
    rows = [{**decision_row(chapter, o), 'commit': commit} for o in outcomes]
    text = common.read_text(DECISIONS)
    new = ''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in rows if r['key'] not in known)
    if new:
        with open(DECISIONS, 'a', encoding='utf-8') as f:
            f.write(('' if not text or text.endswith('\n') else '\n') + new)
    chapter.write_result('done', outcomes, commit=commit, covered=journal['covered'])
    (chapter.dir / 'journal.json').unlink(missing_ok=True)
    say(f'{chapter.name}: ' + (', '.join(f'{n} {s}' for s, n in sorted(collections.Counter(
        o['status'] for o in outcomes).items())) or 'no proposals') + (f'; commit {commit[:10]}' if commit else ''))


def recover(chapter):
    """Settle an apply that a crash cut off: finished if its commit was made, else undone (the run then redoes it)."""
    journal = common.read_json(chapter.dir / 'journal.json')
    if not journal:
        return
    if commit := committed(journal):
        say(f'{chapter.name}: the last run was cut off, but its changes are in commit {commit[:10]}; recording that')
        finish(chapter, journal, commit)
    else:
        say(f'{chapter.name}: the last run was cut off while applying; undoing that')
        put_back(chapter, journal)
        chapter.blocks = chapter.scan()


# ---------------------------------------------------------------- command line

def chapter_list(book, text):
    have = bible(book).chapters()
    if text == 'all':
        return have
    m = re.fullmatch(r'(\d+)(?:-(\d+))?', text)
    want = list(range(int(m[1]), int(m[2] or m[1]) + 1)) if m else []
    if not want or not set(want) <= set(have):
        raise ToolError(f'{book} has chapters {have[0]}-{have[-1]}: give one, a range like 5-8, or all')
    return want


def dry_run(chapter):
    jobs = chapter.read_jobs()
    for name, verse, blocks in jobs:
        print(f'{chapter.book} {cv(verse)}{name[len(f"read_{verse[1]}"):]}: {len(blocks)} blocks, '
              f'{sum(len(b["quote"]) for b in blocks):,} characters')
    print(f'{chapter.name}: {len(chapter.blocks)} blocks, {sum(len(b["quote"]) for b in chapter.blocks):,} characters, '
          f'{len(jobs)} read jobs, then one review or more per proposal ({chapter.modern} blocks by modern authors left alone)')


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('book')
    ap.add_argument('chapters', help='5, 5-8 or all')
    ap.add_argument('--jobs', type=int, default=6, help='agents at a time (default 6)')
    ap.add_argument('--dry-run', action='store_true', help='show the work, launch nothing')
    ap.add_argument('--no-apply', action='store_true', help='stop after the reviews; a later run without it applies')
    ap.add_argument('--model', default=MODEL)
    a = ap.parse_args(argv)
    billing = [v for v in common.BILLING_VARS if os.environ.get(v)]
    if a.jobs < 1 or a.book not in common.canonical_books():
        ap.error('--jobs must be 1 or more' if a.jobs < 1 else f'"{a.book}" is not a name in book_names.json')
    if not a.dry_run and billing:
        ap.error(f'{", ".join(billing)} is set, so the agents would not run on the plan: unset it')
    if not a.dry_run and not shutil.which('claude'):
        ap.error('no `claude` on the PATH')

    def interrupt(*_):
        for s in STOP_SIGNALS:  # one is enough: let the clean-up finish
            signal.signal(s, signal.SIG_IGN)
        raise KeyboardInterrupt
    for s in STOP_SIGNALS:
        if signal.getsignal(s) != signal.SIG_IGN:  # ignored under nohup
            signal.signal(s, interrupt)
    claude, code = common.Claude(a.model), 0
    try:
        chapters = chapter_list(a.book, a.chapters)
        for n in chapters:
            if a.dry_run:
                dry_run(Chapter(a.book, n, claude, a.jobs))
                continue
            claude = common.Claude(a.model)
            with lock(f'{a.book}_{n}.lock'.replace(' ', '_'), wait=False):
                try:
                    chapter = Chapter(a.book, n, claude, a.jobs)
                    chapter.dir.mkdir(parents=True, exist_ok=True)
                    with lock('apply.lock', wait=True):
                        recover(chapter)
                    result = chapter.run(not a.no_apply)
                except (ToolError, OSError) as e:
                    say(f'{a.book} {n}: FAILED: {e}')
                    result = 1
            if result == 3:
                say(f'plan usage limit reached; resets {claude.limit or "(time not given)"}. '
                    'Everything finished is kept: run the same command again then.')
                return 3
            code = max(code, result)
    except ToolError as e:
        print(f'ERROR: {e}', file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        claude.kill()
        say('stopped; run the same command to go on from here')
        return 130
    return code


if __name__ == '__main__':
    sys.exit(main())
