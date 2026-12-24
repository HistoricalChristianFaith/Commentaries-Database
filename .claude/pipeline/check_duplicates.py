#!/usr/bin/env python3
"""Find one father's same passage filed twice where the filings overlap, a chapter at a time (see README.md).

    python3 .claude/pipeline/check_duplicates.py "<Book>" <5 | 5-8 | all> [--jobs N] [--dry-run] [--no-apply] [--model M]

1. READ    one agent per father reads his blocks whose filings overlap, and proposes a new arrangement for each
           passage that is there twice (the same words, or another translation of them).
2. REVIEW  a fresh adversarial reviewer per proposal approves, edits or denies it; an edit goes to another one.
3. APPLY   this script applies the approved ones and makes one commit per chapter. It never pushes.

The same command resumes after a stop. Exit: 0 done, 1 something failed or was not applied, 2 usage or refusal,
3 plan usage limit, 130 interrupted.
"""
import collections
import datetime
import difflib
import functools
import html
import json
import os
import re
import sys
import unicodedata
import urllib.parse
from pathlib import Path

import check_filing
import common
from common import ToolError, bible, cv, find_span, finish, norm, parse_block, parse_range, put, say, sha16, target_problems

PACKET_CHARS = 300_000  # quote text per read job, unless one group is larger
SAME = {'the same text', 'an excerpt of this text', 'a longer version, with all of this text'}  # of common.relation
LOST_WORDS = 6          # a run of this many words of a block found in no resulting block is reported
WORDINGS = 15           # differences of wording listed for a filing
REVISED = 0.72          # two copies that share fewer of their runs of four words are taken for a translation and its revision
SITE = 'https://historicalchristian.faith/'
PAGE_HAS, PAGE_HAS_MOST, PAGE_HAS_NOT = 'the page has this text', 'the page has most of it', 'the page has other wording'

STRINGS = {'type': 'array', 'items': {'type': 'string'}}
ARRANGEMENT = {
    'filings': {'type': 'array', 'items': {
        'type': 'object', 'additionalProperties': False, 'required': ['from', 'starts_with', 'ends_with', 'targets'],
        'properties': {'from': {'type': 'string'}, 'source_file': {'type': 'string'}, 'starts_with': {'type': 'string'},
                       'ends_with': {'type': 'string'}, 'source_title': {'type': 'string'}, 'targets': STRINGS}}}}
READ_SCHEMA = {'type': 'object', 'additionalProperties': False, 'required': ['blocks', 'proposals'], 'properties': {
    'blocks': {'type': 'array', 'items': {
        'type': 'object', 'additionalProperties': False, 'required': ['id', 'about', 'same_as'],
        'properties': {'id': {'type': 'string'}, 'about': {'type': 'string'}, 'same_as': STRINGS}}},
    'proposals': {'type': 'array', 'items': {
        'type': 'object', 'additionalProperties': False, 'required': ['blocks', 'reason', 'filings'],
        'properties': {'blocks': STRINGS, 'reason': {'type': 'string'}, 'leave': {'type': 'boolean'}, **ARRANGEMENT}}}}}
REVIEW_SCHEMA = {'type': 'object', 'additionalProperties': False, 'required': ['lost', 'reason', 'decision'],
                 'properties': {'lost': {'type': 'string'}, 'reason': {'type': 'string'},
                                'decision': {'enum': ['approve', 'edit', 'deny']}, **ARRANGEMENT}}


# ---------------------------------------------------------------- the Writings-Database

DROPPED = re.compile(r'<!--.*?-->|<(script|style|title|head|h[1-6])\b[^>]*>(.*?)</\1\s*>|<section class="notes">.*?(?:</section>|\Z)',
                     re.S | re.I)
# A note's number or letter, but not a raised letter that is part of a word (M<sup>c</sup>Crindle) or of "fol. 48<sup>a</sup>"
FOOTNOTE = re.compile(r'<sup\b[^>]*>\s*<a\b[^>]*>\s*[\[(]?(?:\d+[a-z]?|[a-z*\u2020\u2021\u00a7])[\])]?\s*</a>\s*</sup>'
                      r'|<sup\b[^>]*>\s*[\[(]?(?:\d+[a-z]?|[*\u2020\u2021\u00a7])[\])]?\s*</sup>'
                      r'|(?<!\d)<sup\b[^>]*>\s*[\[(]?[a-z][\])]?\s*</sup>(?![^\W\d_])'
                      r'|<a\b[^>]*href="#(?:fn|_ftn|note)[^>]*>.*?</a>', re.S | re.I)
PARAGRAPH = re.compile(r'</?(?:p|div|blockquote|hr|table|tr|li|ul|ol|section|article|body|t[dh])\b[^>]*>', re.I)
# "1 Cor.", "2 St. Peter", "12 Apostles": here the number belongs to the text
BOOK = (r'(?:[1-4]\.?[\])]?\s+(?:St\.? )?(?i:Sam(?:uel)?|Ki(?:n(?:gs?|gdoms)?)?|Kgs|Kgdms|Clem(?:ent)?|En(?:och)?|Bar(?:uch)?|Reg(?:n|um)?|Chr(?:on(?:icles)?)?|Par(?:al(?:ipomenon)?)?|Esd(?:ras)?|'
        r'Mac(?:c(?:abees)?|h(?:abees)?)?|Cor(?:inthians)?|Th(?:es(?:s(?:alonians)?)?)?|Ti(?:m(?:othy)?)?|Pe(?:t(?:er)?)?|Pt|Jn|Jo(?:hn)?)(?![^\W\d_])|12\s+Apostles\b)')
# The print's own numbers: [327], [p. 327], (p. 92), |327, [xiv.], [ii. 43], [[108]]; not in "Ps 44 [45]:6"
ROMAN = r'(?!l\b)(?=[ivxl])(?:x[lc]|l?x{0,3})(?:i[xv]|v?i{0,3})'
PAGE_NUMBER = re.compile(rf'(?<![\w:])(?<!\d )(?<!Psalm )(?<!Psalms )(?<!Ps\. )(?<!\b[ivx]\. )(?!\[{BOOK})'
                         rf'(?:\[+(?:p\. ?)?(?:\d+|{ROMAN})(?:\. ?\d+)?\.?\]+(?!:|[.,]?\d)|\(p\. ?\d+\))|(?<!\d)\|\d+')
