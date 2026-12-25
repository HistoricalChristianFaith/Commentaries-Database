#!/usr/bin/env python3
"""Find and fix misfiled commentaries, a chapter at a time (see README.md).

    python3 .claude/pipeline/check_filing.py "<Book>" <5 | 5-8 | all> [--jobs N] [--dry-run] [--no-apply] [--model M]

1. READ    one agent per verse reads every commentary whose filed range starts there and proposes fixes.
2. REVIEW  a fresh adversarial reviewer per proposal approves, edits or denies it; an edit goes to another one.
3. APPLY   this script applies the approved ones and makes one commit per chapter. It never pushes.

The same command resumes after a stop. Exit: 0 done, 1 something failed or was not applied, 2 usage or refusal,
3 plan usage limit, 130 interrupted.
"""
import collections
import datetime
import json
import sys
from pathlib import Path

import common
from common import (ToolError, bible, cv, find_once, finish, norm, parse_block, put, quote_hash, say, sha16, squeeze,
                    target_problems, which)

PACKET_CHARS = 300_000  # quote text per read job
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


def past_rulings(b):
    """Lines on what was decided before about a block's filing."""
    out = []
    for e in common.read_jsonl(OLD_DECISIONS) + common.read_jsonl(common.DECISIONS):
        file, status, action = e.get('file') or '', e.get('status'), e.get('action')
        if e.get('hash') != b['hash'] or common.nfc(file).split('/')[0] != b['father'] or action == 'flag':
            continue
        if e.get('tool'):
            old = ' (Made under a stricter rule on parallels, since dropped.)' if e['date'] <= '2026-12-24' else ''
            out.append(f'- {e["date"]}, {status}: {describe(e, Path(file).stem)}. The last reviewer: '
                       f'{e["reviews"][-1]["reason"]}{old}')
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


# ---------------------------------------------------------------- one chapter

