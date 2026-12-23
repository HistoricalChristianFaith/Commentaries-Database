#!/usr/bin/env python3
"""Write the summary shown above a verse's commentaries, a chapter at a time (see README.md).

    python3 .claude/pipeline/write_summaries.py "<Book>" <5 | 5-8 | all> [--verses 5,7-9] [--jobs N] [--dry-run]
                                                [--no-apply] [--rewrite] [--model M]
    python3 .claude/pipeline/write_summaries.py --import-declines <file>    # once: the verse-summary skill's declines

1. WRITE    one agent per verse (or run of verses with the same commentaries) reads them all and writes, revises or
            declines a summary; then it is shown each of its quotations where it stands, and checks what it means.
2. REVIEW   a fresh adversarial reviewer approves it, or edits it, and an edited text goes to another one.
            Two must approve the same text where 13 or more commentaries count.
3. PUBLISH  this script writes the approved ones to Summary/ and makes one commit per chapter. It never pushes.

The same command resumes after a stop. Exit: 0 done, 1 something failed or was not published, 2 usage or refusal,
3 plan usage limit, 130 interrupted.
"""
import collections
import datetime
import functools
import json
import re
import sys
import tomllib
from pathlib import Path

import common
from common import JobFailed, ToolError, bible, cv, finish, norm, parse_block, parse_range, put, say, sha16

NEW_BLOCKS, NEW_BLOCKS_CHARS, NEW_CHARS = 3, 1000, 3000  # a new summary: 3+ blocks with 1,000+ characters, or 3,000+
KEEP_BLOCKS, KEEP_CHARS = 2, 1000                        # one that exists stays with 2+ blocks, or 1,000+
MAX_CHARS = 300_000     # more commentary than this is written only when named with --verses
TWO_APPROVALS = 13      # with this many counted blocks, two reviewers must approve
MAX_EDITS = 4
AROUND = 300            # characters shown on either side of a quotation
# (counted blocks up to, words from, to): a target, not a limit
BANDS = [(4, 40, 240), (12, 120, 440), (30, 200, 520), (40, 250, 640), (10 ** 9, 400, 950)]
LONG = 1.5              # a summary this many times over its target is pointed out in the report
KEPT = (f'These verses have a published summary, and one stays while {KEEP_BLOCKS} commentaries, or {KEEP_CHARS:,} characters of them, '
        'speak of the verse: "decline" is not open then.')
WANTED = KEPT.replace('have a published summary, and one stays', 'are to have a summary')  # for one written afresh: nothing on the old one
NOWHERE = 'not word for word in any commentary here, nor in the verse'
EDGE_RE = re.compile('^[\\s\u2010-\u2015-]|[\\s\u2010-\u2015-]$')
TO_WRITE = ('new', 'revise', 'rewrite')
COUNTED = ('expounds', 'applies')
LINK_RE = re.compile(r'\[([^\]]+)\]\(#c-([0-9a-f]{16})\)')
QUOTE_RE = re.compile('["\u201c]([^"\u201c\u201d]*)["\u201d]')
CUT_RE = re.compile(r'\.\s?\.\s?\.|\u2026')
BANNED = ['all the fathers', 'the fathers agree', 'fathers are agreed', 'unanimous', 'universally', 'every father',
          'consensus', 'the fathers all', 'all agree']
COUNT_RE = re.compile(r'\b(?:\d+|two|three|four|five|six|seven|eight|nine|ten|all)\s+(?:of the\s+)?comment(?:ar|at)\w+', re.I)


def answers(**properties):
    return {'type': 'object', 'additionalProperties': False, 'required': list(properties), 'properties': properties}


TEXT = {'type': 'string'}
EDITS = {'type': 'array', 'items': answers(old=TEXT, new=TEXT)}
BLOCKS = {'type': 'array', 'items': answers(id=TEXT, level={'enum': [*COUNTED, 'scripture', 'nothing']})}
QUOTATIONS = {'type': 'array', 'items': answers(id=TEXT, refers_to=TEXT, ok={'type': 'boolean'})}
WRITE_SCHEMA = answers(blocks=BLOCKS, summary=TEXT, decline=TEXT)
REVISE_SCHEMA = answers(blocks=BLOCKS, edits=EDITS, decline=TEXT)
QUOTE_SCHEMA = answers(quotations=QUOTATIONS, edits=EDITS)
REVIEW_SCHEMA = answers(quotations=QUOTATIONS, reason=TEXT, decision={'enum': ['approve', 'edit', 'decline']}, edits=EDITS, summary=TEXT)


# ---------------------------------------------------------------- the commentaries on a chapter

@functools.cache
def metadata(father_folder):
    return tomllib.loads((father_folder / 'metadata.toml').read_text('utf-8'))


def date_line(b):
    try:
        year = f'{-int(b["year"])} BC' if int(b['year']) < 0 else f'AD {int(b["year"])}'
    except (TypeError, ValueError):
        year = 'date unknown'
    return year + (f'; {b["category"]}' if b['category'] else '') + ('; condemned by a council' if b['condemned'] else '')


def chapter_blocks(book, number):
    """Every block filed on a range that touches the chapter."""
    out = []
    for folder in common.father_folders():
        for f in sorted(folder.glob(f'{book} *.toml')):
            pr = parse_range(f.stem)
            touches = pr[1][0] <= number <= pr[2][0] if pr else f.name.startswith(f'{book} {number}_')
            if not touches:
                continue
            if problem := common.range_problem(f.stem):
                raise ToolError(f'{f}: {problem}')
            meta = metadata(folder)
            for b in common.read_file(folder, f):
                c = parse_block(b['raw'])
                out.append({**b, 'first': pr[1], 'last': pr[2], 'year': c.get('time', meta.get('default_year')),
                            'note': c.get('append_to_author_name', '').strip(), 'category': meta.get('father_category', ''),
                            'condemned': bool(meta.get('condemned_by_council'))})
    return out