# At the start of a paragraph: "12. ", "12. -- ", "[\u00a71] " before its first word, and "Ver. 16." or "Verses 3, 4."; also
# "SECTION XII." on a line of its own. Existing blocks leave these out, but keep "(Ver. 16)".
LABEL = re.compile(rf'^[ \t]*(?:(?:SECTION|CHAPTER) [IVXLC\d]+\.?[ \t]*$'
                   rf'|(?![\[(]?{BOOK})[\[(]?(?:\u00a7 ?)?\d+[\])]?\.?[\])]?(?:\s*[-\u2013\u2014]+\s*|\s+)(?=[^\w\s]?[^\W\da-z])'
                   r'|Ver(?:s|se|ses)?\.? ?\d[\dl]*(?:[ ,\-\u2013&]+(?:and )?\d[\dl]*)*(?:[.,:][ \t]*|[ \t]+(?=["\u201c])))', re.M)


def drop(m):
    """What stands for a dropped element: a break, and what follows a blank line in a "heading" (some pages have the
    beginning of a sermon in theirs)."""
    rest = re.split(r'\n\s*\n', (m[2] or '').strip(), maxsplit=1)[1:] if (m[1] or '').lower().startswith('h') and m[1].lower() != 'head' else []
    return '<p>' + (rest[0].replace('\n\n', '<p>') + '<p>' if rest and len(rest[0]) > 100 else '')


def page_text(page):
    """The text of a Writings-Database page as blocks have it: no headings, notes, note marks, page numbers or labels of
    sections and verses, and a blank line between paragraphs."""
    t = re.sub(r'\s+', ' ', FOOTNOTE.sub('\0', DROPPED.sub(drop, page)))
    t = PARAGRAPH.sub('\n\n', re.sub(r'(?i)<br\b[^>]*>', '\n', t))
    t = html.unescape(re.sub(r'<[/!a-zA-Z][^>]*>', '', t)).replace('\xa0', ' ')
    t = re.sub(r'(?<=\w)\0+(?=[\w(\[\u201c\u2018])', ' ', t).replace('\0', '')  # two words with only a note's mark between them
    t = re.sub(rf' ?(?:{PAGE_NUMBER.pattern})(?=[\s,.;:!?)]|\Z)', '', t)
    t = LABEL.sub('', PAGE_NUMBER.sub(' ', t))
    t = re.sub(r' *\n *', '\n', re.sub(r'[ \t]+', ' ', t))
    return re.sub(r'\n{3,}', '\n\n', t).strip()


@functools.lru_cache(maxsize=50)
def source_text(path):
    data = Path(path).read_bytes()
    try:
        return page_text(data.decode('utf-8'))
    except UnicodeDecodeError:
        return page_text(data.decode('cp1252', 'replace'))


def plain_words(text):
    return re.findall(r'\w+', unicodedata.normalize('NFKC', text).lower())


@functools.lru_cache(maxsize=300)
def page_runs(path):
    """Hashes of the runs of four words on a page."""
    w = plain_words(source_text(path))
    return frozenset(map(hash, zip(*(w[i:] for i in range(4)))))


def on_page(block):
    """Whether the page a block is linked to has the block's words; '' if there is no such page to look at."""
    path = common.writings_path(block['url'])
    runs = list(zip(*(plain_words(block['quote'])[i:] for i in range(4))))
    if not path.lower().endswith(('.html', '.htm')) or not runs:
        return ''
    share = sum(hash(r) in page_runs(path) for r in runs) / len(runs)
    return PAGE_HAS if share > 0.9 else PAGE_HAS_MOST if share > 0.5 else PAGE_HAS_NOT


def ours(block, father):
    """A block linked to a page in the father's own folder (a catena's quotations link to the compiler's), in its words."""
    name = common.nfc(urllib.parse.unquote(urllib.parse.unquote(block['url']))).partition('file=')[2]
    return block['url'].startswith(SITE) and name.startswith(father + '/') and on_page(block) != PAGE_HAS_NOT


def source_path(father, given):
    """The page an agent names, if it is one in this father's own folder of the Writings-Database; else None."""
    db = common.writings_db()
    if not db or not given.strip():
        return None
    folder = db / father
    want = common.nfc(os.path.normpath(db / given.strip()))
    # Looked up in the listing, so that the url gets the file's name exactly as it is spelt.
    found = next((f for f in folder.rglob('*') if common.nfc(str(f)) == want and f.suffix.lower() in ('.html', '.htm')), None)
    return str(found) if found and found.is_file() and found.resolve().is_relative_to(folder.resolve()) else None


def is_page(url, path):
    return common.nfc(common.writings_path(url)) == common.nfc(path)


def source_url(path):
    name = common.nfc(str(Path(path).relative_to(common.writings_db())))
    return f'{SITE}by_father.php?file=' + urllib.parse.quote(urllib.parse.quote(name), safe='')


@functools.lru_cache(maxsize=None)
def cited(father, path):
    """The fields, quote aside, of this father's blocks taken from a page, the commonest first."""
    found = collections.Counter()
    name = urllib.parse.quote(urllib.parse.quote(common.nfc(Path(path).stem)))[:20]
    for f in (common.ROOT / father).glob('*.toml'):
        text = common.read_text(f)
        if f.name != 'metadata.toml' and name in text:
            for c in (parse_block(b, f) for b in common.split_blocks(text)[1]):
                if is_page(c.get('source_url'), path):
                    found[json.dumps({k: v for k, v in c.items() if k != 'quote'})] += 1
    return [json.loads(x) for x, _ in found.most_common()]


def fields_of(block):
    return {k: v for k, v in parse_block(block['raw']).items() if k != 'quote'}


def new_block(quote, fields):
    raw = "[[commentary]]\nquote='''\nx\n'''\n" + ''.join(
        f'{k}={json.dumps(v, ensure_ascii=False)}\n'.replace('\x7f', '\\u007F') for k, v in fields.items())
    return common.replace_quote(raw, quote).rstrip()


# ---------------------------------------------------------------- arrangements

def verses(stems):
    """The verses that filings of one book cover."""
    out = set()
    for book, a, b in map(parse_range, stems):
        out.update(bible(book).around(a, b, 0))
    return out


def ranges(book, vs):
    """'5:1-3, 5:6' for a set of verses."""
    order, out = bible(book), []
    for v in sorted(vs):
        if out and order.index[out[-1][1]] + 1 == order.index[v] and out[-1][1][0] == v[0]:
            out[-1][1] = v
        else:
            out.append([v, v])
    return ', '.join(cv(a) + (f'-{b[1]}' if b != a else '') for a, b in out)