class Chapter(common.Chapter):
    TOOL, HEADING, UNIT = 'check_filing', 'Filing check', 'verse'
    PROMPTS, REVIEW_SCHEMA = {'read': 'read', 'review': 'review'}, REVIEW_SCHEMA
    STILL_GOOD = ('c3ae7661ec154cd3',)  # until 2026-12-24; then the rule on parallels was loosened, for books to come

    def scan(self):
        """Every block whose filed range starts in this chapter, in verse order."""
        blocks = []
        for folder in common.father_folders():
            for f in sorted(folder.glob(f'{self.book} {self.number}_*.toml')):
                if common.nfc(folder.name) in common.PROTECTED_FOLDERS:
                    self.modern += len(common.read_blocks(f))
                    continue
                if problem := common.range_problem(f.stem):
                    raise ToolError(f'{f}: {problem}')
                blocks += common.read_file(folder, f)
        return sorted(blocks, key=lambda b: common.parse_range(b['stem'])[1:])  # stable: fathers stay in order

    def already_done(self):
        """As in the other tools; blocks that check_duplicates filed anew are known too, for its reviewers go by the same rules
        (not those it only left where they were)."""
        filed = {tuple(x) for e in common.read_jsonl(common.DECISIONS) if e.get('tool') == 'check_duplicates' for x in e.get('now', [])
                 if x not in [[b['file'], b['hash']] for b in e.get('blocks_were', [])]}
        blocks = self.blocks
        self.blocks = [b for b in blocks if (b['file'], b['hash']) not in filed]
        try:
            return super().already_done()
        finally:
            self.blocks = blocks

    def judged_earlier(self):
        """{'blocks': [[file, hash]], 'outcomes': [...]} of the runs under prompts that are STILL_GOOD. Those blocks are not read
        again beside a new one: the saved answers serve only the prompt they were given for."""
        saved, r = (common.read_json(self.dir / f, {}) for f in ('earlier.json', 'result.json'))
        parts = [saved] if saved.get('signature') in (self.signature(), *self.still_good()) else []
        if r.get('status') == 'done' and r.get('signature') in self.still_good():
            parts.append({'blocks': r['covered'], 'outcomes': r['outcomes']})
        return {k: [x for p in parts for x in p[k]] for k in ('blocks', 'outcomes')}

    def run(self, apply):
        if not self.already_done() and (old := self.judged_earlier())['blocks']:  # kept apart: result.json is overwritten
            common.write_json(self.dir / 'earlier.json', {'signature': self.signature(), **old})
        return super().run(apply)

    def read_jobs(self):
        """[(name, verse, blocks)]: a job per verse, more when its quotes pass PACKET_CHARS."""
        out, old = [], {tuple(x) for x in self.judged_earlier()['blocks']}
        if old:
            old |= {tuple(x) for e in common.read_jsonl(common.DECISIONS) if e.get('tool') == 'check_filing' for x in e.get('now', [])}
        blocks = [b for b in self.blocks if (b['file'], b['hash']) not in old]
        for v in sorted({common.parse_range(b['stem'])[1] for b in blocks}):
            parts, size = [[]], 0
            for b in blocks:
                if common.parse_range(b['stem'])[1] == v:
                    if parts[-1] and size + len(b['quote']) > PACKET_CHARS:
                        parts.append([])
                        size = 0
                    parts[-1].append(b)
                    size += len(b['quote'])
            out += [(f'read_{v[1]}' + (f'_part{i}' if len(parts) > 1 else ''), v, p) for i, p in enumerate(parts, 1)]
        return out

    def prepare(self):
        """self.related: for each block, this father's other filings of the same passage, in Bible order."""
        say(f'{self.name}: indexing the filings of {len({b["father"] for b in self.blocks})} fathers')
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

        def judge(k, answer, doubted):
            got = [x for x in answer.get('blocks', []) if x['id'].strip() == k]
            p, bad = None, [] if len(got) == 1 else ['answered more than once' if got else 'not answered']
            if not bad and got[0]['verdict'] == 'propose':
                p, bad = check_proposal(got[0], labels[k])
            if bad:
                return None, bad, ''
            beyond = [] if p or doubted else self.beyond(labels[k], got[0]['addresses'])
            return ({'block': labels[k]['id'], 'about': got[0]['about'], 'addresses': got[0]['addresses'], 'proposal': p}, [],
                    beyond and f'you said "ok", but your "addresses" has {", ".join(beyond)}, outside the filing: '
                    'propose, or leave it out of "addresses" if it is only cited')
        answers, cached = self.ask_parts(name, {'verse': cv(verse)}, self.prompts['read'], head, shown, lambda todo:
                                         f'## Commentaries: {len(todo)} ({", ".join(todo)})', READ_SCHEMA, judge)
        found = [(labels[k], a['proposal']) for k, a in sorted(answers.items()) if a['proposal']]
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

    def past_rulings(self, block):
        return past_rulings(block)

    def describe(self, p, block):
        return describe(p, block['stem'])

    def tell(self, who, block, p, reason):
        return f'{super().tell(who, block, p, reason)}\n  Evidence: "{p["evidence"]}"'

    def check_edit(self, a, block, current):
        p, bad = check_proposal(a, block)
        if p['action'] == 'refile' and p['targets'] == [block['stem']]:
            bad = ['your edit is the present filing: that is "deny"']
        if not bad and same_change(p, current):
            bad = ['your edit is the proposal as it stands: that is "approve"']
        return p, bad

    def already_there(self, block, p):
        """What this father has now in filings that overlap or touch each target of a proposal."""
        out = []
        targets = [*p['targets'], *(t for x in p['pieces'] for t in x['targets'])]
        for target in [t for t in dict.fromkeys(targets) if t != block['stem']]:
            out += [f'Target {target}:', *common.at_target(block['father'], target, block['quote'], [(block['stem'], block['raw'])])]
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

    # -------- the outcomes

    def applier(self, outcomes):
        return Apply(self, outcomes)

    def row(self, o):
        b, p = o['block'], o['proposal']
        row = {'tool': 'check_filing', 'date': datetime.date.today().isoformat(), 'book': self.book,
               'chapter': self.number, 'status': o['status'], 'father': b['father'], 'file': b['file'], 'hash': b['hash'],
               **p, 'first': o['first'], 'reviews': o['reviews'], 'notes': o['notes'], 'now': o.get('now', [])}
        return {'key': sha16(json.dumps([b['id'], {k: v for k, v in row.items() if k != 'date'}])), **row, 'which': which(b)}

    def report_head(self, o):
        return f'`{common.ROOT / o["file"]}`'

    def report_body(self, o):
        return [o['which'], describe(o, Path(o['file']).stem), f'why: {o["reason"]}', f'evidence: "{" ".join(o["evidence"].split())}"']

    def report_denied(self, o):
        return f'{o["father"]}: {describe(o, Path(o["file"]).stem)} ({o["which"]})'

    def tally(self):
        return f'{len(self.blocks)} blocks read; {self.modern} by modern authors left alone'

    def dry_run(self):
        jobs = self.read_jobs()
        for name, verse, blocks in jobs:
            print(f'{self.book} {cv(verse)}{name[len(f"read_{verse[1]}"):]}: {len(blocks)} blocks, '
                  f'{sum(len(b["quote"]) for b in blocks):,} characters')
        print(f'{self.name}: {len(self.blocks)} blocks, {sum(len(b["quote"]) for b in self.blocks):,} characters, '
              f'{len(jobs)} read jobs, then one review or more per proposal ({self.modern} blocks by modern authors left alone)')


# ---------------------------------------------------------------- apply

class Apply(common.Apply):
    def __init__(self, chapter, outcomes):
        super().__init__(chapter, outcomes)
        self.indexes = {}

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
        self.conserve(gone, coming, now)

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
        journal = self.journal(message, now, covered)
        if journal['files']:
            self.write(journal, put)
        finish(self.chapter, journal, self.commit)


def main(argv=None):
    return common.main(argv, __doc__, Chapter)


if __name__ == '__main__':
    sys.exit(main())
