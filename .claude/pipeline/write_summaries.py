#!/usr/bin/env python3
"""Write the summary shown above a verse's commentaries, a chapter at a time (see README.md).

    python3 .claude/pipeline/write_summaries.py "<Book>" <5 | 5-8 | all> [--verses 5,7-9] [--jobs N] [--dry-run]
                                                [--no-apply] [--rewrite] [--model M]
    python3 .claude/pipeline/write_summaries.py --import-declines <file>    # once: the verse-summary skill's declines

1. DIVIDE   an agent divides the points of the commentaries that several of the new summaries share, so that each verse
            tells its own. The division is for this run only.
2. WRITE    one agent per verse (or run of verses with the same commentaries) reads them all and writes, revises or
            declines a summary; then it is shown each of its quotations where it stands, and checks what it means.
3. REVIEW   a fresh adversarial reviewer approves it, or edits it, and an edited text goes to another one.
            Two must approve the same text where 13 or more commentaries count.
4. CHECK    the chapter's summaries together: repeats, faults against the sources, lost views, and what a reader of one verse
            can't follow. An editor mends or rejects what is found, a reviewer judges the edits; two rounds at most.
5. LEAD     each opening paragraph is written last, from the finished ones below it, and reviewed.
6. PUBLISH  this script writes the approved ones to Summary/ and makes one commit per chapter. It never pushes.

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
# (counted blocks up to, words from, to): the script refuses no summary for its length
BANDS = [(4, 40, 240), (12, 120, 440), (30, 200, 520), (40, 250, 640), (10 ** 9, 400, 950)]
GENERATION = 2          # --rewrite replaces what an earlier generation wrote: raise it when the summaries are to be made anew
DIVIDE_CHARS = 160_000  # commentary that one agent divides
CHECK_ROUNDS = 2        # rounds of edits in the chapter check; one more check follows, for the report
CHECK_CHARS = 60_000    # commentary that one checker reads
REPEATS_CHARS = 400_000  # summaries that one checker compares
EDIT_CHARS, EDIT_FINDINGS = 150_000, 25  # commentary, and findings, that one editor works from
LEAD_WORDS = 15, 110     # a lead that is written last; and at most half the length of what is below it, but 40 are always allowed
CLEARER_WORDS = 6       # what an edit that only makes clearer may add
LONG = 1.5              # a summary this many times over its target is pointed out in the report
KEPT = (f'These verses have a published summary, and one stays while {KEEP_BLOCKS} commentaries, or {KEEP_CHARS:,} characters of them, '
        'speak of the verse: "decline" is not open then.')
WANTED = KEPT.replace('have a published summary, and one stays', 'are to have a summary')  # for one written afresh: nothing on the old one
NOWHERE = 'not word for word in any commentary here, nor in the verse'
EDGE_RE = re.compile('^[\\s\u2010-\u2015-]|[\\s\u2010-\u2015-]$')
TO_WRITE = ('new', 'revise', 'rewrite')
COUNTED = ('expounds', 'applies')
CHECKS = ('repeats', 'sources', 'lost', 'alone')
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


def array(**properties):
    return {'type': 'array', 'items': answers(**properties)}


DIVIDE_SCHEMA = answers(commentaries=array(id=TEXT, points=array(gist=TEXT, home=TEXT)),
                        questions=array(question=TEXT, home=TEXT, also={'type': 'array', 'items': TEXT}))
NUMBER, WEIGHT, TELLINGS = {'type': 'integer'}, {'enum': ['misleads', 'minor']}, array(verse=TEXT, sentence=TEXT)
CHECK_SCHEMAS = {'repeats': answers(findings=array(tellings=TELLINGS, problem=TEXT)),
                 'sources': answers(findings=array(tellings=TELLINGS, source=TEXT, evidence=TEXT, problem=TEXT, weight=WEIGHT)),
                 'lost': answers(findings=array(verse=TEXT, source=TEXT, evidence=TEXT, view=TEXT)),
                 'alone': answers(findings=array(sentence=TEXT, problem=TEXT, weight=WEIGHT))}
CHECK_EDIT_SCHEMA = answers(
    decisions=array(finding=NUMBER, decision={'enum': ['fix', 'reject']}, reason=TEXT, told_at=answers(verse=TEXT, sentence=TEXT)),
    edits=array(finding=NUMBER, verse=TEXT, old=TEXT, new=TEXT))
LEAD_SCHEMA = answers(lead=TEXT, edits=EDITS)
LEAD_REVIEW_SCHEMA = answers(decision={'enum': ['approve', 'edit']}, reason=TEXT, edits=EDITS)
CHECK_REVIEW_SCHEMA = answers(decision={'enum': ['approve', 'edit']}, reason=TEXT, edits=array(verse=TEXT, old=TEXT, new=TEXT))


# ---------------------------------------------------------------- the commentaries on a chapter

@functools.cache
def metadata(father_folder):
    return tomllib.loads((father_folder / 'metadata.toml').read_text('utf-8'))


def cv_name(unit):
    """How the agents that see several verses name one summary: "4:1", or "4:1-3"."""
    a, z = unit['verses'][0], unit['verses'][-1]
    return cv(a) + (f'-{z[1]}' if z != a else '')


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
    PROMPTS = {'read': 'sum_write', 'review': 'sum_review', 'divide': 'sum_divide', 'lead': 'sum_lead', 'lead_review': 'sum_lead_review',
               **{f'check_{k}': f'sum_check_{k}' for k in (*CHECKS, 'edit', 'review')}}
    SECTIONS = [('Published', ['applied'], True), ('Approved, not yet published', ['approved'], True),
                ('For the owner: not published', ['unresolved', 'stale', 'left'], True), ('Declined', ['declined'], True)]
    only, afresh = '', False
    points, questions, checked = {}, [], None

    @classmethod
    def options(cls, ap):
        ap.add_argument('--verses', default='', help='only these verses, like 5,7-9')
        ap.add_argument('--rewrite', action='store_true', help='write published summaries afresh; without --verses, not those this tool wrote so')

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
        bib, units, taken, freed, wanted = bible(self.book), [], set(), set(), self.chosen()
        cover = {v: covering(blocks, [v]) for v in bib.order if v[0] == self.number}
        rows = [e for e in common.read_jsonl(common.DECISIONS) if e.get('tool') == self.TOOL]
        afresh = {(e['stem'], e['covering_hash'], e['text']) for e in rows if e['status'] == 'applied' and e['state'] in ('new', 'rewrite')
                  and e.get('generation', 1) == GENERATION}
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
                u.update({'state': 'current'} if mine and same and not (wanted or set()) & set(verses) else {'state': 'rewrite', 'published': None})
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
        named = units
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

    # -------- who tells what

    def prepare(self):
        """Divide the points of the commentaries that several of the summaries to write afresh have in common. The division
        serves this run only: a summary that is revised has its neighbours published, and the check compares it with them."""
        units = {cv_name(u): u for u in self.units if u['state'] in ('new', 'rewrite')}
        shared = {}
        for name, u in units.items():
            for b in u['labels'].values():
                shared.setdefault((b['father'], b['hash']), (b, []))[1].append(name)
        own = {name: sum(len(shared[b['father'], b['hash']][1]) == 1 for b in u['labels'].values()) for name, u in units.items()}
        shared = sorted((x for x in shared.values() if len(x[1]) > 1), key=lambda x: (x[0]['first'], x[0]['last'], x[0]['father'], x[0]['index']))
        if not shared:
            return
        text = bible(self.book).text

        given, asked = [], []  # what the parts before have given to whom, and their open questions
        names_of = {n: u['verses'] for n, u in units.items()}

        def divide(job):
            i, part = job
            ids, may = {f'D{k:02}': x for k, x in enumerate(part, 1)}, {n for _, names in part for n in names}
            verses = '\n'.join(f'- {n}: {" ".join(text[v] for v in u["verses"])} ({own[n]} commentaries of its own)' for n, u in units.items() if n in may)
            prompt = (f'{self.prompts["divide"]}\n# {self.name}\n\n## The verses that have a summary\n\n{verses}\n\n'
                      + (f'## Given already\n\n{told}\n\n' if (told := '\n'.join([
                          *(f'- {v}: {b["father"]}: {gist}' for v, b, gist in given if v in may),
                          *(f'- an open question, treated at {q["home"]}, named at {", ".join(q["also"]) or "no other"}: {q["question"]}'
                            for q in asked if may & {q['home'], *q['also']})])) else '')
                      + f'## The commentaries\n\n' + '\n\n'.join(
                f'### {k}: {b["father"]}, {b["title"] or "(no title)"}\nfiled under: {b["stem"]}; may go to: {", ".join(names)}\n<<<\n{b["quote"]}\n>>>'
                for k, (b, names) in ids.items()) + '\n')

            def judge(a):
                times = collections.Counter(c['id'].strip() for c in a['commentaries'])
                bad = [f'{k}: answered {times[k]} times' for k in ids if times[k] != 1] + [f'there is no {k}' for k in times if k not in ids]
                for c in a['commentaries']:
                    for p in c['points']:
                        p['home'] = label(p['home'], names_of)
                        if c['id'].strip() in ids and p['home'] and p['home'] not in ids[c['id'].strip()][1]:
                            bad.append(f'{c["id"]}: "{p["home"]}" is none of the verses it may go to')
                homes, named = {q['home'] for q in asked}, {v for q in asked for v in q['also']}
                for q in a['questions']:
                    q['home'], q['also'] = label(q['home'], names_of), [label(v, names_of) for v in q['also']]
                    bad += [f'"{v}" is not in the list of verses' for v in [q['home'], *q['also']] if v not in may | homes]
                    q['also'] = [v for v in dict.fromkeys(q['also']) if v not in homes | named | {q['home']}]  # what a part before settled holds
                    q['question'] = next((x['question'] for x in asked if x['home'] == q['home']), q['question'])
                a['questions'] = [q for q in a['questions'] if q['home'] not in named and (q['home'] not in homes or q['also'])]
                for v, times in collections.Counter(v for q in a['questions'] for v in [q['home'], *q['also']]).items():
                    bad += [f'{v} has more than one open question: a verse has one at most'] if times > 1 else []
                return a, bad
            a = self.step({'ref': f'divide_{i}', 'stem': f'{self.name} divide {i}'}, 'divide', prompt, DIVIDE_SCHEMA, common.READ_EFFORT, judge)
            return [(ids[c['id'].strip()][0], c['points']) for c in a['commentaries']], a['questions']
        parts, got = Check.batches(shared, lambda x: len(x[0]['quote']), DIVIDE_CHARS), []
        for job in enumerate(parts, 1):  # one after the other: each sees what the verses have got already
            x, = self.claude.each(divide, [job], 1)
            if isinstance(x, JobFailed):
                raise ToolError(f'the points could not be divided among the verses: {x}')
            if isinstance(x, Exception):
                return  # the usage limit, which the writers meet too
            got.append(x)
            asked += x[1]
            given += [(p['home'], b, p['gist'].strip()) for b, points in x[0] for p in points if p['home']]
        self.points = {(b['father'], b['hash']): points for blocks, _ in got for b, points in blocks}
        self.questions = [q for _, questions in got for q in questions]
        say(f'{self.name}: {sum(map(len, self.points.values()))} points of {len(shared)} commentaries divided among {len(units)} summaries')

    def who_tells(self, unit):
        if unit['state'] not in ('new', 'rewrite'):
            return []
        here, out = cv_name(unit), []
        for k, b in unit['labels'].items():
            points = self.points.get((b['father'], b['hash']), [])
            if points:
                out.append(f'- {k} {b["father"]}')
                out += [f'  - yours: {p["gist"].strip()}' for p in points if p['home'] == here]
                out += [f'  - told elsewhere ({p["home"] or "no verse here"}): {p["gist"].strip()}' for p in points if p['home'] != here]
        asked = [q for q in self.questions if q['home'] == here]
        named = [q for q in self.questions if q['home'] != here and here in q['also']]
        out += [f'- an open question, to be treated here in full: {q["question"].strip()}' for q in asked[:1]]
        out += [f'- an open question, treated at {q["home"]}, to be named here in one sentence: {q["question"].strip()}' for q in named[:1] if not asked]
        return ['', '## Who tells what', *out] if out else []

    def together(self, outcomes):
        check = Check(self, outcomes)
        if not check.mine:
            return 0
        if code := check.run():
            return code
        got = self.claude.each(self.lead, list(check.mine.values()), self.jobs)
        if code := self.stopped([f'the lead of {o["block"]["stem"]}' for o in check.mine.values()], got):
            return code
        for name, text in zip(check.mine, got):
            if text:
                check.text[name] = text
            elif text is None:
                check.log['old_leads'].append(name)
        check.log['left'] = [check.as_it_stands(f, check.text) for f in check.log['left']]  # a new lead tells no lost view
        check.take_over()
        self.checked = check.log
        return 0

    # -------- the lead, written last

    def lead(self, o):
        """The summary with its opening paragraph written anew from what is below it; '' if there is none to write, None if none was approved."""
        unit, text, counted = o['block'], o['proposal']['text'], o['proposal']['counted']
        old, *below = paragraphs(text)
        if not below or unit['published'] and text == unit['published']['text'].strip():
            return ''
        body, linked = '\n\n'.join(below), {h for _, h in LINK_RE.findall(text)}

        def wrong(new, edits):
            lead, *rest = paragraphs(new)
            if not rest:
                return ['nothing is left below the lead']
            n, most = len(plain(lead).split()), min(LEAD_WORDS[1], max(40, len(plain(' '.join(rest)).split()) // 2))
            bad = self.proposal(unit, new, counted, edits)[1]
            bad += [f'#c-{h} was not linked in it before' for h in {h for _, h in LINK_RE.findall(new)} - linked]
            bad += [f'the lead has {n} words: {LEAD_WORDS[0]} to {most} here'] if not LEAD_WORDS[0] <= n <= most else []
            return bad + (['the lead has a question in it: state the views'] if '?' in lead else [])
        cited = '\n\n'.join(f'### #c-{b["hash"]} {b["father"]}\ndate: {date_line(b)}\n' + (f'after the author\'s name: {b["note"]}\n' if b['note'] else '')
                             + f'<<<\n{b["quote"]}\n>>>' for b in {b['hash']: b for b in unit['labels'].values() if b['hash'] in linked}.values())
        verse = '## The verse\n' + '\n'.join(f'{cv(v)} {bible(self.book).text[v]}' for v in unit['verses'])
        before = f'## The old lead\n<<<\n{old}\n>>>\n\n## The paragraphs below it\n<<<\n{body}\n>>>'

        def judge(a):
            new, bad = apply_edits(body, a['edits'])
            lead = ' '.join(a['lead'].split())
            new = f'{lead}\n\n{new}'
            return {'text': new}, bad or wrong(new, [*a['edits'], {'new': lead}])

        def failed(message):
            return {'failed': message}
        a = self.step(unit, 'lead', f'{self.prompts["lead"]}\n{verse}\n\n{before}\n\n## The commentaries it cites\n\n{cited}\n', LEAD_SCHEMA,
                      common.READ_EFFORT, judge, failed)
        history = []
        for r in range(1, MAX_EDITS + 2):
            if 'failed' in a:
                break
            new = a['text']

            def judge_review(x):
                bad = [] if x['reason'].strip() else ['"reason" is missing']
                if x['decision'] == 'approve':
                    return {'text': new, 'approved': True}, bad + (['"approve", but there are edits: which is it?'] if x['edits'] else [])
                after, more = apply_edits(new, x['edits'])
                return {'text': after, 'approved': False, 'history': f'- A reviewer changed it:{edits_shown(x["edits"])}\n  Reason: {x["reason"].strip()}'}, bad + (
                    more or (['"edit", but "edits" changes nothing'] if after == new else wrong(after, x['edits'])))
            a = self.step(unit, f'lead review {r}', f'{self.prompts["lead_review"]}\n{verse}\n\n# BEFORE\n\n{before}\n\n# THE NEW TEXT (its first paragraph is '
                          f'the lead)\n<<<\n{new}\n>>>\n\n## The commentaries it cites\n\n{cited}\n'
                          + ('\n# HISTORY (finish your own reading first)\n' + '\n'.join(history) + '\n' if history else ''),
                          LEAD_REVIEW_SCHEMA, common.REVIEW_EFFORT, judge_review, failed)
            if a.get('approved'):
                return new
            history.append(a.get('history', ''))
        say(f'{unit["stem"]}: no new lead was approved; the old one stays')
        return None

    def restore(self, journal):
        self.checked = journal.get('check')

    def write_result(self, *args, **kw):
        file = self.dir / 'result.json'
        now = self.checked or {'verses': [], 'touched': [], 'rounds': [], 'changed': 0, 'rejected': 0, 'left': [], 'failed': [], 'old_leads': []}
        state = {cv_name(o['block']): o['block']['state'] for o in args[1] if o['status'] == 'applied'}  # published now, so checked again
        done, here = state.keys() & set(now['verses']), {b['hash'] for b in self.blocks}

        def lasts(f):
            if f in now['left'] or f.get('source', '') not in {'', *here} or not still_stands(self.book, f):
                return False
            if any(x.startswith(f['check'] + '_') for x in now['failed']):
                return True                                  # its checker didn't finish
            if f['check'] == 'lost':
                return f['verse'] not in done or state[f['verse']] == 'revise'  # of a revision, lost views are not looked for
            return not {t['verse'] for t in f['tellings']} & done
        before = (common.read_json(file, {}).get('check') or {}).get('left', [])
        self.checked = {**now, 'left': now['left'] + [f for f in before if lasts(f)]}
        super().write_result(*args, **kw)
        common.write_json(file, {**common.read_json(file), 'check': self.checked})
        if args[0] == 'done':
            for o in args[1]:  # a verse that is to be written anew is not to get these answers again
                used = self.dir / f'unit_{o["block"]["ref"]}.json'
                if o['status'] == 'applied' and used.exists():
                    used.replace(self.dir / f'published_{o["block"]["ref"]}.json')
            # the next run asks again where there was no valid answer; until here a resumed one goes the same way
            for f in self.dir.glob('unit_check_*.json'):
                if any(isinstance(x['result'], dict) and 'failed' in x['result'] for x in common.read_json(f).values()):
                    f.unlink()

    def report_more(self, rows):
        c = self.checked
        if not c or not (c['rounds'] or c['left']):
            return []
        undone = sum('why' in f for f in c['left'])
        out = ['', '## The chapter check', '', *(f'- check {i}: {round_told(r)}' for i, r in enumerate(c['rounds'], 1)),
               f'- {c["changed"]} paragraphs changed, {c["rejected"]} findings rejected',
               *([f'- {undone} of the findings below had an editor, but no edits that could be used: "not applied" says why'] if undone else []),
               *(f'- a checker gave no valid answer, and part of its work is not done: {x}' for x in c['failed']),
               *([f'- no new lead was approved, and the one from before stays: {", ".join(c["old_leads"])}'] if c.get('old_leads') else [])]
        if c['left']:
            out += ['', f'Still open ({len(c["left"])}); the summaries can be published as they are:', '']
            for f in c['left']:
                out.append(f'- {f["check"]}{", " + f["weight"] if "weight" in f else ""}: {" ".join(f["problem"].split())}')
                out += [f'  - {t["verse"]}: {t["sentence"]}' for t in f['tellings']]
                out += [f'  - not applied: {f["why"]}'] if 'why' in f else []
        return out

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
        out += ['', '## The usual length, by how many commentaries count', *(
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
        out += self.who_tells(unit)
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

    def step(self, unit, step, prompt, schema, effort, judge, fallback=None):
        """judge(answer) -> (result, what is wrong): the first result with nothing wrong, kept in the unit's file. If there is none,
        fallback(message) gives the result, which is kept too, so that a run that resumes goes the same way."""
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
        message = 'no valid answer: ' + '; '.join(bad)
        if not fallback:
            raise JobFailed(message)
        say(f'  {unit["stem"]} {step}: {message}'[:300] + '; going on without it')
        result = fallback(message[:300])
        common.write_json(path, {**saved, step: {'key': key, 'result': result}})
        return result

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
        draft = (f'# THE DRAFT ({len(plain(p["text"]).split())} words; the usual length is {lo}-{hi})\n\n<<<\n{p["text"]}\n>>>\n\n'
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
               'generation': GENERATION, 'text': p['text'], 'decline': p['decline'], 'reviews': o['reviews'], 'notes': o['notes']}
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


# ---------------------------------------------------------------- the chapter check

def label(text, names):
    """The summary an agent means, by its name in `names` ({name: verses}); one verse of a range means the range."""
    m = re.search(r'(\d+):(\d+)(?:-\d+)?$', text.replace('(published)', '').strip())
    if not m or m[0] in names:
        return m[0] if m else text.strip()
    return next((n for n, verses in names.items() if (int(m[1]), int(m[2])) in verses), m[0])


def bare_hash(text):
    return text.strip().strip('()').removeprefix('#').removeprefix('c-')


def held_back(outcomes, afresh):
    """{index: why} of the approved outcomes that can't be published as things stand."""
    left = {i: 'no new summary was found worth having; the published one stays, your decision' for i, o in enumerate(outcomes)
            if o['status'] == 'approved' and afresh and not o['proposal']['text'] and o['block']['had'] and o['block']['state'] != 'remove'}
    more = True
    while more:  # a range is given up only when all its verses are settled; until then their new files wait too
        more = False
        status = ['left' if i in left else o['status'] for i, o in enumerate(outcomes)]
        for i, o in enumerate(outcomes):
            u = o['block']
            beside = [(x['block'], s) for x, s in zip(outcomes, status) if x is not o and set(x['block']['verses']) & set(u['verses'])]
            if status[i] != 'approved':
                continue
            if u['state'] == 'remove' and any(s in ('unresolved', 'stale', 'left') for _, s in beside):
                left[i], more = 'kept until all its verses have summaries of their own', True
            elif u['state'] != 'remove' and (over := [x for x, s in beside if x['state'] == 'remove' and s == 'left']):
                left[i], more = f'approved, but held back while {over[0]["stem"]} stays', True
    return left