def covering(blocks, verses):
    """The blocks filed on any of these verses, oldest first; one father's same words only once."""
    found = {(b['father'], b['hash']): b for b in reversed(blocks) if any(b['first'] <= v <= b['last'] for v in verses)}
    return sorted(found.values(), key=lambda b: (int(b['year']) if str(b['year']).lstrip('-').isdigit() else 9999,
                                                 b['father'], b['file'], b['index']))


def set_hash(blocks):
    """The same definition as the verse-summary skill's input_hash and covering_hash."""
    return sha16('\n'.join(sorted({b['hash'] for b in blocks})))


def size(blocks):
    return len({b['hash'] for b in blocks}), sum(len(b['quote']) for b in blocks)


def passes(blocks, exists):
    n, chars = size(blocks)
    if exists and (n >= KEEP_BLOCKS or chars >= KEEP_CHARS):
        return True
    return n >= NEW_BLOCKS and chars >= NEW_BLOCKS_CHARS or chars >= NEW_CHARS


def enough(blocks, exists):
    """The same once the writer has said which blocks count. A summary that exists is not declined while this holds."""
    n, chars = size(blocks)
    return n >= KEEP_BLOCKS or chars >= KEEP_CHARS if exists else n >= NEW_BLOCKS or chars >= NEW_CHARS


def read_summary(text, file):
    try:
        return tomllib.loads(text)['summary']
    except (ValueError, KeyError) as e:
        raise ToolError(f'{file}: cannot be read as a summary ({e})')


def render(text, model, date, counted, blocks, plural):
    return '\n'.join([
        f'# AI-generated summary of the commentaries filed on {"these verses" if plural else "this verse"} (verse-summary skill).',
        '# Not a church father: compiled into the verse_summary table. Regenerated, never appended to.',
        '[summary]', f'generated = "{date}"', f'model = {json.dumps(model)}', f'input_hash = "{set_hash(counted)}"',
        f'covering_hash = "{set_hash(blocks)}"', f'input_count = {size(counted)[0]}', "text = '''", text, "'''", ''])


@functools.cache
def files_at(commit, book):
    """The commentary files on a book in a commit."""
    names = common.git('ls-tree', '-r', '-z', '--name-only', commit).split('\0')
    return [n for n in names if n.count('/') == 1 and f'/{book} ' in n and not n.startswith(common.SUMMARY_FOLDER + '/')]


def blocks_before(unit):
    """The blocks a published summary was made from, as they stood in the commit that has it; None if that can't be told."""
    commit = common.git('log', '-1', '--format=%H', '--', unit['file']).strip()
    if not commit:
        return None
    out, (first, last) = [], (unit['verses'][0], unit['verses'][-1])
    for name in files_at(commit, unit['book']):
        pr = parse_range(Path(name).stem)
        if pr and pr[1] <= last and first <= pr[2]:
            for raw in common.split_blocks(common.git('show', f'{commit}:{name}'))[1]:
                c = parse_block(raw, name)
                out.append({'father': common.nfc(name.split('/')[0]), 'hash': common.quote_hash(c['quote']),
                            'quote': c['quote'].strip(), 'title': c.get('source_title', '')})
    return out if set_hash(out) == unit['published']['covering_hash'] else None


# ---------------------------------------------------------------- the text of a summary

def band(n):
    return next((lo, hi) for most, lo, hi in BANDS if n <= most)


def plain(text):
    return LINK_RE.sub(lambda m: m[1], text)


def paragraphs(text):
    return [p for p in re.split(r'\n\s*\n', text.strip()) if p.strip()]


def places(quotation, text):
    """[(start, end)] of a quotation in a text; its parts, between cuts, must follow one another."""
    words, at, _ = common._words(text)
    parts = [f' {" ".join(w)} ' for w in (common._words(x)[0] for x in CUT_RE.split(quotation)) if w]
    flat, out, i = f' {" ".join(words)} ', [], 0
    while parts and (i := flat.find(parts[0], i)) >= 0:
        end = i + len(parts[0]) - 1  # the space after it, where the next part may begin
        for part in parts[1:]:
            j = flat.find(part, end)
            if j < 0:
                return out
            end = j + len(part) - 1
        out.append((at[flat.count(' ', 0, i)][0], at[flat.count(' ', 0, end) - 1][1]))
        i += 1
    return out


def quotations(text, unit):
    """What a summary has in double quotes: [{words, sentence, blocks: [(label, places)], verse: is it in the verse}]."""
    out, scripture = [], ' '.join(bible(unit['book']).text[v] for v in unit['verses'])
    for p in paragraphs(text):
        linked, flat = {h for _, h in LINK_RE.findall(p)}, plain(p)
        for m in QUOTE_RE.finditer(flat):
            if re.search(r'\w', m[1]):
                start = max((x.end() for x in re.finditer(r'[.!?]["\u201d)]*\s+', flat[:m.start()])), default=0)
                end = re.search(r'[.!?]["\u201d)]*(?=\s|$)', flat[m.end() - 2:])
                found = [(k, at) for k, b in unit['labels'].items() if b['hash'] in linked and (at := places(m[1], b['quote']))]
                out.append({'words': m[1], 'sentence': flat[start:m.end() - 2 + end.end() if end else len(flat)],
                            'blocks': found, 'verse': bool(places(m[1], scripture))})
    return out