def named(reason, book, filings):
    """The verses that a reason speaks of, as 5:3, 5:3-5 or 5_3. A mention of a block's filing ("B02 at 4:3-9") is none:
    a range that is one of the filings, or a verse that is one and follows a label or a word like "at"."""
    out = set()
    for m in re.finditer(r'(\d+)[:_](\d+)(?:\s*[-\u2013]\s*(?:(\d+)[:_])?(\d+))?', reason):
        a = int(m[1]), int(m[2])
        b = (int(m[3] or m[1]), int(m[4])) if m[4] else a
        if (a, b) in filings and (a != b or re.search(r'(?:\bB\d+\W*|\b(?:at|under|filed|filing|on|to)\W*(?:[\w ]+ )?)$', reason[:m.start()])):
            continue
        out |= {v for v in bible(book).order if a <= v <= b}
    return out


def stretch(text, starts, ends):
    """((where a stretch of a text starts, where it ends), what is wrong)."""
    first = find_span(text, starts, True) if starts else (0, 0)
    last = find_span(text, ends, True) if ends else (len(text), len(text))
    bad = [f'"{k}" must be there exactly once, copied word for word (without headings, note marks or section numbers): "{x}" is not'
           for k, x, at in (('starts_with', starts, first), ('ends_with', ends, last)) if at is None]
    if bad:
        return None, bad
    a, z = first[0], last[1]
    if last[0] < a or z < first[1]:
        return None, ['"ends_with" comes before "starts_with"']
    while a and text[a - 1] in '"\'\u201c\u2018([':  # marks that belong to the first and last words
        a -= 1
    while z < len(text) and text[z] in '.,;:!?\u2026"\'\u201d\u2019)]':
        z += 1
    return (a, z), []


def clean(a, blocks):
    """The proposal in an answer, tidied."""
    return {'blocks': sorted(blocks, key=lambda k: (len(k), k)), 'leave': bool(a.get('leave')), 'filings': [
        {'from': f['from'].strip(), 'source_file': (f.get('source_file') or '').strip(),
         'source_title': (f.get('source_title') or '').strip(),
         'starts_with': f['starts_with'].strip(), 'ends_with': f['ends_with'].strip(),
         'targets': [common.tidy_range(t) for t in f['targets']]} for f in a.get('filings') or []],
        'reason': (a.get('reason') or '').strip()}


def cut_filing(f, group):
    """({the text of one filing of a proposal, the block it makes, where it was cut from}, what is wrong)."""
    starts, ends = f['starts_with'], f['ends_with']
    if f['from'] in group['labels']:
        b = group['labels'][f['from']]
        text, origin = b['quote'], f['from']
    elif f['from'] != 'source':
        return None, [f'"from" must be one of {", ".join(group["labels"])}, or "source"']
    else:
        origin = source_path(group['father'], f['source_file'])
        if not origin:
            return None, [f'"source_file" must be an html page in {group["father"]}\'s own folder of the Writings-Database: '
                          f'"{f["source_file"]}" is not']
        starts, ends = page_text(starts), page_text(ends)  # may have been copied with a tag or a note mark
        if not starts or not ends:
            return None, ['a stretch of the source needs both "starts_with" and "ends_with"']
        text = source_text(origin)
    at, bad = stretch(text, starts, ends)
    if bad:
        return None, bad
    quote = text[slice(*at)].strip()
    if f['from'] != 'source':
        raw = b['raw'] if quote == text else common.replace_quote(b['raw'], quote)
        if f['source_title'] and not b['title'].strip():
            raw = common.set_title(raw, f['source_title'])
    else:
        mine = [x for x in map(fields_of, group['labels'].values()) if is_page(x.get('source_url'), origin)]
        known = mine + cited(group['father'], origin)
        titles = {x.get('source_title') for x in known} - {None, ''}
        title = f['source_title'] or (titles.pop() if len(titles) == 1 else known[0].get('source_title') if known else '')
        if not title:
            return None, ['"source_title" is needed']
        fields = {'source_url': (known[0]['source_url'] if known else source_url(origin)).split('#')[0], 'source_title': title,
                  **{k: v for k, v in (known[0] if known else {}).items()  # a note on the author, say, if all from there have it
                     if k not in ('source_url', 'source_title') and all(x.get(k) == v for x in known)}}
        raw = new_block(quote, fields)
    return {'quote': quote, 'raw': raw, 'origin': origin, 'at': at, 'whole': quote == text,
            'before': text[max(0, at[0] - 200):at[0]], 'after': text[at[1]:at[1] + 200]}, []


def titles(p, group):
    """(titled blocks of the set that no filing uses, untitled blocks that a filing uses without giving them a title)."""
    labels, used = group['labels'], {f['from'] for f in p['filings']}
    return ([k for k, b in labels.items() if k not in used and b['title'].strip()],
            [k for k, b in labels.items() if not b['title'].strip() and any(f['from'] == k and not f['source_title'] for f in p['filings'])])


def title_doubt(p, group):
    going, bare = titles(p, group)
    return (f'{", ".join(going)} has a source title and goes, while {", ".join(bare)} stays without one: keep the titled copy if nothing of '
            f'substance is lost by it, or give {", ".join(bare)} a "source_title" from it, true of the whole text kept; if neither is '
            'right, answer the same again') if going and bare else ''