def words_citing(h, text):
    return sum(len(plain(p).split()) for p in paragraphs(text) if h in {x for _, x in LINK_RE.findall(p)})


def round_told(r):
    """One round of the chapter check in words: {check: how many it found}, with `again` and `unread` if need be."""
    return ((', '.join(f'{r[k]} {k}' for k in CHECKS if r.get(k)) or ('nothing had changed, so nothing was read again' if r.get('unread') else 'nothing found'))
            + (f'; {r["again"]} from the check before go to another editor' if r.get('again') else ''))


def stands(f, texts):
    """Whether a finding still holds of these texts: its sentences are there; or, of a lost view, no more is said where its source
    is cited than when it was found (by the number of words: nothing else tells an added view from another edit)."""
    if f['check'] == 'lost':
        return bool(texts.get(f['verse'])) and words_citing(f['source'], texts[f['verse']]) <= f.get('cited', 0) + CLEARER_WORDS
    return all(t['sentence'] in texts.get(t['verse'], '') for t in f['tellings'])


def still_stands(book, f):
    """The same of what is published."""
    files = {v: common.ROOT / f'{common.SUMMARY_FOLDER}/{book} {v.replace(":", "_")}.toml' for v in (f.get('verse'), *(t['verse'] for t in f['tellings'])) if v}
    return stands(f, {v: read_summary(common.read_text(p), p)['text'] for v, p in files.items() if p.is_file()})