def show_quotations(text, unit):
    """(the ids, the list as an agent sees it) of the quotations that are not just words of the verse."""
    out, ids = [], []
    for q in quotations(text, unit):
        if q['verse']:
            continue
        ids.append(f'Q{len(ids) + 1}')
        out += [f'### {ids[-1]}: "{q["words"]}"', f'In the draft: {q["sentence"]}']
        for k, at in q['blocks']:
            b = unit['labels'][k]
            for a, z in at[:3]:
                body = b['quote'][a:z] if z - a <= 3000 else b['quote'][a:a + 1000] + ' [...] ' + b['quote'][z - 1000:z]
                before, after = b['quote'][max(0, a - AROUND):a], b['quote'][z:z + AROUND]
                out.append(f'In {k} ({b["father"]}): ' + ' '.join(
                    f'{"[...] " if a > AROUND else "(it starts here) "}{before}>>>{body}<<<{after}'
                    f'{" [...]" if z + AROUND < len(b["quote"]) else " (it ends here)"}'.split()))
            if len(at) > 3:
                out.append(f'({len(at) - 3} more places in {k})')
        if not q['blocks']:
            out.append('(not found in a commentary linked in its paragraph)')
        out.append('')
    return ids, '\n'.join(out)


@functools.cache
def father_tokens():
    """{name in prose: the folder names it may stand for}: whole names, and the X of "X of Y" unless a Bible book too."""
    out, books = collections.defaultdict(set), {b.split(' ')[-1] for b in common.canonical_books()}
    for folder in common.father_folders():
        if metadata(folder).get('father_category') != 'Canonical Scriptures':
            name = common.nfc(folder.name)
            out[name].add(name)
            parts = name.split(' ')
            if len(parts) >= 3 and parts[1] == 'of' and parts[0] not in books and len(parts[0]) > 3:
                out[parts[0]].add(name)
    return dict(out)


def linked_labels(text, unit):
    hashes = {h for _, h in LINK_RE.findall(text)}
    return [k for k, b in unit['labels'].items() if b['hash'] in hashes]


def paragraph_faults(p, unit):
    """[(what is wrong with a paragraph as far as a script can tell, the words it is about)]."""
    out, blocks, flat = [], list(unit['labels'].values()), plain(p)
    for label, h in LINK_RE.findall(p):
        mine = [b for b in blocks if b['hash'] == h]
        if not mine:
            out.append((f'the link of "{label}" ({h}) is to no commentary of this packet', h))
        elif not any({w for w in norm(label).split() if w not in ('of', 'the', 'st')} <= set(norm(f'{b["father"]} {b["title"]}').split())
                     for b in mine):
            out.append((f'the link text "{label}" does not name {mine[0]["father"]} ({h}): write "[{mine[0]["father"]}](#c-{h})", '
                        'with other words outside the brackets', f'[{label}]'))
    if re.search(r'\]\(|#c-', LINK_RE.sub('', p)):
        out.append(('a link is not of the form [Name](#c-<16 characters>)', p))
    if not LINK_RE.search(p):
        out.append((f'a paragraph has no link: "{p[:70]}"', p))
    if p.lstrip().startswith('#'):
        out.append((f'no headings: "{p[:70]}"', p))
    if re.search('["\u201c\u201d]', QUOTE_RE.sub('', flat)) or flat.count('\u201c') != flat.count('\u201d'):
        out.append((f'a double quotation mark without its partner, or inside another quotation (use single ones there): "{p[:70]}"', p))
    known = ' ' + ' '.join(norm(f'{b["father"]} {b["title"]} {b["note"]} {b["quote"]}') for b in blocks) + ' '
    for name in father_tokens():
        if re.search(rf'(?<![\w-]){re.escape(name)}(?![\w-])', flat) and f' {norm(name)} ' not in known:
            out.append((f'it names {name}, who is neither an author here nor named in a text', name))
    for q in quotations(p, unit):
        x = q['words']
        if EDGE_RE.search(x) or (x[0] in '()[]' or x[-1] in '()[]') and (x.count('(') != x.count(')') or x.count('[') != x.count(']')):
            out.append((f'a quotation starts or ends with a space, a dash or half of a pair of brackets: "{q["words"]}". For a quotation inside a quotation '
                        'use single quotation marks', q['words']))
        if not q['blocks'] and not q['verse']:
            there = [k for k, b in unit['labels'].items() if places(q['words'], b['quote'])]
            out.append((f'not word for word in a commentary linked in its paragraph, nor in the verse: "{q["words"]}" (it is in '
                        f'{", ".join(there)}, not linked there)' if there else f'{NOWHERE}: "{q["words"]}"', q['words']))
    own = QUOTE_RE.sub(' ', flat)
    out += [(f'"{x}": say who says it instead', x) for x in BANNED if x in own.lower()]
    out += [(f'"{m[0]}": no counts of commentaries, and no speaking for all: say who says it', m[0]) for m in COUNT_RE.finditer(own)]
    return out


def touched(words, text, edits):
    """Whether what an edit put into a text overlaps some words of it."""
    def spots(x):
        return [m.span(1) for m in re.finditer(f'(?=({re.escape(x)}))', text, re.I)] if x else []
    return any(a < z and b < y for a, y in spots(words) for e in edits for b, z in spots(e['new']))


def faults(text, unit, edits=()):
    """(what must be mended, what may stay). In a revision only this may stay: what was wrong in the published text already,
    in a paragraph without a dead link, and no edit touched, but never a quotation found nowhere."""
    must, old, was = [], [], unit['published']['text'].strip() if unit['published'] else ''
    if "'''" in text or re.search(r'[\x00-\x08\x0b-\x1f\x7f]', text):
        must.append("it has ''' or a control character in it")
    hashes = {b['hash'] for b in unit['labels'].values()}
    before = {f for p in paragraphs(was) if {h for _, h in LINK_RE.findall(p)} <= hashes for f in paragraph_faults(p, unit)}
    for p in paragraphs(text) or ['']:
        for fault in paragraph_faults(p, unit):
            stays = fault in before and not fault[0].startswith(NOWHERE) and not touched(fault[1], text, edits)
            (old if stays else must).append(fault[0])
    return list(dict.fromkeys(must)), list(dict.fromkeys(old))