def arrange(p, group):
    """([the blocks a proposal results in], what is wrong with it). One that `stays` is a block of the set left just as it is;
    one that is `in_place` keeps its text and filing, and at most gets a title."""
    out, bad, labels = [], [], group['labels']
    book = parse_range(group['stem'])[0]
    if not p['reason']:
        bad.append('"reason" is missing')
    if not p['filings']:
        bad.append('"filings" is empty: that would leave no block')
    for n, f in enumerate(p['filings'], 1):
        wrong = target_problems(f['targets'])
        wrong = wrong or [f'"{t}" is in another book: this tool adds no such filings' for t in f['targets'] if parse_range(t)[0] != book]
        b = labels.get(f['from'])
        if b and f['source_title'] and b['title'].strip() not in ('', f['source_title']):
            wrong = wrong + [f'"source_title": {f["from"]} has a title of its own, which stays']
        elif b and f['source_title'] and not b['title'].strip() and not titles(p, group)[0]:
            wrong = wrong + ['"source_title" is only for a source cut, or for an untitled block when a titled one of the set is taken out']
        made, more = cut_filing(f, group)
        bad += [f'filing {n}: {x}' for x in wrong + more]
        if not wrong and not more:
            out += [{**made, 'n': n, 'stem': t, 'file': f'{group["father"]}/{t}.toml',
                     'in_place': (here := made['whole'] and bool(b) and b['stem'] == t), 'stays': here and made['raw'] == b['raw']}
                    for t in f['targets']]
    if bad:
        return out, bad
    if len([r for r in out if r['stays']]) == len(out) == len(labels):
        return out, ['this changes nothing']
    for i, r in enumerate(out):
        for s in out[i + 1:]:
            if common.overlap(r['stem'], s['stem']):
                rel = common.relation(r['quote'], s['quote'])
                if r['origin'] == s['origin'] and r['at'][0] < s['at'][1] and s['at'][0] < r['at'][1]:
                    bad.append(f'filings {r["n"]} and {s["n"]} have the same words under overlapping verses ({r["stem"]}, {s["stem"]})')
                elif rel and rel[0] in SAME:
                    bad.append(f'filings {r["n"]} and {s["n"]} would still be one passage filed twice ({r["stem"]}, {s["stem"]})')
        if not r['in_place']:
            bad += [f'{r["stem"]}: {clash}' for clash in clashes(r, others(group, r['stem']))]
    before, after = verses(b['stem'] for b in labels.values()), verses(r['stem'] for r in out)
    filings = {parse_range(x['stem'])[1:] for x in [*labels.values(), *out]}
    if silent := before - after - named(p['reason'], book, filings):
        bad.append(f'{ranges(book, silent)} would no longer have this passage, and "reason" does not say why: write '
                   f'"{cv(min(silent))} is not addressed: ..."')
    return out, list(dict.fromkeys(bad))


def others(group, stem):
    """[(filing, quote)] of this father's blocks outside the set in filings that overlap one."""
    mine = collections.Counter((b['stem'], b['raw']) for b in group['labels'].values())
    out = []
    for f in sorted((common.ROOT / group['father']).glob(f'{parse_range(stem)[0]} *.toml')):
        if common.overlap(f.stem, stem):
            for raw in common.split_blocks(common.read_text(f))[1]:
                if mine[f.stem, raw.rstrip()] > 0:
                    mine[f.stem, raw.rstrip()] -= 1
                else:
                    out.append((f.stem, parse_block(raw, f)['quote'].strip()))
    return out


def clashes(r, rest):
    return [f'another block of his, in {stem} ("{" ".join(q.split()[:8])} ..."), is already {rel[0]}'
            for stem, q in rest if (rel := common.relation(r['quote'], q)) and rel[0] in SAME]


def lost_words(text, results):
    """The runs of LOST_WORDS words or more of a text that are in none of the resulting texts: [(words, the run)]."""
    grams = set()
    for q in dict.fromkeys(results):
        w = common._words(q)[0]
        grams.update(zip(*(w[i:] for i in range(4))))
    words, at, _ = common._words(text)
    kept = [False] * len(words)
    for i, g in enumerate(zip(*(words[i:] for i in range(4)))):
        if g in grams:
            kept[i:i + 4] = [True] * 4
    out, start = [], None
    for i, k in enumerate(kept + [True]):
        if not k and start is None:
            start = i
        elif k and start is not None:
            if i - start >= LOST_WORDS:
                run = text[at[start][0]:at[i - 1][1]].split()
                out.append((i - start, ' '.join(run if len(run) <= 40 else [*run[:25], '[...]', *run[-12:]])))
            start = None
    return out


# "[Acts 1:8]", "(Rom. viii. 3)", "Ps. 109:8", "ver. 5", "(d)", "life. II. In", "GREGORY .", "[al. ...]"
REFERENCE = re.compile(r'\[[^\[\]]*\d[^\[\]]*\]|\([^()]*\d+ ?[:.] ?\d[^()]*\)|[\[(][^()\[\]]{0,25}\b[ivxlc]+\. ?(?:\d+|[ivxlc]+)\b[^()\[\]]{0,15}[\])]'
                       r'|\([a-z]\)|(?<=\s)(?![ILC]\.)[IVXLC]+\.(?=\s)|\b[A-Z]{4,} ?\.|\[(?:so|al\.|E\. ?V|Vulg|LXX)[^\[\]]*\]'
                       r'|\b(?:[1-3] ?)?[A-Z][a-z]{1,12}\.? (?:\d+|[ivxlc]+)[.:,] ?\d+(?:[-\u2013,] ?\d+)*'
                       r'|\b(?:[Vv]er(?:se)?s?|vv?|[Cc]hap(?:ter)?|[Pp]s(?:alm)?|p)\b\.? ?(?:\d+|[ivxlc]+\b)(?:[-\u2013,] ?\d+)*')
MODERN = {'thou': 'you', 'thee': 'you', 'ye': 'you', 'thy': 'your', 'thine': 'your', 'yours': 'your', 'thyself': 'yourself', 'hath': 'has',
          'hast': 'have', 'hadst': 'had', 'doth': 'does', 'dost': 'do', 'doest': 'do', 'didst': 'did', 'art': 'are', 'wast': 'were', 'wert': 'were',
          'wilt': 'will', 'shalt': 'shall', 'canst': 'can', 'mayest': 'may', 'mayst': 'may', 'wouldst': 'would', 'wouldest': 'would',
          'shouldst': 'should', 'shouldest': 'should', 'couldst': 'could', 'saith': 'says', 'spake': 'spoke', 'unto': 'to', 'upon': 'on',
          'shew': 'show', 'shews': 'shows', 'shewed': 'showed', 'shewn': 'shown', 'shewing': 'showing', 'whilst': 'while', 'amongst': 'among'}


def bare_words(text):
    """[(a word in one plain form, where it starts and ends)], references and numbers left out."""
    text = REFERENCE.sub(lambda m: ' ' * len(m[0]), text)
    plain = {'\u00e6': 'ae', '\u0153': 'oe'}
    return [(re.sub('[\u00e6\u0153]', lambda c: plain[c[0]], unicodedata.normalize('NFC', m[0]).lower()), *m.span())
            for m in re.finditer(r'\w+', text) if not m[0].isdigit()]


def modern(word):
    """The forms a word may have in present-day dress: {believes, believe} for "believeth"."""
    forms = {MODERN.get(word, word)}
    if len(word) > 4 and word.endswith(('eth', 'est')):
        stem = word[:-3]  # believ-, speak-, sitt-
        forms |= {f + s for f in (stem, stem + 'e', stem[:-1]) for s in ('s', '')}
        forms.add(re.sub('i$', 'y', stem))
    return forms