class Check:
    """All the approved summaries of a run together, beside those published on the chapter's other verses. Checkers look for one
    kind of fault each; an editor mends or rejects what they find, a fresh reviewer judges the edits; then what changed is
    checked again. Whatever fails here, a summary stays as its own reviewers approved it."""

    def __init__(self, chapter, outcomes):
        self.chapter, self.bible = chapter, bible(chapter.book)
        held = held_back(outcomes, chapter.afresh)  # what is held back is not published now, and what it would replace stays
        live = [o for i, o in enumerate(outcomes) if o['status'] == 'approved' and i not in held]
        self.mine = {cv_name(o['block']): o for o in live if o['proposal']['text']}
        self.verses = {n: o['block']['verses'] for n, o in self.mine.items()}
        self.text = {n: o['proposal']['text'] for n, o in self.mine.items()}
        written, going = {v for vs in self.verses.values() for v in vs}, {o['block']['stem'] for o in live}
        for f in (common.ROOT / common.SUMMARY_FOLDER).glob(f'{chapter.book} {chapter.number}_*.toml'):
            verses = self.bible.around(*parse_range(f.stem)[1:], 0)
            if f.stem not in going and not written & set(verses):
                name = cv_name({'verses': verses})
                self.verses[name], self.text[name] = verses, read_summary(common.read_text(f), f)['text'].strip()
        self.names = sorted(self.text, key=lambda n: self.verses[n][0])
        self.first = {n: self.links(t) for n, t in self.text.items()}
        self.blocks = {b['hash']: b for o in self.mine.values() for b in o['block']['labels'].values()}
        self.seen, self.lost = set(), set()     # what was checked and has not changed since; the commentaries of lost views
        self.settled = []                       # [(finding, what came of it)]: rejected, or left open
        self.again = []                         # findings without edits that could be used: for another editor, in the next round
        self.log = {'verses': list(self.mine), 'touched': [], 'rounds': [], 'changed': 0, 'rejected': 0, 'left': [], 'failed': [], 'old_leads': []}

    # -------- what the agents see

    @staticmethod
    def links(text):
        return [h for _, h in LINK_RE.findall(text)]

    def filed(self, h):
        """The summaries to write whose verses a commentary is filed on."""
        return [n for n, o in self.mine.items() if any(b['hash'] == h for b in o['block']['labels'].values())]

    def kjv(self, names):
        return '## KJV\n' + '\n'.join(f'{cv(v)} {self.bible.text[v]}' for n in names for v in self.verses[n])

    def summaries(self, texts, names):
        return '\n\n'.join(f'### Summary of {n}{"" if n in self.mine else " (published)"}\n<<<\n{texts[n]}\n>>>' for n in names)

    def commentaries(self, hashes):
        return '\n\n'.join(f'### #c-{h} {b["father"]}\ndate: {date_line(b)}\nfiled under: {b["stem"]}\ntitle: {b["title"] or "(none)"}\n'
                           + (f'after the author\'s name: {b["note"]}\n' if b['note'] else '') +
                           f'source file: {common.writings_path(b["url"]) or "(none)"}\n<<<\n{b["quote"]}\n>>>'
                           for h in dict.fromkeys(hashes) if (b := self.blocks.get(h)))

    def paragraphs_on(self, h):
        return [(n, p) for n in self.names for p in paragraphs(self.text[n]) if h in self.links(p)]

    def settled_text(self, kind):
        known = [*self.settled, *((f, 'to be mended yet') for f in self.again)]
        return '\n\n## Settled: judged already, not to be reported again\n\n' + ('\n'.join(
            f'- {", ".join(self.names_of(f))}: {f["problem"]} ({why})' for f, why in known if f['check'] == kind and stands(f, self.text)) or '(nothing)')

    def ask(self, name, step, prompt, schema, judge, fallback, effort=common.REVIEW_EFFORT):
        return self.chapter.step({'ref': f'check_{name}', 'stem': f'{self.chapter.name} check {name}'}, step, prompt, schema, effort, judge, fallback)

    # -------- the checkers

    @staticmethod
    def batches(items, size, most):
        out, total = [], 0
        for x in items:
            if not out or total + size(x) > most:
                out.append([])
                total = 0
            out[-1].append(x)
            total += size(x)
        return out

    def jobs(self, n):
        """[(kind, number, what to look at)] for the n-th check: all of it, then only what has changed."""
        out = []
        if len(self.names) > 1:
            windows, start = [], 0
            while start < len(self.names):
                end, size = start, 0
                while end < len(self.names) and (end == start or size + len(self.text[self.names[end]]) <= REPEATS_CHARS):
                    size += len(self.text[self.names[end]])
                    end += 1
                windows.append(self.names[start:end])
                start = end if end == len(self.names) else max(start + 1, end - 5)
            for w in windows:
                asked = ('repeats', *((x, self.text[x]) for x in w))
                if len(w) > 1 and any(x in self.mine for x in w) and asked not in self.seen:
                    self.seen.add(asked)
                    out.append(('repeats', w))
        place = {h: (b['first'], b['last'], b['father'], h) for h, b in self.blocks.items()}
        if n == 1:
            fresh = {b['hash'] for o in self.mine.values() if o['block']['state'] != 'revise' for b in o['block']['labels'].values()}
            out += [('lost', x) for x in self.batches(sorted(fresh, key=place.get), lambda h: len(self.blocks[h]['quote']), CHECK_CHARS)]
        cited = {h: [x for x in self.paragraphs_on(h) if x[0] in self.mine] for h in self.blocks}
        todo = sorted((h for h, ps in cited.items() if any(('sources', h, *x) not in self.seen for x in ps)),
                      key=lambda h: (self.blocks[h]['father'], place[h]))
        out += [('sources', x) for x in self.batches(
            todo, lambda h: len(self.blocks[h]['quote']) + sum(len(p) for _, p in self.paragraphs_on(h)), CHECK_CHARS)]
        out += [('alone', [x]) for x in self.names if x in self.mine and ('alone', x, self.text[x]) not in self.seen]
        self.seen |= {('sources', h, *x) for h, ps in cited.items() for x in ps} | {('alone', x, self.text[x]) for x in self.mine}
        count = collections.Counter()
        numbered = []
        for kind, what in out:
            count[kind] += 1
            numbered.append((n, kind, count[kind], what))
        return numbered

    def absent(self, texts, tellings):
        return [f'"{t["sentence"][:100]}" is not in the summary of {t["verse"]}' for t in tellings
                if not t['sentence'] or t['sentence'] not in texts.get(t['verse'], '')]

    def look(self, job):
        """What one checker finds: [{check, problem, tellings: [{verse, sentence}]}, with weight, source and evidence if it has them]."""
        n, kind, i, what = job
        prompt = self.chapter.prompts[f'check_{kind}']
        if kind == 'repeats':
            shown = f'{self.kjv(what)}\n\n## The summaries\n\n{self.summaries(self.text, what)}'
        elif kind == 'alone':
            shown = f'{self.kjv(what)}\n\n{self.summaries(self.text, what)}'
        elif kind == 'sources':
            names = [x for x in self.names if any(x == y for h in what for y, _ in self.paragraphs_on(h))]
            shown = f'{self.kjv(names)}\n\n## The commentaries, with what the summaries say of them\n\n' + '\n\n'.join(
                self.commentaries([h]) + '\n\nParagraphs that cite it:\n' + '\n'.join(
                    f'- on {x}{"" if x in self.mine else " (published)"}: {p}' for x, p in self.paragraphs_on(h)) for h in what)
        else:
            near = {v for h in what for v in [*self.near(self.blocks[h]), *(v for n in self.filed(h) for v in self.verses[n])]}
            names = [x for x in self.names if near & set(self.verses[x])]
            shown = (f'{self.kjv(names)}\n\n## The summaries\n\n{self.summaries(self.text, names)}\n\n## The commentaries\n\n{self.commentaries(what)}')

        usable = []  # of the last answer

        def judge(a):
            bad = []
            usable.clear()
            for x in a['findings']:
                f, wrong = finding(x)
                bad += wrong
                if not wrong and (kind == 'lost' or any(t['verse'] in self.mine for t in f['tellings'])):
                    usable.append(f)
            return list(usable), bad

        def finding(x):
            bad = []
            f = {'check': kind, 'problem': x.get('problem', '').strip(), 'tellings': [
                {'verse': label(t['verse'], self.verses), 'sentence': t['sentence'].strip()} for t in x.get('tellings', [])]}
            if kind == 'alone':
                f['tellings'] = [{'verse': what[0], 'sentence': x['sentence'].strip()}]
            if 'weight' in x:
                f['weight'] = x['weight']
            if 'source' in x:
                f |= {'source': bare_hash(x['source']), 'evidence': x['evidence'].strip()}
                if f['source'] not in what:
                    return f, [f'{x["source"]} is none of these commentaries']
                if not places(f['evidence'], self.blocks[f['source']]['quote']):
                    bad.append(f'the evidence is not word for word in #c-{f["source"]}: "{f["evidence"][:100]}"')
            if kind == 'lost':
                verse = label(x['verse'], self.verses)
                f |= {'verse': verse, 'problem': f'told at no verse; it belongs at {verse}: {x["view"].strip()}'}
                if f['verse'] not in self.filed(f['source']):
                    bad.append(f'#c-{f["source"]} is not filed on {f["verse"]}, or that has no summary that can be changed')
            elif not f['tellings']:
                bad.append('a finding without a sentence')
            if kind == 'repeats' and len({t['verse'] for t in f['tellings']}) < 2:
                bad.append('a repeat needs tellings at two verses')
            return f, bad + self.absent(self.text, f['tellings'])
        got = self.ask(f'{kind}_{n}_{i}', 'check', f'{prompt}\n{shown}{self.settled_text(kind)}\n', CHECK_SCHEMAS[kind], judge,
                       lambda message: {'failed': message, 'usable': list(usable)}, 'medium' if kind == 'alone' else common.REVIEW_EFFORT)
        if isinstance(got, dict):
            self.log['failed'].append(f'{kind}_{n}_{i}: {got["failed"]}')
            got = got['usable']
        return [self.as_it_stands(f, self.text) for f in got]

    @staticmethod
    def as_it_stands(f, texts):
        return {**f, 'cited': words_citing(f['source'], texts[f['verse']])} if f['check'] == 'lost' else f

    def near(self, b):
        """The verses of a commentary's range, as far as the chapter goes, with two on either side."""
        inside = [v for v in self.bible.order if b['first'] <= v <= b['last'] and v[0] == self.chapter.number]
        return self.bible.around(inside[0], inside[-1], 2)

    # -------- mending

    def names_of(self, f):
        return list(dict.fromkeys([f['verse']] if f['check'] == 'lost' else [t['verse'] for t in f['tellings']]))

    def needed(self, f, texts):
        """The commentaries an editor has to read for a finding."""
        out = [f['source']] if 'source' in f else []
        for t in f['tellings']:
            out += [h for p in paragraphs(texts[t['verse']]) if t['sentence'] in p for h in self.links(p)]
        return [h for h in dict.fromkeys(out) if h in self.blocks]

    def shares(self, found):
        """The findings shared out among editors who work side by side: no two have a verse in common. Each share is a list of
        parts, for one after the other, that keep within what an editor can read."""
        size = lambda fs: sum(len(self.blocks[h]['quote']) for h in {h for f in fs for h in self.needed(f, self.text)})
        groups = []
        for f in found:
            names, hit = set(self.names_of(f)), [g for g in groups if g[0] & set(self.names_of(f))]
            groups = [g for g in groups if g not in hit] + [(names.union(*(g[0] for g in hit)), [x for g in hit for x in g[1]] + [f])]
        order = {n: i for i, n in enumerate(self.names)}
        first = lambda f: min(order[n] for n in self.names_of(f))
        out = []
        for _, fs in sorted(groups, key=lambda g: min(order[n] for n in g[0])):
            fs = sorted(fs, key=first)
            if out and len(out[-1]) == 1 and size(out[-1][0] + fs) <= EDIT_CHARS and len(out[-1][0] + fs) <= EDIT_FINDINGS:
                out[-1][0].extend(fs)
                continue
            parts = [[]]
            for f in fs:
                if parts[-1] and (size(parts[-1] + [f]) > EDIT_CHARS or len(parts[-1]) == EDIT_FINDINGS):
                    parts.append([])
                parts[-1].append(f)
            out.append(parts)
        return out

    def edited(self, texts, edits):
        """(the texts with the edits made, what is wrong with them)."""
        named = [(label(e['verse'], self.verses), e) for e in edits]
        new, bad = dict(texts), [f'{e["verse"]} has no summary here that can be changed' for n, e in named if n not in self.mine or n not in texts]
        for n in texts:
            here = [e for x, e in named if x == n]
            if not here or n not in self.mine:
                continue
            new[n], wrong = apply_edits(texts[n], here)
            o = self.mine[n]
            if not wrong:
                wrong = self.chapter.proposal(o['block'], new[n], o['proposal']['counted'], here)[1]
                wrong += [f'#c-{h} was not linked there before' for h in dict.fromkeys(self.links(new[n]))
                          if h not in self.first[n] and h not in self.lost]
            bad += [f'{n}: {x}' for x in wrong]
        return new, bad

    def listed(self, found, decisions=()):
        out = []
        for i, f in enumerate(found, 1):
            out.append(f'{i}. [{f["check"]}{", " + f["weight"] if "weight" in f else ""}] {f["problem"]}')
            out += [f'   - {t["verse"]}: {t["sentence"]}' for t in f['tellings']]
            if 'source' in f:
                out.append(f'   - the commentary, #c-{f["source"]}: "{f["evidence"]}"')
            out += [f'   EDITOR: {d["decision"]}. {d["reason"]}' + (f' Told in full at {label(d["told_at"]["verse"], self.verses)}: {d["told_at"]["sentence"]}'
                                                                 if d['decision'] == 'fix' and d['told_at']['sentence'].strip() else '')
                    for d in decisions if d['finding'] == i]
            if decisions and all(d['finding'] != i for d in decisions):
                out.append('   EDITOR: nothing yet. The script refused the edits for this one, so none were made, and it is still open. '
                           'See that no other edit or reason here rests on it.')
        return '\n'.join(out)

    def mend(self, job):
        """(the new texts of a share's verses, [(finding, why it was rejected)], the findings left open, those without usable edits)."""
        n, i, parts = job
        names = [x for x in self.names if any(x in self.names_of(f) for fs in parts for f in fs)]
        texts, rejected, left, undone = {x: self.text[x] for x in names}, [], [], []
        for part, found in enumerate(parts, 1):
            found = [self.as_it_stands(f, texts) for f in found if f['check'] == 'lost' or stands(f, texts)]  # after the part before
            if not found:
                continue
            new, decisions, no_edits = self.mend_part(f'edit_{n}_{i}_{part}', found, {x: texts[x] for x in names if any(x in self.names_of(f) for f in found)})
            texts |= new
            undone += no_edits
            for d in decisions:  # by what stands in the end: a reviewer may have mended what was rejected, or undone what was mended
                f = found[d['finding'] - 1]
                if stands(f, texts):
                    if d['decision'] == 'reject':
                        rejected.append((f, d['reason'].strip()))
                    else:
                        left.append(f)
        return texts, rejected, left, [self.as_it_stands(f, texts) for f in undone]  # more may be said there now, but not of this

    def mend_part(self, name, found, texts):
        """(the texts as edited and approved; the editor's decisions; the findings, each with why, for which nothing was done)."""
        last = {}

        def judge(a):
            last['answer'] = a
            return a, self.edit_faults(a, found, texts)
        a = self.ask(name, 'edit', f'{self.chapter.prompts["check_edit"]}\n{self.kjv(texts)}\n\n## The summaries\n\n{self.summaries(texts, texts)}\n\n'
                     f'## The findings\n\n(All the edits for one `alone` finding together may add at most {CLEARER_WORDS} words; the script refuses more.)\n\n'
                     f'{self.listed(found)}\n\n## The commentaries\n\n'
                     f'{self.commentaries(h for f in found for h in self.needed(f, texts))}\n', CHECK_EDIT_SCHEMA,
                     judge, lambda message: {'failed': message, **last})
        undone = []
        if 'failed' in a:
            a, wrong = self.sound_part(a.get('answer') or {'decisions': [], 'edits': []}, found, texts)
            undone = [{**found[i - 1], 'why': why} for i, why in sorted(wrong.items())]
        disputed = {x for d in a['decisions'] if d['decision'] == 'reject' and found[d['finding'] - 1].get('weight') == 'misleads'
                    for x in self.names_of(found[d['finding'] - 1])}
        if not a['edits'] and not disputed:
            return texts, a['decisions'], undone
        new = self.reviewed(name, found, a['decisions'], texts, self.edited(texts, a['edits'])[0], disputed)
        if new is None:
            return texts, [], undone + [{**found[d['finding'] - 1], 'why': 'no reviewer approved the edits'} for d in a['decisions']]
        return new, a['decisions'], undone

    def tied(self, a, found, texts):
        """The numbers of the findings, and any others in the answer, in groups: those that quote, edit or point to the same paragraph
        are together, for a cut, a repair or a decision may rest on what another does there."""
        def spot(verse, words):
            verse = label(verse, self.verses)
            ps = list(enumerate(paragraphs(texts.get(verse, ''))))
            return {(verse, i) for i, p in ps if words.strip() in p} or {(verse, i) for i, _ in ps}  # not found: anywhere in the summary
        spots = {i: set() for i in range(1, len(found) + 1)}
        for i, f in enumerate(found, 1):
            for t in f['tellings']:
                spots[i] |= spot(t['verse'], t['sentence'])
        for d in a['decisions']:
            told = d['told_at']
            spots.setdefault(d['finding'], set()).update(spot(told['verse'], told['sentence']) if told['sentence'].strip() else ())
        for e in a['edits']:
            spots.setdefault(e['finding'], set()).update(spot(e['verse'], e['old']))
        groups = []
        for i, here in spots.items():
            hit = [g for g in groups if g[1] & here]
            groups = [g for g in groups if g not in hit] + [({i}.union(*(g[0] for g in hit)), here.union(*(g[1] for g in hit)))]
        return [numbers for numbers, _ in groups]

    def sound_part(self, a, found, texts):
        """What can be used of an answer that was refused: (the answer on the groups of findings with nothing wrong in them,
        {the number of each other finding: why it has no edits, in words for the owner})."""
        def only(numbers):
            return {k: [x for x in a[k] if x['finding'] in numbers] for k in ('decisions', 'edits')}

        def refuse(numbers, bad):
            for i in numbers & set(range(1, len(found) + 1)):
                own = [x for x in bad if not re.match(rf'finding (?!{i}\b)\d', x)]  # the numbers mean nothing outside this answer
                said = '; '.join(re.sub(r'^finding \d+:? ', '', x).split(': say no more')[0] for x in own or bad)[:300]
                wrong[i] = (f'the script refused the edits ({said})' if own else
                            f'its edits belong together with those for another finding on the same paragraph, which the script refused ({said})')
        kept, wrong = set(), {}
        for g in self.tied(a, found, texts):
            if bad := self.edit_faults(only(g), found, texts, g):
                refuse(g, bad)
            else:
                kept |= g
        if wrong:  # a rejection may rest on an edit that is not made now ("told by the edit for finding 2"); a lost view quotes no paragraph
            for d in only(kept)['decisions']:
                if d['decision'] == 'reject' and (found[d['finding'] - 1]['check'] == 'lost' or re.search(r'\bfindings? \d', d['reason'], re.I)):
                    kept.discard(d['finding'])
                    wrong[d['finding']] = 'it was rejected, but perhaps because of edits that the script refused'
        if kept and (bad := self.edit_faults(only(kept), found, texts, kept)):  # nothing is used that was not tested as a whole
            refuse(kept, bad)
            kept = set()
        return only(kept), wrong

    def edit_faults(self, a, found, texts, numbers=None):
        """What is wrong with an editor's answer on all the findings, or on those with these numbers."""
        times = collections.Counter(d['finding'] for d in a['decisions'])
        bad = [f'finding {i}: decided {times[i]} times' for i in numbers or range(1, len(found) + 1) if times[i] != 1]
        bad += [f'there is no finding {i}' for i in {*times, *(e['finding'] for e in a['edits'])} if not 1 <= i <= len(found)]
        new, wrong = self.edited(texts, a['edits'])
        if bad:
            return bad + wrong
        count = lambda x: len(plain(x).split())
        for d in a['decisions']:
            f, edits = found[d['finding'] - 1], [e for e in a['edits'] if e['finding'] == d['finding']]
            if d['decision'] == 'reject':
                bad += [f'finding {d["finding"]} is rejected, but has an edit'] if edits else []
            elif f['check'] == 'repeats' and not wrong and (not d['told_at']['sentence'].strip()
                                              or d['told_at']['sentence'].strip() not in new.get(label(d['told_at']['verse'], self.verses), '')):
                bad.append(f'finding {d["finding"]}: its "told_at" sentence is not in the summary of {d["told_at"]["verse"]} as your edits leave it')
            elif f['check'] == 'alone' and (more := sum(count(e['new']) - count(e['old']) for e in edits)) > CLEARER_WORDS:
                bad.append(f'finding {d["finding"]}: what is unclear is mended by rewording or cutting, and these edits add {more} words, '
                           f'where {CLEARER_WORDS} at most are allowed: say no more than the summary did, take the sentence out, or reject the finding')
        if any(d['decision'] == 'fix' for d in a['decisions']) != bool(a['edits']):
            bad.append('findings are fixed by edits, and only then are there edits')
        return wrong + bad

    def reviewed(self, name, found, decisions, before, new, disputed):
        """The texts as fresh reviewers approve them, or None if they never do. `disputed`: where the editor rejected a grave finding."""
        history, told = [], {label(d['told_at']['verse'], self.verses) for d in decisions if d['decision'] == 'fix'}
        for r in range(1, MAX_EDITS + 2):
            changed = [x for x in before if new[x] != before[x] or x in disputed]
            if not changed:
                return new
            touched_links = [h for x in changed for a, b in ((before[x], new[x]), (new[x], before[x]))
                             for p in paragraphs(a) if p not in paragraphs(b) for h in self.links(p)]
            prompt = (f'{self.chapter.prompts["check_review"]}\n{self.kjv(before)}\n\n## The findings, and what the editor decided\n\n'
                      f'{self.listed(found, decisions)}\n\n## BEFORE\n\n{self.summaries(before, changed)}\n\n## AFTER\n\n{self.summaries(new, changed)}\n\n'
                      f'## Unchanged, where a point is said to stand\n\n{self.summaries(new, [x for x in before if x in told and x not in changed]) or "(none)"}'
                      f'\n\n## The commentaries of the changed paragraphs and of the findings\n\n'
                      f'{self.commentaries([*touched_links, *(h for f in found for h in self.needed(f, before))])}\n'
                      + ('\n# HISTORY: earlier reviewers of these edits\n' + '\n'.join(history) + '\n' if history else ''))

            def judge(a):
                bad = [] if a['reason'].strip() else ['"reason" is missing']
                if a['decision'] == 'approve':
                    return a, bad + (['"approve", but there are edits: which is it?'] if a['edits'] else [])
                after, wrong = self.edited(new, a['edits'])
                return a, bad + (wrong or ([] if after != new else ['"edit", but "edits" changes nothing']))
            a = self.ask(name, f'review {r}', prompt, CHECK_REVIEW_SCHEMA, judge, lambda message: {'failed': message})
            if 'failed' in a:
                return None
            if a['decision'] == 'approve':
                return new
            if r <= MAX_EDITS:
                new = self.edited(new, a['edits'])[0]
                history.append(f'- A reviewer changed it:{edits_shown(a["edits"])}\n  Reason: {a["reason"].strip()}')
        return None

    # -------- all of it

    def run(self):
        """0 with the outcomes' texts as the check leaves them, or the exit code of the chapter."""
        name, each = self.chapter.name, lambda fn, jobs: self.chapter.claude.each(fn, jobs, self.chapter.jobs)
        for n in range(1, CHECK_ROUNDS + 2):
            jobs = self.jobs(n)
            got = each(self.look, jobs)
            if code := self.chapter.stopped([f'{name} check {kind}_{n}_{i}' for n, kind, i, _ in jobs], got):
                return code
            found, once = [], set()
            again = [{k: x for k, x in f.items() if k != 'why'} for f in self.again if stands(f, self.text)]
            for f in (*again, *(f for fs in got for f in fs)):  # two windows may report the same repeat
                key = json.dumps([f['check'], '' if f['check'] == 'repeats' else f['problem'], sorted((t['verse'], t['sentence']) for t in f['tellings'])])
                if key not in once:
                    once.add(key)
                    found.append(f)
            self.lost |= {f['source'] for f in found if f['check'] == 'lost'}
            count = collections.Counter(f['check'] for f in found if f not in again)
            self.log['rounds'].append({**{k: count[k] for k in CHECKS}, **({'again': len(again)} if again else {}), **({} if jobs else {'unread': True})})
            say(f'{name}: check {n}: {round_told(self.log["rounds"][-1])}')
            self.again = []
            if not found or n > CHECK_ROUNDS:
                self.log['left'] += found
                break
            shares = [(n, i, parts) for i, parts in enumerate(self.shares(found), 1)]
            got = each(self.mend, shares)
            if code := self.chapter.stopped([f'{name} check edit_{n}_{i}' for n, i, _ in shares], got):
                return code
            for texts, rejected, left, undone in got:
                if undone:
                    say(f'{name}: {len(undone)} findings not applied, {"for another editor" if n < CHECK_ROUNDS else "left open"}: '
                        + '; '.join(dict.fromkeys(f['why'] for f in undone))[:600])
                if n < CHECK_ROUNDS:
                    self.again += undone
                else:
                    left = left + undone
                self.log['changed'] += sum(len(set(paragraphs(self.text[x])) - set(paragraphs(t))) for x, t in texts.items())
                self.text |= texts
                self.log['rejected'] += len(rejected)
                self.log['left'] += left
                self.settled += [(f, f'rejected: {why}') for f, why in rejected] + [(f, 'left for the owner') for f in left]
        self.log['touched'] = [o['block']['stem'] for n, o in self.mine.items() if self.text[n] != o['proposal']['text']]
        self.take_over()
        return 0

    def take_over(self):
        """Give the outcomes the texts as they are here."""
        self.log['left'] = [f for f in self.log['left'] if stands(f, self.text)]
        for n, o in self.mine.items():
            if self.text[n] != o['proposal']['text']:
                o['proposal'] = self.chapter.proposal(o['block'], self.text[n], o['proposal']['counted'])[0]
                common.write_atomic(self.chapter.dir / f'draft_{o["block"]["ref"]}.md', self.text[n] + '\n')