def apply_edits(text, edits):
    """(the text with every edit made, what is wrong with them)."""
    bad, spans = [], []
    for e in edits:
        n = text.count(e['old']) if e['old'].strip() else 0
        if n != 1:
            bad.append(f'"old" must be there exactly once, and is there {n} times: "{e["old"][:100]}"')
        else:
            spans.append((text.index(e['old']), text.index(e['old']) + len(e['old']), e['new']))
    spans.sort()
    bad += [f'two edits overlap at "{text[b[0]:a[1]][:100]}"' for a, b in zip(spans, spans[1:]) if b[0] < a[1]]
    for a, z, new in reversed(spans if not bad else []):
        text = text[:a] + new + text[z:]
    return re.sub(r'\n{3,}', '\n\n', text).strip(), bad


def edits_shown(edits):
    return ''.join(f'\n  - "{e["old"]}"\n    -> "{e["new"]}"' for e in edits)


# ---------------------------------------------------------------- one chapter

class Chapter(common.Chapter):
    """What the frame calls a proposal is here {'text': the summary, 'decline': or why there is none, 'counted': the labels}."""
    TOOL, HEADING, UNIT, PREFIX = 'write_summaries', 'Verse summaries', 'verse', 'sum_'
    PROMPTS = {'read': 'sum_write', 'review': 'sum_review'}
    SECTIONS = [('Published', ['applied'], True), ('Approved, not yet published', ['approved'], True),
                ('For the owner: not published', ['unresolved', 'stale', 'left'], True), ('Declined', ['declined'], True)]
    only, afresh = '', False

    @classmethod
    def options(cls, ap):
        ap.add_argument('--verses', default='', help='only these verses, like 5,7-9')
        ap.add_argument('--rewrite', action='store_true', help='write published summaries afresh, unless this tool wrote them so')

    @classmethod
    def configure(cls, args):
        cls.only, cls.afresh = args.verses, args.rewrite

    def scan(self):
        blocks = chapter_blocks(self.book, self.number)
        self.units = self.make_units(blocks)
        return blocks

    def chosen(self):
        """The verses of --verses, or None."""
        if not self.only:
            return None
        out = set()
        for part in self.only.split(','):
            m = re.fullmatch(r'\s*(\d+)(?:-(\d+))?\s*', part)
            verses = [(self.number, v) for v in range(int(m[1]), int(m[2] or m[1]) + 1)] if m else []
            if not verses or not set(verses) <= bible(self.book).index.keys():
                raise ToolError(f'--verses {self.only}: "{part}" is no verse of {self.name}')
            out.update(verses)
        return out

    def unit(self, verses, blocks, file_text='', had=False):
        stem = common.range_name(self.book, verses[0], verses[-1])
        file = f'{common.SUMMARY_FOLDER}/{stem}.toml'
        return {'had': bool(file_text) or had, 'id': stem, 'father': common.SUMMARY_FOLDER, 'book': self.book, 'stem': stem, 'file': file, 'verses': verses,
                'ref': stem.split(' ')[-1], 'labels': {f'B{i:02}': b for i, b in enumerate(blocks, 1)}, 'was': file_text,
                'covering_hash': set_hash(blocks), 'published': read_summary(file_text, file) if file_text else None}

    def make_units(self, blocks):
        """Every verse or range that has a summary or has enough commentary for one, with its state."""
        bib, units, taken, freed = bible(self.book), [], set(), set()
        cover = {v: covering(blocks, [v]) for v in bib.order if v[0] == self.number}
        rows = [e for e in common.read_jsonl(common.DECISIONS) if e.get('tool') == self.TOOL]
        afresh = {(e['stem'], e['covering_hash'], e['text']) for e in rows if e['status'] == 'applied' and e['state'] in ('new', 'rewrite')}
        for f in sorted((common.ROOT / common.SUMMARY_FOLDER).glob(f'{self.book} {self.number}_*.toml')):
            if problem := common.range_problem(f.stem):
                raise ToolError(f'{f}: {problem}')
            verses = bib.around(*parse_range(f.stem)[1:], 0)
            u = self.unit(verses, covering(blocks, verses), common.read_text(f))
            same = u['covering_hash'] == u['published'].get('covering_hash')
            keeps = all(passes(cover.get(v, []), True) for v in verses)
            alike = len({set_hash(cover.get(v, [])) for v in verses}) == 1
            if self.afresh and keeps and alike:
                mine = (u['stem'], u['covering_hash'], u['published']['text'].strip()) in afresh
                u.update({'state': 'current'} if mine and same else {'state': 'rewrite', 'published': None})
            elif same and len(verses) == 1 or keeps and not self.afresh:
                u['state'] = 'current' if same else 'revise'
            else:
                u['state'] = 'too little' if self.afresh and not keeps else 'remove'  # a rewrite takes no summary away
            if u['state'] != 'remove' or len(verses) == 1:
                taken.update(verses)
            else:  # its verses get summaries of their own, by the rule for those that have one
                freed.update(verses)
            units.append(u)
        run = []
        for v in [*cover, None]:
            free = v and v not in taken and passes(cover[v], v in freed)
            if run and not (free and set_hash(cover[v]) == set_hash(cover[run[0]])):
                units.append({**self.unit(run, cover[run[0]], had=bool(freed & set(run))), 'state': 'new'})
                run = []
            if free:
                run.append(v)
        wanted, named = self.chosen(), units
        if wanted is not None:
            named = [u for u in units if wanted & set(u['verses'])]
            reach, before = set(wanted), 0
            while len(reach) > before:  # with a range that is given up come all its verses
                before = len(reach)
                reach.update(v for u in units if reach & set(u['verses']) for v in u['verses'])
            units = [u for u in units if reach & set(u['verses'])]
        declined = {(e['stem'], e['covering_hash']) for e in rows if e['status'] == 'declined'}
        for u in units:
            if u['state'] in TO_WRITE:
                if (u['stem'], u['covering_hash']) in declined and not u['had']:
                    u['state'] = 'declined'
                elif size(u['labels'].values())[1] > MAX_CHARS and (wanted is None or u not in named):
                    u['state'] = 'too large'
        return sorted(units, key=lambda u: u['verses'][0])

    def read_jobs(self):
        return [(u['ref'], u) for u in self.units if u['state'] not in ('current', 'declined')]

    def already_done(self):
        return False

    def mark(self, unit):
        """How result.json names a unit that is not to be tried again as it is."""
        return [unit['stem'], unit['covering_hash'], *(['rewrite'] if self.afresh else [])]

    def run(self, apply):
        last = common.read_json(self.dir / 'result.json', {})
        settled = {tuple(x) for x in last.get('covered', [])} if last.get('signature') == self.signature() else set()
        if all(tuple(self.mark(u)) in settled or u['state'] == 'too large' for _, u in self.read_jobs()):
            say(f'{self.name}: nothing to write; {self.tally()}')
            for _, u in self.read_jobs():
                say(f'  {u["stem"]}: ' + ('too large, name it with --verses to have it written' if u['state'] == 'too large'
                                         else f'left as the last run left it, see {self.dir / "report.md"}'))
            return 0
        code = super().run(apply)
        stale = [o['stem'] for o in common.read_json(self.dir / 'result.json')['outcomes'] if o['status'] == 'stale']
        if stale:
            say(f'{self.name}: NOT PUBLISHED, changed while this ran, so run again: {", ".join(stale)}')
        return code or int(bool(stale))

    # -------- the packet

    def packet(self, unit, backwards=False):
        bib, labels = bible(self.book), unit['labels']
        first, last = unit['verses'][0], unit['verses'][-1]
        out = [f'# PACKET: {unit["stem"]}', '', f'## KJV (* = the verse{"s" * (first != last)} to summarize)',
               *(f'{"*" if v in unit["verses"] else " "} {cv(v)} {bib.text[v]}' for v in bib.around(first, last, 3))]
        if first != last:
            out.append('These verses have the same commentaries and get one summary: say which verse a reading is about when it matters.')
        if unit['had']:
            out += ['', KEPT if unit['published'] else WANTED]
        out += ['', '## The usual length (a target, not a limit), by how many commentaries count', *(
            f'- {"up to " + str(most) if most < 10 ** 9 else "above 40"}: {lo}-{hi} words' for most, lo, hi in BANDS), '',
            f'## The commentaries ({len(labels)})', '']
        for k, b in reversed(labels.items()) if backwards else labels.items():
            out += [f'### {k}', f'link: [{b["father"]}](#c-{b["hash"]})', f'date: {date_line(b)}', f'filed under: {b["stem"]}',
                    f'title: {b["title"] or "(none)"}', *([f'after the author\'s name: {b["note"]}'] if b['note'] else []),
                    f'source file: {common.writings_path(b["url"]) or "(none)"}', '<<<', b['quote'], '>>>', '']
        here, near = {b['file'] for b in labels.values()}, bib.around(first, last, 2)
        out.append('## Their other filings within two verses of these')
        for father in sorted({b['father'] for b in labels.values()}):
            found = [(pr[1:], f'{father}/{f.name}') for f in (common.ROOT / father).glob(f'{self.book} *.toml')
                     if (pr := parse_range(f.stem)) and pr[1] <= near[-1] and near[0] <= pr[2]]
            if files := [f for _, f in sorted(found) if f not in here]:
                out.append(f'- {", ".join(files)}')
        return '\n'.join(out) + '\n'

    def changes(self, unit):
        """What a reviser is told: what has changed since a summary was published, and its text."""
        now, before = unit['labels'], blocks_before(unit)
        text = unit['published']['text'].strip()
        links = {h: name for name, h in LINK_RE.findall(text)}
        lines = []
        if before is None:
            hashes = {b['hash'] for b in now.values()}
            lines += [f'- gone: #c-{h} (linked as "{name}")' for h, name in links.items() if h not in hashes]
            lines.append('- which blocks are new is not known. Not linked in it: '
                         + (', '.join(k for k, b in now.items() if b['hash'] not in links) or 'none'))
        else:
            was = {(b['father'], b['hash']): b for b in before}
            gone = [b for key, b in was.items() if key not in {(b['father'], b['hash']) for b in now.values()}]
            for k, b in now.items():
                if (b['father'], b['hash']) not in was:
                    old = next((g for g in gone if g['father'] == b['father'] and common.relation(g['quote'], b['quote'])), None)
                    lines.append(f'- reworded: {k} ({b["father"]}) was #c-{old["hash"]}' if old else f'- new: {k} ({b["father"]})')
                    gone = [g for g in gone if g is not old]
            lines += [f'- gone: #c-{b["hash"]} ({b["father"]}, {b["title"] or "no title"})' for b in gone]
        return '\n'.join(['# YOUR TASK: a published summary to revise', '', 'What has changed since it was written:', *lines, '',
                          'The published summary:', '<<<', text, '>>>', ''])

    # -------- asking

    def step(self, unit, step, prompt, schema, effort, judge):
        """judge(answer) -> (result, what is wrong): the first result with nothing wrong, kept in the unit's file."""
        path = self.dir / f'unit_{unit["ref"]}.json'
        key = sha16('|'.join([self.claude.model, effort, prompt]))
        saved = common.read_json(path, {})
        if saved.get(step, {}).get('key') == key:
            return saved[step]['result']
        again = ''
        for _ in range(common.ANSWER_ATTEMPTS):
            answer = self.claude.ask(f'{unit["stem"]} {step}', prompt + again, schema, effort)
            result, bad = judge(answer)
            if not bad:
                common.write_json(path, {**saved, step: {'key': key, 'result': result}})
                return result
            say(f'  {unit["stem"]} {step}: asked again: {"; ".join(bad)[:300]}')
            again = ('\n# YOUR LAST ANSWER WAS REFUSED\n\n' + json.dumps(answer, ensure_ascii=False, indent=1)
                     + '\n\nWhat is wrong with it:\n- ' + '\n- '.join(bad)
                     + '\n\nGive the whole answer again (with "old" as in the text before any of your edits), changed only for that.')
        raise JobFailed('no valid answer: ' + '; '.join(bad))

    @staticmethod
    def proposal(unit, text, counted, edits=()):
        """A summary, with what counts: what the writer said counts, and whatever a later edit links."""
        linked = linked_labels(text, unit)
        counted = [k for k in unit['labels'] if k in counted or k in linked]
        return {'text': text, 'decline': '', 'counted': counted}, faults(text, unit, edits)[0]

    # -------- write

    def read(self, job):
        ref, unit = job
        if unit['state'] in ('remove', 'too little', 'too large'):
            return [(unit, {'text': '', 'decline': '', 'counted': []})]
        packet = f'{self.prompts["read"]}\n{self.packet(unit)}'
        revise = unit['state'] == 'revise'
        p = self.step(unit, 'draft', packet + ('\n' + self.changes(unit) if revise else ''),
                      REVISE_SCHEMA if revise else WRITE_SCHEMA, common.READ_EFFORT, lambda a: self.judge_draft(unit, a))
        ids, shown = show_quotations(p['text'], unit)
        if ids:
            p = self.step(unit, 'quotations', f'{packet}\n# YOUR TASK: your draft with its quotations\n\n<<<\n{p["text"]}\n>>>\n\n'
                          f'{shown}', QUOTE_SCHEMA, common.READ_EFFORT, lambda a: self.judge_quotations(unit, p, ids, a))
        say(f'{self.name}: {ref} ' + (f'declined by its writer: {p["decline"]}' if p['decline'] else 'written'))
        return [(unit, p)]

    def judge_draft(self, unit, a):
        labels = unit['labels']
        times = collections.Counter(x['id'].strip() for x in a['blocks'])
        if bad := [f'{k}: ' + ('labelled more than once' if times[k] else 'not labelled') for k in labels if times[k] != 1]:
            return None, bad
        levels = {x['id'].strip(): x['level'] for x in a['blocks']}
        counted = [k for k in labels if levels[k] in COUNTED]
        n, chars = size([labels[k] for k in counted])
        reason, edits, text = a['decline'].strip(), a.get('edits', []), a.get('summary', '').strip()
        if not enough([labels[k] for k in counted], unit['had']):
            reason = f'too little: {n} of the {len(labels)} commentaries speak of this verse, with {chars:,} characters'
        elif reason and unit['had']:
            return None, [KEPT if unit['published'] else WANTED]
        elif reason and (text or edits):
            return None, ['give a summary or a decline, not both']
        if reason:
            return {'text': '', 'decline': reason, 'counted': counted}, [] if len(reason) >= 10 else ['"decline" needs a reason']
        bad = []
        if unit['published']:
            text, bad = apply_edits(unit['published']['text'].strip(), edits)
        p, more = self.proposal(unit, text, counted, edits)
        more += [f'it links {k}, which you labelled "{levels[k]}"' for k in linked_labels(text, unit) if k not in counted]
        return p, bad or more

    @staticmethod
    def quotation_faults(ids, given):
        times = collections.Counter(x['id'].strip() for x in given if x['refers_to'].strip())
        return [f'{k}: ' + ('answered more than once' if times[k] else 'no "refers_to" given') for k in ids if times[k] != 1]

    def judge_quotations(self, unit, p, ids, a):
        if bad := self.quotation_faults(ids, a['quotations']):
            return None, bad
        wrong = [x['id'] for x in a['quotations'] if not x['ok']]
        if wrong and not a['edits']:
            return None, [f'{", ".join(wrong)} not "ok", but there is no edit that mends it']
        text, bad = apply_edits(p['text'], a['edits'])
        new, more = self.proposal(unit, text, p['counted'], a['edits'])
        return {**new, 'quotations': a['quotations']}, bad or more

    # -------- review

    def review(self, item):
        """Fresh reviewers until enough of them in a row approve the same text: the outcome."""
        unit, p = item
        done = {'block': unit, 'first': p, 'reviews': [], 'notes': []}
        if unit['state'] == 'remove':
            n, chars = size(unit['labels'].values())
            return {**done, 'proposal': p, 'status': 'approved', 'notes': [
                'to be removed: ' + ('its verses no longer have the same commentaries, and stand on their own now' if len(unit['verses']) > 1
                                     else f'{n} commentaries with {chars:,} characters are left')]}
        if unit['state'] == 'too little':
            return {**done, 'proposal': p, 'status': 'left', 'notes': [
                'too few commentaries are left for it by the rule; --rewrite takes none away, a run without it does']}
        if unit['state'] == 'too large':
            return {**done, 'proposal': p, 'status': 'left', 'notes': [
                f'{size(unit["labels"].values())[1]:,} characters of commentary: not attempted unless named with --verses']}
        reviews, history, approvals, edits = done['reviews'], [], 0, 0
        while True:
            two = len(p['counted']) >= TWO_APPROVALS
            r = self.one_review(unit, p, history, backwards=approvals == 1, step=f'review {len(reviews) + 1}')
            reviews.append({k: r[k] for k in ('decision', 'reason', 'quotations')})
            if r['decision'] == 'approve':
                approvals += 1
                if approvals == 1 + two:
                    status = 'approved'
                    break
                continue
            if edits == MAX_EDITS:
                status = 'unresolved'
                break
            edits, approvals, p = edits + 1, 0, r['proposal']
            history.append(f'- A reviewer ' + (f'changed it:{r["changes"]}' if r['changes'] else f'declined it: {p["decline"]}' if p['decline']
                                              else 'wrote the summary above in place of a decline') + f'\n  Reason: {r["reason"]}')
        common.write_atomic(self.dir / f'draft_{unit["ref"]}.md', (p['text'] or f'DECLINE: {p["decline"]}') + '\n')
        if status == 'unresolved' and unit['published']:
            dead = {h for _, h in LINK_RE.findall(unit['published']['text'])} - {b['hash'] for b in unit['labels'].values()}
            done['notes'].append(f'the published summary stays, though its commentaries changed ({len(dead)} dead links in it)')
        if status == 'unresolved' and unit['state'] == 'rewrite':
            done['notes'].append('the published summary stays as it is')
        say(f'{unit["stem"]}: {status}{" (no summary)" if p["decline"] else ""} after {len(reviews)} review(s)')
        return {**done, 'proposal': p, 'status': status}

    def one_review(self, unit, p, history, backwards, step):
        ids, shown = show_quotations(p['text'], unit)
        lo, hi = band(len(p['counted']))
        draft = (f'# THE DRAFT ({len(plain(p["text"]).split())} words; the usual length is {lo}-{hi}: a target, not a limit)\n\n<<<\n{p["text"]}\n>>>\n\n'
                 f'## Its quotations, where they stand\n\n{shown or "(none, or only words of the verse)"}\n' if p['text'] else
                 f'# THE DRAFT: a decline, that is, no summary for this verse\n\nReason: {p["decline"]}\n')
        if p['text'] and (old := faults(p['text'], unit)[1]):
            draft += '\n## Faults the script finds in what stands from the published text: mend those that matter\n- ' + '\n- '.join(old) + '\n'
        prompt = (f'{self.prompts["review"]}\n{self.packet(unit, backwards)}\n{draft}'
                  + ('\n# HISTORY of this draft, oldest first (finish your own reading before you weigh it)\n' + '\n'.join(history)
                     if history else ''))

        def judge(a):
            decision, reason = a['decision'], a['reason'].strip()
            bad = self.quotation_faults(ids, a['quotations']) + ([] if reason else ['"reason" is missing'])
            out = {'decision': decision, 'reason': reason, 'quotations': a['quotations'], 'proposal': p, 'changes': ''}
            wrong = [x['id'] for x in a['quotations'] if x['id'].strip() in ids and not x['ok']]
            if decision == 'decline':
                if not p['text']:
                    out['decision'] = 'approve'
                elif unit['had'] and enough([unit['labels'][k] for k in p['counted']], True):
                    bad.append(KEPT if unit['published'] else WANTED)
                out['proposal'] = {**p, 'text': '', 'decline': reason}
            elif decision == 'approve':
                bad += [f'{", ".join(wrong)} not "ok", so "approve" cannot be: edit'] if wrong else []
                bad += ['"approve", but there are edits or a summary: which is it?'] if a['edits'] or a['summary'].strip() else []
            else:
                text, more = a['summary'].strip(), []
                if p['text']:
                    text, more = apply_edits(p['text'], a['edits'])
                    out['changes'] = edits_shown(a['edits'])
                    more = more or (['"edit", but "edits" changes nothing'] if text == p['text'] else [])
                elif not text:
                    more = ['to replace a decline, give the full "summary"']
                out['proposal'], faulty = self.proposal(unit, text, p['counted'], a['edits'])
                bad += more or faulty
            return out, bad
        return self.step(unit, step, prompt, REVIEW_SCHEMA, common.REVIEW_EFFORT, judge)

    # -------- the outcomes

    def applier(self, outcomes):
        return Apply(self, outcomes)

    def row(self, o):
        u, p = o['block'], o['proposal']
        row = {'tool': self.TOOL, 'date': datetime.date.today().isoformat(), 'book': self.book, 'chapter': self.number,
               'status': o['status'], 'stem': u['stem'], 'file': u['file'], 'state': u['state'], 'covering_hash': u['covering_hash'],
               'covering': len(u['labels']), 'counted': [f'{u["labels"][k]["father"]} {u["labels"][k]["hash"]}' for k in p['counted']],
               'text': p['text'], 'decline': p['decline'], 'reviews': o['reviews'], 'notes': o['notes']}
        return {'key': sha16(json.dumps({k: v for k, v in row.items() if k != 'date'})), **row}

    def report_head(self, o):
        what = {'new': 'new', 'revise': 'revised', 'rewrite': 'rewritten', 'remove': 'removed', 'too large': 'too large', 'too little': 'not rewritten'}[o['state']]
        return f'{o["stem"]}: ' + (f'no summary: {o["decline"]}' if o['decline'] else what
                                   + (f', {len(plain(o["text"]).split())} words' if o['text'] else ''))

    def report_body(self, o):
        out = [f'{o["covering"]} commentaries' + (f', {len(o["counted"])} count' if o['counted'] else '')]
        n, (lo, hi) = len(plain(o['text']).split()), band(len(o['counted']))
        if n > LONG * hi:
            out.append(f'LONG: {n} words, where {lo}-{hi} are usual')
        if o['status'] == 'applied' and o['state'] != 'remove':
            return out + [f'`{common.ROOT / o["file"]}`']
        if o['text']:
            out.append(f'`{self.dir / ("draft_" + o["stem"].split(" ")[-1] + ".md")}`')
        return out + (['the last text: ' + ' / '.join(paragraphs(o['text']))] if o['status'] == 'unresolved' and o['text'] else [])

    def tally(self):
        states = collections.Counter(u['state'] for u in self.units)
        return f'{len(self.blocks)} commentaries on the chapter; ' + (', '.join(f'{n} {s}' for s, n in sorted(states.items()))
                                                                     or 'no verse with enough of them')

    def dry_run(self):
        for u in self.units:
            n, chars = size(u['labels'].values())
            print(f'{u["stem"]}: {u["state"]}, {n} commentaries, {chars:,} characters')
        writing = [size(u['labels'].values())[0] for u in self.units if u['state'] in TO_WRITE]
        sizes = collections.Counter(next(most for most, *_ in BANDS if n <= most) for n in writing)
        print(f'{self.name}: {self.tally()}; {len(writing)} to write' + (', by number of commentaries: ' + ', '.join(
            f'{sizes[most]} with {"up to " + str(most) if most < 10 ** 9 else "more"}' for most, *_ in BANDS) if writing else ''))