def close(a, b):
    """Whether two short pieces are one or two letters apart, and more alike than not."""
    if abs(len(a) - len(b)) > 2:
        return False
    row = list(range(len(b) + 1))
    for i, c in enumerate(a, 1):
        last, row[0] = row[0], i
        for j, d in enumerate(b, 1):
            last, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, last + (c != d))
    return row[-1] <= 2 and 2 * row[-1] <= max(len(a), len(b))


def differences(text, other):
    """[(what `text` has, what `other` has, whether they are nearly the same word)], each with a word on either side, where
    two copies with mostly the same words differ in a few; only near ones if the wording has been revised."""
    a, b = bare_words(text), bare_words(other)
    x, y = [w for w, *_ in a], [w for w, *_ in b]
    runs, theirs = ({tuple(w[i:i + 4]) for i in range(len(w) - 3)} for w in (x, y))
    if not runs or not theirs or (share := len(runs & theirs) / min(len(runs), len(theirs))) <= 0.5:
        return []

    def shown(whole, words, i, j):
        return ' '.join(whole[words[i - 1][1]:words[j][2]].split())
    ops, out = difflib.SequenceMatcher(None, x, y, autojunk=False).get_opcodes(), []
    for before, (kind, i, j, k, l), after in zip(ops, ops[1:], ops[2:]):
        if kind == 'equal' or max(j - i, l - k) > 4 or max(before[2] - before[1], after[2] - after[1]) < 2:
            continue
        mine, its = ''.join(x[i:j]), ''.join(y[k:l])
        if mine == its or re.sub(r'\d', '', mine) in (its, re.sub(r'\d', '', its)) and mine.isalpha() != its.isalpha():
            continue  # apart only by spacing, or by a note's number stuck to a word
        if j - i == l - k and all(modern(p) & modern(q) for p, q in zip(x[i:j], y[k:l])):
            continue
        near = close(mine, its)
        if near or share >= REVISED:
            out.append((shown(text, a, i, j), shown(other, b, k, l), near))
    return out


def wordings(group, out):
    """[{filing, page, differences: [(what it has, what a departing block has, the labels of those blocks)]}] for the
    resulting blocks that replace another copy with mostly the same words; nearly identical words come first."""
    stay, found = {r['origin'] for r in out if r['in_place']}, []
    for r in {r['n']: r for r in out}.values():
        both = collections.defaultdict(list)
        for k, b in group['labels'].items():
            if k != r['origin'] and k not in stay:
                for d in dict.fromkeys(differences(r['quote'], b['quote'])):
                    both[d].append(k)
        if both:
            found.append({'filing': r['n'], 'page': '' if r['origin'] in group['labels'] else r['origin'], 'differences': [
                (has, had, ks) for (has, had, near), ks in sorted(both.items(), key=lambda d: not d[0][2])]})
    return found


def show_wording(found, who, indent):
    lines = [f'{indent}- {who} has "{has}", {" and ".join(ks)} {"has" if len(ks) == 1 else "have"} "{had}"'
             for has, had, ks in found['differences'][:WORDINGS]]
    more = len(found['differences']) - WORDINGS
    return lines + ([f'{indent}- and {more} more'] if more > 0 else [])


def describe(p, group):
    def name(k):
        return f'{k} ({group["labels"][k]["stem"]})'
    if p['leave']:
        return 'leave ' + ', '.join(map(name, p['blocks'])) + ' as they are'
    out = []
    for f in p['filings']:
        b = group['labels'].get(f['from'])
        what = name(f['from']) if b else f'the source {Path(f["source_file"]).name}'
        if f['source_title'] and not (b and b['title'].strip()):
            what += f' with the title "{f["source_title"]}"' if b else f' ({f["source_title"]})'
        if f['starts_with'] or f['ends_with']:
            what += f' from "{f["starts_with"] or "(its start)"}" to "{f["ends_with"] or "(its end)"}"'
        out.append(f'{what} -> {" + ".join(f["targets"])}')
    used = {f['from'] for f in p['filings']}
    gone = [name(k) for k in p['blocks'] if k not in used]
    return '; '.join(out) + (f'; take out {", ".join(gone)}' if gone else '')


# ---------------------------------------------------------------- one chapter