# ---------------------------------------------------------------- publish

class Apply(common.Apply):
    def settle(self):
        """({file: new text} for what can be published); the other outcomes become stale or are left."""
        blocks, now = chapter_blocks(self.chapter.book, self.chapter.number), {}
        approved = [o for o in self.outcomes if o['status'] == 'approved']
        for o in approved:
            u = o['block']
            if set_hash(covering(blocks, u['verses'])) != u['covering_hash'] or self.disk(u['file']) != u['was']:
                o['status'], o['notes'] = 'stale', ['its commentaries or its file changed while this ran: nothing was done; run again']
        if stale := [o['block']['stem'] for o in approved if o['status'] == 'stale']:
            for o in approved:  # the check may have cut a point from it because the other tells it
                if o['status'] == 'approved' and o['block']['stem'] in (self.chapter.checked or {}).get('touched', []):
                    o['status'], o['notes'] = 'stale', [f'it was checked beside {stale[0]}, which changed while this ran: nothing was done; run again']
        for o in [o for o in approved if o['status'] == 'approved']:
            u, p = o['block'], o['proposal']
            if not p['text']:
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
        for i, why in held_back(self.outcomes, self.chapter.afresh).items():
            o = self.outcomes[i]
            o['status'], o['notes'] = 'left', [why]
            now.pop(o['block']['file'], None)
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
        journal['check'] = self.chapter.checked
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