# ---------------------------------------------------------------- publish

class Apply(common.Apply):
    def settle(self):
        """({file: new text} for what can be published); the other outcomes become stale or are left."""
        blocks, now = chapter_blocks(self.chapter.book, self.chapter.number), {}
        for o in [o for o in self.outcomes if o['status'] == 'approved']:
            u, p = o['block'], o['proposal']
            if set_hash(covering(blocks, u['verses'])) != u['covering_hash'] or self.disk(u['file']) != u['was']:
                o['status'], o['notes'] = 'stale', ['its commentaries or its file changed while this ran: nothing was done; run again']
            elif not p['text'] and self.chapter.afresh and u['had'] and u['state'] != 'remove':
                o['status'], o['notes'] = 'left', ['no new summary was found worth having; the published one stays, your decision']
            elif not p['text']:
                now[u['file']] = ''
            else:
                old = u['published'] or {}
                same = old.get('text', '').strip() == p['text']  # its date and model are the text's
                now[u['file']] = render(
                    p['text'], old['model'] if same else self.chapter.claude.model,
                    old['generated'] if same else datetime.date.today().isoformat(),
                    [u['labels'][k] for k in p['counted']], u['labels'].values(), len(u['verses']) > 1)
                if read_summary(now[u['file']], u['file'])['text'].strip() != p['text']:
                    raise ToolError(f'check failed: {u["file"]} would not hold its text')
        def beside(u, statuses):
            return any(x['status'] in statuses and x['block'] is not u and set(x['block']['verses']) & set(u['verses']) for x in self.outcomes)
        held = True
        while held:  # a range is given up only when all its verses are settled; until then their new files wait too
            held = False
            for o in [o for o in self.outcomes if o['status'] == 'approved']:
                u, kept = o['block'], [x['block'] for x in self.outcomes if x['block']['state'] == 'remove' and x['status'] == 'left']
                if u['state'] == 'remove' and beside(u, ('unresolved', 'stale', 'left')):
                    o['notes'] = ['kept until all its verses have summaries of their own']
                elif over := [k for k in kept if u['state'] != 'remove' and set(k['verses']) & set(u['verses'])]:
                    o['notes'] = [f'approved, but held back while {over[0]["stem"]} stays']
                else:
                    continue
                o['status'], held = 'left', True
                now.pop(u['file'], None)
        return now

    def write(self, journal, put):
        dirty = set()
        for name in common.git_changes():
            pr = parse_range(Path(name).stem)
            if pr and pr[0] == self.chapter.book and not name.startswith(common.SUMMARY_FOLDER + '/') and any(
                    pr[1] <= o['block']['verses'][-1] and o['block']['verses'][0] <= pr[2] for o in self.outcomes):
                dirty.add(name.split('/')[0])
        if dirty:
            raise ToolError('uncommitted changes to commentaries on these verses (another session at work?) in: ' + ', '.join(sorted(dirty)))
        super().write(journal, put)

    def run(self):
        now, n = self.settle(), collections.Counter()
        for o in self.outcomes:
            if o['status'] == 'approved':
                was, text = o['block']['was'], now[o['block']['file']]
                n['removed' if not text else 'written' if not was else 'rewritten' if o['block']['state'] == 'rewrite' else 'revised'] += bool(was or text)
                o['status'] = 'declined' if o['proposal']['decline'] else 'applied'
        message = (f'verse summaries {self.chapter.name.lower()}: {n["written"]} written, '
                   + (f'{n["rewritten"]} rewritten, ' if self.chapter.afresh else '') + f'{n["revised"]} revised, {n["removed"]} removed '
                   '(each approved by its reviewers)')
        journal = self.journal(message, now, [self.chapter.mark(o['block']) for o in self.outcomes
                                              if o['status'] in ('unresolved', 'left') and o['block']['state'] != 'too large'])
        if journal['files']:
            self.write(journal, put)
        finish(self.chapter, journal, self.commit)