class Chapter(common.Chapter):
    TOOL, HEADING, UNIT, PREFIX = 'check_duplicates', 'Duplicate check', 'father', 'dup_'
    PROMPTS, REVIEW_SCHEMA = {'read': 'dup_read', 'review': 'dup_review'}, REVIEW_SCHEMA
    REVIEW_KEPT = ('lost',)

    def scan(self):
        """Every block whose filing overlaps that of another block of its father. self.groups: chains of such filings, each
        belonging to the chapter in which it starts."""
        self.groups = []
        for folder in common.father_folders():
            if common.nfc(folder.name) in common.PROTECTED_FOLDERS:
                continue
            chains, end = [], None
            files = []
            for f in folder.glob(f'{self.book} *.toml'):
                pr = parse_range(f.stem)
                if f.name.startswith(f'{self.book} {self.number}_') and (problem := common.range_problem(f.stem)):
                    raise ToolError(f'{f}: {problem}')
                if pr and pr[0] == self.book:
                    files.append((pr[1], pr[2], f))
            for a, z, f in sorted(files):
                if end and a <= end:
                    chains[-1].append(f)
                    end = max(end, z)
                else:
                    chains.append([f])
                    end = z
            for chain in chains:
                if parse_range(chain[0].stem)[1][0] == self.number:
                    blocks = [b for f in chain for b in common.read_file(folder, f)]
                    if len(blocks) > 1:
                        self.groups.append(blocks)
        return [b for g in self.groups for b in g]

    def read_jobs(self):
        """[(name, father, groups)]: a job per father, more when his quotes pass PACKET_CHARS; a group stays whole."""
        out = []
        for father in dict.fromkeys(g[0]['father'] for g in self.groups):
            parts, size = [[]], 0
            for g in self.groups:
                if g[0]['father'] == father:
                    n = sum(len(b['quote']) for b in g)
                    if parts[-1] and size + n > PACKET_CHARS:
                        parts.append([])
                        size = 0
                    parts[-1].append(g)
                    size += n
            out += [(f'read_{father}'.replace(' ', '_') + (f'_part{i}' if len(parts) > 1 else ''), father, p)
                    for i, p in enumerate(parts, 1)]
        return out

    @staticmethod
    def show_block(b, label, found):
        note = parse_block(b['raw']).get('append_to_author_name', '').strip()
        return '\n'.join([
            f'### {label}', f'filed under: {b["stem"]}', f'title: {b["title"] or "(none)"}', f'url: {b["url"] or "(none)"}',
            f'source file: {common.writings_path(b["url"]) or "(none)"}' + (f' ({has})' if (has := on_page(b)) else ''), *([f'after the author\'s name: {note}'] if note else []),
            *(['what the script sees in the words: ' + '; '.join(f'{k} is {rel}' if rel in SAME else f'{k} {rel}' for k, rel in found)]
              if found else []),
            '<<<', b['quote'], '>>>', ''])

    @staticmethod
    def relations(labels):
        """{label: [(label, relation)]} between blocks whose filings overlap."""
        out = {k: [] for k in labels}
        for k, b in labels.items():
            for j, c in labels.items():
                if j != k and common.overlap(b['stem'], c['stem']) and (rel := common.relation(b['quote'], c['quote'])):
                    out[k].append((j, rel[0]))
        return out

    def kjv(self, stems):
        near = set()
        for _, a, b in map(parse_range, stems):
            near.update(bible(self.book).around(a, b, 3))
        return '\n'.join(f'{cv(v)} {bible(self.book).text[v]}' for v in sorted(near))

    # -------- read

    def read(self, job):
        name, father, groups = job
        parts, shown, found, n = {}, {}, {}, 0
        for g in groups:
            labels = {f'B{i:02}': b for i, b in enumerate(g, n + 1)}
            n += len(g)
            part = f'{list(labels)[0]} to {list(labels)[-1]}'
            parts[part], found[part] = labels, self.relations(labels)
            shown[part] = '\n'.join([f'## Blocks {part}: their filings overlap\n',
                                     *(self.show_block(b, k, found[part][k]) for k, b in labels.items())])
        head = f'# PACKET: {father} on {self.name}\n\n## KJV\n{self.kjv(b["stem"] for g in groups for b in g)}\n'
        answers, cached = self.ask_parts(
            name, {'father': father}, self.prompts['read'], head, shown,
            lambda todo: f'# The blocks, in {len(todo)} group{"s" * (len(todo) > 1)} ({"; ".join(todo)})', READ_SCHEMA,
            lambda part, answer, doubted: self.judge(parts[part], found[part], answer, doubted))
        out = [(self.group([parts[part][k] for k in p['blocks']], p['blocks']), p)
               for part in shown for p in answers[part]['proposals']]
        say(f'{self.name}: {name} done: {n} blocks, {len(out)} proposals' + (' (saved)' if cached else ''))
        return out

    @staticmethod
    def group(blocks, labels):
        """What a proposal is about, in the form the review loop knows."""
        return {'id': sha16('|'.join(b['id'] for b in blocks)), 'father': blocks[0]['father'], 'file': blocks[0]['file'],
                'stem': blocks[0]['stem'], 'labels': dict(zip(labels, blocks))}

    def judge(self, labels, found, answer, doubted):
        """(the answer for one group, what is wrong with it, a pair to ask about once more)."""
        rows = [x for x in answer.get('blocks', []) if x['id'].strip() in labels]
        times = collections.Counter(x['id'].strip() for x in rows)
        if bad := [f'{k}: ' + ('answered more than once' if times[k] else 'not answered') for k in labels if times[k] != 1]:
            return None, bad, ''
        same = {x['id'].strip(): {y.strip() for y in x['same_as']} for x in rows}
        same = {k: {y for y in ys if y in labels and y != k and common.overlap(labels[k]['stem'], labels[y]['stem'])}
                for k, ys in same.items()}
        bad = [f'{k} has {y} in "same_as", but {y} does not have {k}' for k in labels for y in sorted(same[k]) if k not in same[y]]
        if bad:
            return None, bad, ''
        proposals = []
        given = [(p, [b.strip() for b in p['blocks']]) for p in answer.get('proposals', [])]
        given = [(p, set(bs)) for p, bs in given if set(bs) & set(labels)]
        sets = []
        for k in labels:  # the blocks that same_as ties together
            if same[k] and not any(k in s for s in sets):
                tied, new = set(), {k}
                while new:
                    tied |= new
                    new = set().union(*(same[y] for y in new)) - tied
                sets.append(tied)
        for s in sets:
            about = [p for p, bs in given if bs == s]
            if len(about) != 1:
                bad.append(f'{", ".join(sorted(s))} are tied by "same_as": give exactly one proposal, with just these in "blocks"')
                continue
            p = clean(about[0], s)
            group = self.group([labels[k] for k in p['blocks']], p['blocks'])
            wrong = ([] if p['reason'] else ['"reason" is missing']) if p['leave'] else arrange(p, group)[1]
            bad += [f'proposal for {", ".join(p["blocks"])}: {x}' for x in wrong]
            proposals.append(p)
        bad += [f'the proposal for {", ".join(sorted(bs))} is not for blocks that "same_as" ties together' for _, bs in given if bs not in sets]
        missed = [f'{k} and {j}' for k in labels for j, rel in found[k]
                  if rel in SAME and k < j and not any({k, j} <= s for s in sets)]
        result = {'blocks': [{'block': labels[x['id'].strip()]['id'], 'label': x['id'].strip(), 'about': x['about'],
                              'same_as': sorted(same[x['id'].strip()])} for x in rows], 'proposals': proposals}
        # Each kind of doubt is asked about once.
        asked, doubts = (doubted or {}).get('asked', []), {}
        if missed:
            doubts['missed'] = (
                f'by their words one of these holds all of the other, but you did not put them in "same_as": {"; ".join(missed)}. '
                'Look again; if they really are not one passage, leave them out again')
        if why := [title_doubt(p, self.group([labels[k] for k in p['blocks']], p['blocks'])) for p in proposals if not p['leave']]:
            doubts['title'] = '; '.join(filter(None, why))
        new = {k: why for k, why in doubts.items() if why and k not in asked}
        if new:
            result['asked'] = [*asked, *new]
        return result, bad, '; '.join(new.values())

    # -------- review

    def describe(self, p, group):
        return describe(p, group)

    def review(self, item):
        group, p = item
        if p['leave']:  # nothing would change, so there is nothing to review: the owner sees it in the report
            return {'block': group, 'proposal': p, 'status': 'left', 'first': p, 'reviews': [], 'notes': []}
        return super().review(item)

    def check_edit(self, a, group, current):
        p = clean(a, group['labels'])
        out, bad = arrange(p, group)
        if bad == ['this changes nothing']:
            bad = ['your edit leaves everything as it is: that is "deny"']
        if not bad:
            was = arrange(current, group)[0]
            if collections.Counter((r['file'], r['raw']) for r in out) == collections.Counter((r['file'], r['raw']) for r in was):
                bad = ['your edit is the proposal as it stands: that is "approve"']
        return p, bad

    def doubts(self, answer, proposal, group):
        out = {}
        if proposal and (why := title_doubt(proposal, group)):
            out['title'] = why
        if answer['decision'] == 'approve' and re.search(r'\w', answer['lost']) and not re.match(r'(?i)\W*(none|nothing)\W*$', answer['lost']):
            out['lost'] = ('you approved, but wrote that this would be lost: "' + answer['lost'].strip() + '". Edit so that it is kept, or deny; or '
                    'approve again, and say in "reason" why the loss does not matter')
        return out

    def past_rulings(self, group):
        hashes = {b['hash'] for b in group['labels'].values()}
        out = [f'- {e["date"]}, {e["status"]}: {e["what"]}. Its reason: {e["reason"]}'
               + (f' The last reviewer: {e["reviews"][-1]["reason"]}' if e['reviews'] else '')
               for e in common.read_jsonl(common.DECISIONS)
               if e.get('tool') == self.TOOL and e['father'] == group['father'] and hashes & {b['hash'] for b in e['blocks_were']}]
        for k, b in group['labels'].items():
            out += [f'{line} [on the filing of {k}]' for line in check_filing.past_rulings(b)]
        return out

    @staticmethod
    def facts(group, out):
        labels, book = group['labels'], parse_range(group['stem'])[0]
        before, after = verses(b['stem'] for b in labels.values()), verses(r['stem'] for r in out)
        lines = [f'- verses filed now that would no longer be: {ranges(book, before - after) or "none"}',
                 f'- verses not filed now that would be: {ranges(book, after - before) or "none"}']
        stay = {r['origin'] for r in out if r['in_place']}
        made = [{'url': parse_block(r['raw']).get('source_url', ''), 'quote': r['quote']} for r in out]
        if not any(ours(b, group['father']) for b in made) and (mine := [k for k, b in labels.items() if ours(b, group['father'])]):
            lines.append(f'- {", ".join(mine)} has the text of a historicalchristian.faith page in his own folder, but no resulting block has')
        going = [k for k, b in labels.items() if b['title'].strip() and k not in {r['origin'] for r in out}]
        if going and (bare := [f'filing {n}' for n in dict.fromkeys(r['n'] for r in out if not parse_block(r['raw']).get('source_title', '').strip())]):
            lines.append(f'- {", ".join(going)} has a source title and would go, while {", ".join(bare)} would stand without one')
        for r in out:
            if r['in_place'] and not r['stays']:
                lines.append(f'- {r["origin"]} would stay as it is, but for its new title')
        for k, b in labels.items():
            if k in stay:
                continue
            total, runs = len(common._words(b['quote'])[0]), lost_words(b['quote'], [r['quote'] for r in out])
            lines.append(f'- {k} would be taken out as it is. ' + (
                f'Of its {total} words, {sum(n for n, _ in runs)} stand in runs of {LOST_WORDS} or more found in no resulting block:'
                if runs else f'No run of {LOST_WORDS} of its {total} words would be missing from the resulting blocks'))
            lines += [f'  - "{run}"' for _, run in runs]
        for r in {r['n']: r for r in out if not r['whole']}.values():
            lines.append(f'- filing {r["n"]} is cut out of {r["origin"]}. Just before it: "{" ".join(r["before"].split()) or "(nothing)"}" '
                         f'Just after it: "{" ".join(r["after"].split()) or "(nothing)"}"')
        for w in wordings(group, out):
            lines += [f'- filing {w["filing"]} and a block it replaces share most of their wording, but differ in these words:',
                      *show_wording(w, 'the source' if w['page'] else f'filing {w["filing"]}', '  ')]
        return lines

    def review_packet(self, group, current, history, proposals):
        out, bad = arrange(current, group)
        if bad:  # sound when it was proposed, so the database has changed since
            raise common.Impossible('; '.join(bad))
        stems = {b['stem'] for b in group['labels'].values()} | {
            t for p in proposals if p for f in p['filings'] for t in f['targets']}
        there, new = [], []
        for n in dict.fromkeys(r['n'] for r in out):
            rows = [r for r in out if r['n'] == n]
            r, c = rows[0], parse_block(rows[0]['raw'])
            origin = f'{"all" if r["whole"] else "part"} of {r["origin"]}'
            new += [f'### filing {n}: {origin}', 'filed under: ' + ', '.join(
                x['stem'] + (' (left just as it is)' if x['stays'] else ' (stays here; only its title is new)' if x['in_place'] else '') for x in rows),
                f'title: {c.get("source_title") or "(none)"}', f'url: {c.get("source_url") or "(none)"}', '<<<', r['quote'], '>>>', '']
            for x in rows:
                there += [f'Filing {n}, target {x["stem"]}:', *common.at_target(
                    group['father'], x['stem'], x['quote'], [(b['stem'], b['raw']) for b in group['labels'].values()])]
        found = self.relations(group['labels'])
        return '\n'.join([
            f'# PACKET: {group["father"]} on {self.name}', '', '## The proposal to judge', describe(current, group),
            f'Reason: {current["reason"]}', '', '## History, oldest first', *history, '',
            '## KJV around the filings named', self.kjv(stems), '', '## What the script finds', *self.facts(group, out), '',
            '## What else this father has at or beside each target', *there, '', '# The blocks as they are now', '',
            *(self.show_block(b, k, found[k]) for k, b in group['labels'].items()),
            '# The blocks as they would be: these alone would stand in place of the ones above', '', *new])

    # -------- the outcomes

    def applier(self, outcomes):
        return Apply(self, outcomes)

    def row(self, o):
        group, p = o['block'], o['proposal']
        row = {'tool': self.TOOL, 'date': datetime.date.today().isoformat(), 'book': self.book, 'chapter': self.number,
               'status': o['status'], 'father': group['father'], 'what': describe(p, group),
               'blocks_were': [{'label': k, 'file': b['file'], 'hash': b['hash'], 'which': common.which(b)}
                               for k, b in group['labels'].items()],
               **p, 'first': o['first'], 'reviews': o['reviews'], 'notes': o['notes'], 'now': o.get('now', []),
               'wording': o.get('wording', [])}
        return {'key': sha16(json.dumps([group['id'], {k: v for k, v in row.items() if k != 'date'}])), **row}

    def report_head(self, o):
        return f'{o["father"]}: {o["what"]}'

    def report_body(self, o):
        return [f'{b["label"]}: `{common.ROOT / b["file"]}`, {b["which"]}' for b in o['blocks_were']] + [f'why: {o["reason"]}']

    def report_more(self, rows):
        out = []
        for o in rows:
            for w in o['wording'] if o['status'] in ('applied', 'approved') else []:
                if w['page']:
                    out += [f'- {o["father"]}, {o["filings"][w["filing"] - 1]["targets"][0]}: `{w["page"]}`', *show_wording(w, 'the page', '  ')]
        return ['', '## Wording to check in the source', '', *out] if out else []

    def report_denied(self, o):
        return f'{o["father"]}: {o["what"]} ({"; ".join(b["label"] + ": " + b["which"] for b in o["blocks_were"])})'

    def tally(self):
        return f'{len(self.blocks)} blocks in {len(self.groups)} groups of overlapping filings read; modern authors left alone'

    def dry_run(self):
        jobs = self.read_jobs()
        for name, father, groups in jobs:
            print(f'{name[5:].replace("_", " ")}: {sum(map(len, groups))} blocks in {len(groups)} groups, '
                  f'{sum(len(b["quote"]) for g in groups for b in g):,} characters')
        print(f'{self.name}: {len(self.blocks)} blocks in overlapping filings, {sum(len(b["quote"]) for b in self.blocks):,} '
              f'characters, {len(jobs)} read jobs, then one review or more per proposal')