def import_declines(file):
    """Add declines converted from the verse-summary skill to the ledger; those it has already are left out."""
    try:
        rows = [json.loads(x) for x in Path(file).read_text('utf-8').splitlines() if x.strip()]
        good = all(r['tool'] == Chapter.TOOL and r['status'] == 'declined' and r['stem'] and r['covering_hash'] and r['key'] for r in rows)
    except (OSError, ValueError, KeyError, TypeError) as e:
        rows, good = [], say(f'{file}: {e!r}')
    if not good:
        say(f'{file}: not a file of converted declines; nothing was added')
        return 2
    with common.lock('apply.lock', wait=True):
        text = common.read_text(common.DECISIONS)
        known = {(e.get('stem'), e.get('covering_hash')) for e in common.read_jsonl(common.DECISIONS) if e.get('status') == 'declined'}
        new = [r for r in rows if (r['stem'], r['covering_hash']) not in known]
        if new:
            with open(common.DECISIONS, 'a', encoding='utf-8') as f:
                f.write(('' if not text or text.endswith('\n') else '\n') + ''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in new))
    say(f'{len(new)} declines added, {len(rows) - len(new)} were there already')
    return 0


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ['--import-declines'] and len(argv) == 2:
        return import_declines(argv[1])
    return common.main(argv, __doc__, Chapter)


if __name__ == '__main__':
    sys.exit(main())