# ---------------------------------------------------------------- apply

class Apply(common.Apply):
    def settle(self):
        """(the approved outcomes that can be applied, {file: new text}); the others become stale or the owner's."""
        chosen, room = [], collections.Counter()
        for o in [o for o in self.outcomes if o['status'] == 'approved']:
            wanted = collections.Counter((b['file'], b['raw']) for b in o['block']['labels'].values())
            if any([x.rstrip() for x in common.split_blocks(self.disk(f))[1]].count(raw) < n + room[f, raw]
                   for (f, raw), n in wanted.items()):
                o['status'], o['notes'] = 'stale', ['a block changed or went away after it was read: nothing was done']
                continue
            o['results'], bad = arrange(o['proposal'], o['block'])
            if bad:
                o['status'], o['notes'] = 'needs owner', ['approved, but not applied: ' + '; '.join(bad)]
                continue
            room += wanted
            chosen.append(o)
        while True:
            now = self.build(chosen)
            clash = next(((o, c) for o in reversed(chosen) for r in o['results'] if not r['in_place']
                          for c in self.clashes(o, r, now)), None)
            if not clash:
                break
            clash[0]['status'], clash[0]['notes'] = 'needs owner', [f'approved, but not applied beside the others: {clash[1]}']
            chosen.remove(clash[0])
        for o in chosen:
            o['wording'] = wordings(o['block'], o['results'])
        results = {id(o): o.pop('results') for o in self.outcomes if 'results' in o}
        return [(o, results[id(o)]) for o in chosen], now

    @staticmethod
    def leaving(o):
        """The blocks of the set that don't stay where they are."""
        stay = {r['origin'] for r in o['results'] if r['in_place']}
        return [b for k, b in o['block']['labels'].items() if k not in stay]

    def build(self, chosen):
        """{file: new text} after every cut and new title, then every append."""
        now = {}
        for o in chosen:
            for b in self.leaving(o):
                now[b['file']] = common.cut_block(now.get(b['file'], self.disk(b['file'])), b['raw'])
            for r in o['results']:
                if r['in_place'] and not r['stays']:
                    pre, blocks = common.split_blocks(now.get(r['file'], self.disk(r['file'])))
                    old = o['block']['labels'][r['origin']]['raw']
                    i = [b.rstrip() for b in blocks].index(old)
                    blocks[i] = r['raw'] + blocks[i][len(old):]
                    now[r['file']] = pre + ''.join(blocks)
        for o in chosen:
            for r in o['results']:
                if not r['in_place']:
                    now[r['file']] = common.append_block(now.get(r['file'], self.disk(r['file'])), r['raw'])
        return {f: text if common.split_blocks(text)[1] else '' for f, text in now.items()}

    def clashes(self, o, r, now):
        """Blocks from outside the set that would hold the same passage under overlapping verses."""
        father, mine, rest = o['block']['father'], collections.Counter((x['file'], x['raw'].rstrip()) for x in o['results']), []
        files = {f'{father}/{f.name}' for f in (common.ROOT / father).glob(f'{parse_range(r["stem"])[0]} *.toml')}
        for file in sorted(files | {f for f in now if f.startswith(f'{father}/')}):
            if common.overlap(Path(file).stem, r['stem']):
                for raw in common.split_blocks(now.get(file, self.disk(file)))[1]:
                    if mine[file, raw.rstrip()] > 0:
                        mine[file, raw.rstrip()] -= 1
                    else:
                        rest.append((Path(file).stem, parse_block(raw, file)['quote'].strip()))
        return clashes(r, rest)

    def run(self):
        chosen, now = self.settle()
        gone, coming, removed, recut = collections.Counter(), collections.defaultdict(list), 0, 0
        for o, results in chosen:
            stay = {r['origin'] for r in results if r['stays']}
            for k, b in o['block']['labels'].items():
                gone[b['file'], b['raw']] += k not in stay
                removed += k not in {r['origin'] for r in results}
            for r in results:
                if not r['stays']:
                    coming[r['file']].append((norm(r['quote']), {k: v for k, v in parse_block(r['raw']).items() if k != 'quote'}))
            recut += len({r['n'] for r in results if r['origin'] not in o['block']['labels']})
            o['status'], o['now'] = 'applied', [[r['file'], common.quote_hash(parse_block(r['raw'])['quote'])] for r in results]
        self.conserve(gone, coming, now)
        message = (f'check duplicates {self.chapter.name.lower()}: {len(chosen)} passages were filed twice, {removed} blocks removed, '
                   f'{recut} re-cut from the source (each approved by its own reviewer)')
        stale = {b['id'] for o in self.outcomes if o['status'] == 'stale' for b in o['block']['labels'].values()}
        journal = self.journal(message, now, [[b['file'], b['hash']] for b in self.chapter.blocks if b['id'] not in stale])
        if journal['files']:
            self.write(journal, put)
        finish(self.chapter, journal, self.commit)


def main(argv=None):
    return common.main(argv, __doc__, Chapter)


if __name__ == '__main__':
    sys.exit(main())
