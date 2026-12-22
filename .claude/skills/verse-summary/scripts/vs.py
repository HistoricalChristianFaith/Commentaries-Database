#!/usr/bin/env python3
"""verse-summary: the deterministic half of the skill (see ../SKILL.md).

Every judgement (what a block expounds, whose voice it is, whether two blocks are the same
passage, the summary itself) is made by agents and recorded in work/. This script only
gathers, checks, applies what the user approved, and publishes.

Run from the Commentaries-Database root:
    python3 .claude/skills/verse-summary/scripts/vs.py <command> "<Book>" <chapter> [...]

Commands (in run order):
    snapshot      read every block covering the chapter; write notes chunks for blocks without notes
    notes-check   validate agents' notes (work/<run>/notes_out/*.jsonl) and cache the good ones
    notes-amend   merge verse entries into cached notes (work/<run>/amend_out.jsonl; see plan's UNCOUNTED)
    dupes         write candidate secondary/primary pairs (Catena Aurea, url-less excerpts)
    dupes-check   validate the dupes agent's verdicts (work/<run>/dupes_out.jsonl)
    manifest      write the proposals (moves, splits, deletions, flags) for the user to tick
    apply         apply the ticked proposals, record ticked and rejected ones in decisions.jsonl
    flags         digest of the manifest's FLAGs for the user (work/<run>/flags.md)
    plan          per-verse inputs, eligibility, input_hash; packets for the writers
    check         deterministic checks of a draft summary (one or more C_V, or --all)
    draft-keys    print each draft's key, which a verifier takes before reading and returns in its verdict
    verdicts      check a verifier's verdicts and append them to the run's record (verdicts.jsonl)
    mark-verified record that the verifier passed a draft (C_V ...); needs its recorded verdict
    publish       write Summary/<Book C_V>.toml for verified drafts whose inputs are unchanged
    stale         list Summary files whose inputs changed since they were written (book optional)
"""
import argparse
import datetime
import difflib
import functools
import hashlib
import json
import os
import re
import sqlite3
import subprocess
import sys
import tomllib
import unicodedata
import urllib.parse
from pathlib import Path

SKILL = Path(__file__).resolve().parents[1]
ROOT = SKILL.parents[2]
WORK = SKILL / 'work'
NOTES_CACHE = WORK / 'notes'
LEDGER = SKILL / 'decisions.jsonl'
SUMMARY_FOLDER = 'Summary'
# Modern authors' folders are never curated (the user, 2026-12-19: they chose these authors' verses
# on purpose): no move, copy, split, delete or flag is proposed for their blocks, dupes pairs none
# of them, and apply refuses to touch them. Their blocks still get notes and still count as summary
# inputs (reading isn't touching).
PROTECTED_FOLDERS = frozenset({'GK Chesterton', 'CS Lewis', 'JRR Tolkien'})


def protected(path):
    return str(path).split('/')[0] in PROTECTED_FOLDERS

NOTES_CHUNK_CHARS = 80_000      # quote text per notes agent chunk
PACKET_FULLTEXT_CHARS = 80_000  # above this a packet carries notes, not every block's full text
# Eligibility (approved by the user 2026-12-18). Chars are measured on each block's passage
# about the verse (the notes' spans), not the whole block, so refiling never moves the line.
ELIGIBLE_MIN_BLOCKS = 3         # 3+ counted commentaries (one expounding), with ...
ELIGIBLE_MIN_BLOCK_CHARS = 1000 # ... 1k+ chars about the verse between them; or
ELIGIBLE_MIN_CHARS = 3000       # 3k+ chars expounding the verse (one substantial commentary)
RANGE_MIN_OVERLAP = 0.8         # consecutive eligible verses whose inputs overlap this much (Jaccard)
                                # share one range summary (the bronze serpent, Numbers 21:8-9)
KEEP_MIN_BLOCKS = 2             # an existing summary is kept (regenerated when stale) while the
KEEP_MIN_CHARS = 1000           # verse has 2+ counted commentaries or 1k+ chars; else deleted
DECLINES = SKILL / 'declines.jsonl'
DUPE_MIN_CONTAINMENT = 0.30     # content-word containment for a dupe candidate pair
OVERLAP_MIN_WORDS = 60          # one father's blocks in overlapping filings sharing a run this long: flag
NEAR_DUP_MIN_CHARS = 120        # a block whose normalized text (this long or more) is inside another
                                # block of the same file is a duplicate (an editorial prefix, a trailing
                                # '...', a different title spelling don't make it a different passage)
NEAR_DUP_MIN_SHARE = 0.75       # ... and so (near_pairs: flagged, never proposed for deletion) is one of
NEAR_DUP_MIN_WORDS = 15         # this many words or more, this share of whose 4-word runs are in a longer
                                # one in an overlapping filing (a verse reference, a heading or an OCR
                                # slip breaks exact containment)
VOICES = {'own', 'reported', 'opponent', 'mixed', 'scripture'}
LEVELS = {'expounds', 'applies'}
BANNED = ['all the fathers', 'the fathers agree', 'fathers are agreed', 'unanimous', 'unanimously',
          'universally', 'every father', 'consensus', 'the fathers all', 'all agree']

BLOCK_START_RE = re.compile(r'^\[\[commentary\]\]', re.M)
RANGE_RE = re.compile(r'^(\d+)_(\d+)(?:-(\d+)(?:_(\d+))?)?$')
LINK_RE = re.compile(r'\[([^\]]+)\]\(#c-([0-9a-f]{16})\)')
STOP = set('''that this with from have they their them there were which what when will would
shall should could unto upon into than then these those also been being because thus even
said says saith only more most such some very much many your yours ours ourselves himself
itself themselves whom whose where while after before again against about above below other
each every same nothing anything something nor neither either does doing done hath doth
just like through therefore wherefore though although indeed rather since among between
whether whereas hence thou thee thine thy'''.split())


# ---------------------------------------------------------------- basics

def die(msg):
    sys.exit(f'ERROR: {msg}')


def quote_hash(quote):
    """Same definition as compile_data.quote_hash and the Portuguese mirror (issue #54)."""
    return hashlib.sha256(quote.strip().encode('utf-8')).hexdigest()[:16]


def sha16(s):
    return hashlib.sha256(s.encode('utf-8')).hexdigest()[:16]


@functools.lru_cache(maxsize=200_000)
def norm(s):
    """Lowercased words only: for verbatim checks across whitespace, quote marks and punctuation."""
    s = unicodedata.normalize('NFKC', s).lower()
    s = s.replace('\u2019', "'").replace('\u2018', "'").replace('\u201c', '"').replace('\u201d', '"')
    s = re.sub(r"[^\w\s]", ' ', s)
    return ' '.join(s.split())


def book_key(book):
    return book.lower().replace(' ', '')


def canonical_books():
    return set(json.loads((ROOT / 'book_names.json').read_text())['canonical_names'])


def kjv_path():
    for p in (os.environ.get('KJV_SQLITE'),
              Path.home() / 'Desktop/Commentaries-Interface/kjv.sqlite',
              ROOT / '.claude/skills/fresh-import/scripts/kjv.sqlite'):
        if p and Path(p).is_file():
            return Path(p)
    die('no kjv.sqlite found: set KJV_SQLITE')


def writings_db():
    for p in (os.environ.get('WRITINGS_DB'), ROOT.parent / 'Writings-Database'):
        if p and Path(p).is_dir():
            return Path(p)
    return None


# KJV Apocrypha chapters that kjv.sqlite lacks under these book names (verse counts only). Susanna
# and Bel are filed as Daniel 13 and 14 (CLAUDE.md); the Epistle of Jeremy is Baruch 6. The Greek
# Esther (10:4-16:24) is now in kjv.sqlite under `esther`; its entries stay as a fallback for older copies.
APOCRYPHA_VERSES = {('daniel', 13): 64, ('daniel', 14): 42, ('baruch', 6): 73, ('esther', 10): 13,
                    ('esther', 11): 12, ('esther', 12): 6, ('esther', 13): 18, ('esther', 14): 19,
                    ('esther', 15): 16, ('esther', 16): 24}


class Bible:
    """KJV verse text and order for one book."""

    def __init__(self, book):
        con = sqlite3.connect(kjv_path())
        rows = con.execute('select txt_location, txt from bible_kjv where book=? order by txt_location',
                           (book_key(book),)).fetchall()
        if not rows:
            die(f'no KJV text for {book}')
        self.book = book
        self.text = {(loc // 1000000, loc % 1000000): t.strip() for loc, t in rows}
        for (bk, c), n in APOCRYPHA_VERSES.items():
            if bk == book_key(book):
                for v in range(1, n + 1):
                    self.text.setdefault((c, v), '(KJV Apocrypha: text not in kjv.sqlite)')
        self.order = sorted(self.text)
        self.index = {v: i for i, v in enumerate(self.order)}

    def span(self, a, b):
        """Verses from a to b inclusive (tuples). A range ending past the chapter's end is
        clipped to the KJV; an unknown start raises."""
        if a not in self.index:
            raise ValueError(f'{self.book} {a[0]}:{a[1]} is not a KJV verse')
        i = self.index[a]
        out = []
        for v in self.order[i:]:
            if v > b:
                break
            out.append(v)
        return out

    def chapter(self, c):
        return [v for v in self.order if v[0] == c]

    def around(self, verses, n=3):
        if not verses:
            return []
        i, j = self.index[verses[0]], self.index[verses[-1]]
        return self.order[max(0, i - n): j + n + 1]


def vs(v):
    return f'{v[0]}:{v[1]}'


def parse_vs(s):
    m = re.fullmatch(r'(\d+):(\d+)', s.strip())
    if not m:
        raise ValueError(f'bad verse "{s}" (want C:V)')
    return int(m[1]), int(m[2])


def parse_range(stem, books):
    """'Galatians 5_2-4' -> ('Galatians', (5,2), (5,4)); None if not a verse filename."""
    parts = stem.split(' ')
    book, rng = ' '.join(parts[:-1]), parts[-1]
    m = RANGE_RE.match(rng)
    if book not in books or not m:
        return None
    c1, v1 = int(m[1]), int(m[2])
    if m[4]:
        c2, v2 = int(m[3]), int(m[4])
    elif m[3]:
        c2, v2 = c1, int(m[3])
    else:
        c2, v2 = c1, v1
    return book, (c1, v1), (c2, v2)


def range_name(book, verses):
    a, b = verses[0], verses[-1]
    if a == b:
        return f'{book} {a[0]}_{a[1]}'
    if a[0] == b[0]:
        return f'{book} {a[0]}_{a[1]}-{b[1]}'
    return f'{book} {a[0]}_{a[1]}-{b[0]}_{b[1]}'


def runs(bible, verses):
    """Split a sorted verse list into contiguous runs."""
    out = []
    for v in sorted(verses, key=lambda x: bible.index[x]):
        if out and bible.index[v] == bible.index[out[-1][-1]] + 1:
            out[-1].append(v)
        else:
            out.append([v])
    return out


def placement_runs(bible, verses, max_gap=2):
    """Contiguous runs, bridging gaps of up to max_gap verses: a block arguing from 5:2 and 5:4
    is one argument over 5:2-4 (CLAUDE.md: name the file for the full range it covers)."""
    out = []
    for r in runs(bible, verses):
        if out and bible.index[r[0]] - bible.index[out[-1][-1]] - 1 <= max_gap:
            gap = bible.order[bible.index[out[-1][-1]] + 1: bible.index[r[0]]]
            out[-1] += gap + r
        else:
            out.append(r)
    return out


def split_blocks(text):
    starts = [m.start() for m in BLOCK_START_RE.finditer(text)]
    if not starts:
        return text, []
    bounds = starts + [len(text)]
    return text[:starts[0]], [text[a:b] for a, b in zip(bounds, bounds[1:])]


def parse_block(block_text):
    return tomllib.loads(block_text)['commentary'][0]


def father_meta(folder):
    m = tomllib.loads((folder / 'metadata.toml').read_text())
    return {'year': m.get('default_year'), 'category': m.get('father_category', ''),
            'condemned': bool(m.get('condemned_by_council', False))}


def writings_path(url):
    if not url or 'file=' not in url:
        return ''
    f = urllib.parse.parse_qs(urllib.parse.urlparse(url).query).get('file', [''])[0]
    f = urllib.parse.unquote(urllib.parse.unquote(f)).split('#')[0]
    wdb = writings_db()
    p = (wdb / f) if wdb else None
    return str(p) if p and p.is_file() else ''


def run_dir(book, chapter):
    d = WORK / f'{book}_{chapter}'.replace(' ', '_')
    d.mkdir(parents=True, exist_ok=True)
    return d


def load_json(p, default=None):
    p = Path(p)
    return json.loads(p.read_text()) if p.is_file() else default


def write_json(p, obj):
    Path(p).write_text(json.dumps(obj, ensure_ascii=False, indent=1))


def read_jsonl(p):
    out = []
    for i, line in enumerate(Path(p).read_text().splitlines(), 1):
        if line.strip():
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError as e:
                out.append({'_error': f'{Path(p).name} line {i}: {e}'})
    return out


def git(*args):
    return subprocess.run(['git', *args], cwd=ROOT, capture_output=True, text=True).stdout


# ---------------------------------------------------------------- reading the corpus

def scan(book, chapter, bible):
    """Every block, in any non-Summary folder, filed on a range of `book` touching `chapter`."""
    books = canonical_books()
    chap = set(bible.chapter(chapter))
    blocks = []
    for folder in sorted(p for p in ROOT.iterdir() if p.is_dir() and not p.name.startswith('.')):
        if folder.name == SUMMARY_FOLDER or not (folder / 'metadata.toml').is_file():
            continue
        meta = None
        for f in sorted(folder.iterdir()):
            if f.suffix != '.toml' or not f.name.startswith(book + ' '):
                continue
            pr = parse_range(f.stem, books)
            if not pr or pr[0] != book:
                continue
            try:
                filed = bible.span(pr[1], pr[2])
            except ValueError as e:
                print(f'WARNING {f.relative_to(ROOT)}: {e}')
                continue
            if not chap.intersection(filed):
                continue
            meta = meta or father_meta(folder)
            _, texts = split_blocks(f.read_text(encoding='utf-8'))
            for i, t in enumerate(texts):
                c = parse_block(t)
                title = c.get('source_title', '')
                blocks.append({
                    'hash': quote_hash(c['quote']), 'father': folder.name,
                    'file': str(f.relative_to(ROOT)), 'index': i, 'filed': [vs(v) for v in filed],
                    'source_url': c.get('source_url', ''), 'source_title': title,
                    'year': c.get('time', meta['year']), 'category': meta['category'],
                    'condemned': meta['condemned'], 'chars': len(c['quote'].strip()),
                    'catena': title.startswith('Catena Aurea'),
                    'urlless': not c.get('source_url', ''),
                    'quote': c['quote'].strip(),
                })
    return blocks


def book_filings(book):
    """{(folder, quote hash): [file stems]}: every filing of every block on `book`, in every folder
    but Summary/. The chapter snapshot alone misses copies filed in other chapters."""
    out = {}
    for folder in ROOT.iterdir():
        if not folder.is_dir() or folder.name == SUMMARY_FOLDER or not (folder / 'metadata.toml').is_file():
            continue
        for f in folder.glob(f'{book} *.toml'):
            _, texts = split_blocks(f.read_text(encoding='utf-8'))
            for t in texts:
                out.setdefault((folder.name, quote_hash(parse_block(t)['quote'])), []).append(f.stem)
    return out


def note_path(book, h):
    return NOTES_CACHE / book_key(book) / f'{h}.json'


def load_note(book, h):
    return load_json(note_path(book, h))


def note_complete(n):
    """A note listing 2+ verses must say where each verse's passage is (spans)."""
    return bool(n) and (len(n.get('verses', {})) < 2 or all(v.get('spans') for v in n['verses'].values()))


def span_intervals(quote, spans):
    """[(start, end)] of each span: from the exact `from` text to the end of the exact `to` text."""
    out = []
    for sp in spans:
        a = quote.find(sp.get('from', '')) if sp.get('from') else -1
        if a < 0:
            return None
        b = quote.find(sp.get('to', ''), a) if sp.get('to') else -1
        if b < 0:
            return None
        out.append((a, b + len(sp['to'])))
    return out


def union_len(intervals):
    total, end = 0, -1
    for a, b in sorted(intervals):
        if b > end:
            total += b - max(a, end)
            end = b
    return total


def snapshot_data(book, chapter):
    p = run_dir(book, chapter) / 'snapshot.json'
    s = load_json(p)
    if not s:
        die('run snapshot first')
    return s


# ---------------------------------------------------------------- snapshot

def cmd_snapshot(a):
    bible = Bible(a.book)
    if not bible.chapter(a.chapter):
        die(f'{a.book} {a.chapter} is not a KJV chapter')
    blocks = scan(a.book, a.chapter, bible)
    d = run_dir(a.book, a.chapter)
    head = git('rev-parse', 'HEAD').strip()
    snap = {'book': a.book, 'chapter': a.chapter, 'commit': head,
            'taken': datetime.datetime.now().isoformat(timespec='seconds'),
            'verses': {vs(v): bible.text[v] for v in bible.chapter(a.chapter)}, 'blocks': blocks}
    write_json(d / 'snapshot.json', snap)

    # One notes record per distinct quote (a quote filed under several verses is read once).
    by_hash = {}
    for b in blocks:
        by_hash.setdefault(b['hash'], []).append(b)
    todo = [h for h in by_hash if not note_complete(load_note(a.book, h))]
    chunks_dir = d / 'chunks'
    if chunks_dir.exists():
        for f in chunks_dir.iterdir():
            f.unlink()
    chunks_dir.mkdir(exist_ok=True)
    (d / 'notes_out').mkdir(exist_ok=True)
    todo.sort(key=lambda h: (by_hash[h][0]['father'], by_hash[h][0]['file'], by_hash[h][0]['index']))
    chunks, cur, size = [], [], 0
    for h in todo:
        n = by_hash[h][0]['chars']
        if cur and size + n > NOTES_CHUNK_CHARS:
            chunks.append(cur)
            cur, size = [], 0
        cur.append(h)
        size += n
    if cur:
        chunks.append(cur)
    for k, hs in enumerate(chunks, 1):
        out = [f'# Notes chunk {k:02d} of {len(chunks)}: {a.book} {a.chapter}',
               f'Write one JSON line per block to: {d / "notes_out" / f"chunk_{k:02d}.jsonl"}', '']
        for h in hs:
            b0 = by_hash[h][0]
            filed_all = sorted({tuple(map(int, v.split(':'))) for b in by_hash[h]
                                for v in b['filed']}, key=lambda v: bible.index[v])
            near = bible.around(filed_all)
            out += [f'### BLOCK {h}',
                    f'father: {b0["father"]} (c. {b0["year"]}; {b0["category"]}'
                    + ('; condemned by a council' if b0['condemned'] else '') + ')',
                    'filed in: ' + '; '.join(b['file'] for b in by_hash[h]),
                    f'source: {b0["source_title"] or "(no title)"} | {b0["source_url"] or "(no url)"}',
                    f'writings_path: {writings_path(b0["source_url"]) or "(none)"}',
                    f'chars: {b0["chars"]}',
                    'KJV, filed range and 3 verses either side:']
            out += [f'  {vs(v)}{" *" if v in filed_all else "  "} {bible.text[v]}' for v in near]
            out += ['quote:', '<<<', b0['quote'], '>>>', '']
        (chunks_dir / f'chunk_{k:02d}.md').write_text('\n'.join(out))
    total = sum(by_hash[h][0]['chars'] for h in by_hash)
    print(f'{a.book} {a.chapter} at {head[:10]}: {len(blocks)} blocks in '
          f'{len({b["file"] for b in blocks})} files, {len(by_hash)} distinct quotes, '
          f'{total:,} chars')
    print(f'notes cached: {len(by_hash) - len(todo)}; to write: {len(todo)} '
          f'in {len(chunks)} chunk(s) under {chunks_dir.relative_to(ROOT)}')


# ---------------------------------------------------------------- notes

def validate_note(n, block, bible):
    errs = []
    if n.get('voice') not in VOICES:
        errs.append(f'voice must be one of {sorted(VOICES)}')
    verses = n.get('verses')
    if not isinstance(verses, dict):
        return errs + ['verses must be an object {"C:V": {...}}']
    q = norm(block['quote'])
    for k, v in verses.items():
        try:
            if parse_vs(k) not in bible.index:
                errs.append(f'{k} is not a KJV verse of {bible.book}')
        except ValueError as e:
            errs.append(str(e))
        if not isinstance(v, dict) or v.get('level') not in LEVELS:
            errs.append(f'{k}: level must be one of {sorted(LEVELS)}')
            continue
        if not v.get('gist'):
            errs.append(f'{k}: gist missing')
        if not v.get('quote') or norm(v['quote']) not in q:
            errs.append(f'{k}: quote is not verbatim in the block: {v.get("quote", "")[:80]!r}')
        if len(verses) >= 2:
            if not v.get('spans'):
                errs.append(f'{k}: spans required (the note lists {len(verses)} verses)')
            elif span_intervals(block['quote'], v['spans']) is None:
                errs.append(f'{k}: a span\'s "from" or "to" is not exact text of the block (or "to" '
                            f'comes before "from"): {json.dumps(v["spans"])[:160]}')
    split = n.get('split')
    if split:
        if not isinstance(split, list) or len(split) < 2:
            errs.append('split must be null or a list of 2+ pieces')
        else:
            pos = -1
            for i, piece in enumerate(split):
                sw = piece.get('starts_with', '')
                at = block['quote'].find(sw) if sw else -1
                if i == 0:
                    at = 0
                elif at <= pos:
                    errs.append(f'split piece {i + 1}: starts_with not found verbatim (exact '
                                f'characters) after the previous piece: {sw[:60]!r}')
                pos = max(pos, at)
                try:
                    pv = [parse_vs(x) for x in piece.get('verses', [])]
                    if not pv or any(x not in bible.index for x in pv):
                        errs.append(f'split piece {i + 1}: verses missing or not KJV')
                except ValueError as e:
                    errs.append(f'split piece {i + 1}: {e}')
    if not isinstance(n.get('flags', []), list):
        errs.append('flags must be a list')
    return errs


def cmd_notes_check(a):
    bible = Bible(a.book)
    snap = snapshot_data(a.book, a.chapter)
    by_hash = {b['hash']: b for b in snap['blocks']}
    d = run_dir(a.book, a.chapter)
    files = [Path(f) for f in a.files] or sorted((d / 'notes_out').glob('*.jsonl'))
    bad = good = 0
    for f in files:
        for n in read_jsonl(f):
            if '_error' in n:
                print('BAD', n['_error'])
                bad += 1
                continue
            h = n.get('key')
            if h not in by_hash:
                print(f'BAD {f.name}: unknown key {h!r}')
                bad += 1
                continue
            errs = validate_note(n, by_hash[h], bible)
            if errs:
                bad += 1
                print(f'BAD {f.name} {h}:\n  ' + '\n  '.join(errs))
                continue
            n['book'] = a.book
            n['noted'] = datetime.date.today().isoformat()
            p = note_path(a.book, h)
            p.parent.mkdir(parents=True, exist_ok=True)
            write_json(p, n)
            good += 1
    missing = sorted({b['hash'] for b in snap['blocks'] if not note_complete(load_note(a.book, b['hash']))})
    print(f'cached {good}, rejected {bad}; blocks still without complete notes: {len(missing)}')
    for h in missing[:40]:
        print('  missing', h, by_hash[h]['file'])


# ---------------------------------------------------------------- duplicates

def words(text, exclude):
    return {w for w in norm(text).split() if len(w) >= 4 and w not in STOP and w not in exclude}


def cmd_dupes(a):
    snap = snapshot_data(a.book, a.chapter)
    bible = Bible(a.book)
    scripture = set(norm(' '.join(bible.text[v] for v in bible.order
                                  if a.chapter - 1 <= v[0] <= a.chapter + 1)).split())
    # modern authors' blocks are never curated, so never paired
    blocks = list({b['hash']: b for b in snap['blocks'] if not protected(b['file'])}.values())
    secondary = [b for b in blocks if b['catena'] or b['urlless']]
    primary = [b for b in blocks if not b['catena'] and not b['urlless']]
    pairs = []
    for s in secondary:
        ws = words(s['quote'], scripture)
        if len(ws) < 8:
            continue
        scored = []
        for p in primary:
            if p['father'] != s['father']:
                continue
            c = len(ws & words(p['quote'], scripture)) / len(ws)
            if c >= DUPE_MIN_CONTAINMENT:
                scored.append((c, p))
        for c, p in sorted(scored, key=lambda x: -x[0])[:2]:
            pairs.append((s, p, c))
    d = run_dir(a.book, a.chapter)
    out = [f'# Duplicate candidates: {a.book} {a.chapter}',
           f'Write one JSON line per pair to: {d / "dupes_out.jsonl"}', '']
    for k, (s, p, c) in enumerate(pairs, 1):
        out += [f'### PAIR {k}: secondary {s["hash"]} / primary {p["hash"]} (overlap {c:.2f})',
                f'secondary: {s["father"]} | {s["file"]} | {s["source_title"] or "(no title)"} | '
                f'{s["source_url"] or "(no url)"}',
                f'primary:   {p["father"]} | {p["file"]} | {p["source_title"]} | {p["source_url"]}',
                f'primary writings_path: {writings_path(p["source_url"]) or "(none)"}',
                'SECONDARY:', '<<<', s['quote'], '>>>', 'PRIMARY:', '<<<', p['quote'], '>>>', '']
    (d / 'dupe_pairs.md').write_text('\n'.join(out))
    write_json(d / 'dupe_pairs.json', [{'secondary': s['hash'], 'primary': p['hash'],
                                        'overlap': round(c, 3)} for s, p, c in pairs])
    print(f'{len(secondary)} secondary blocks (Catena Aurea or url-less), {len(pairs)} candidate '
          f'pairs -> {(d / "dupe_pairs.md").relative_to(ROOT)}')


def cmd_dupes_check(a):
    d = run_dir(a.book, a.chapter)
    pairs = {(p['secondary'], p['primary']) for p in load_json(d / 'dupe_pairs.json', [])}
    f = d / 'dupes_out.jsonl'
    if not pairs:
        write_json(d / 'dupes.json', [])
        print('no candidate pairs')
        return
    if not f.is_file():
        die(f'{f} missing')
    ok, errs = [], []
    for r in read_jsonl(f):
        key = (r.get('secondary'), r.get('primary'))
        if key not in pairs:
            errs.append(f'unknown pair {key}')
        elif not isinstance(r.get('same_passage'), bool) or not isinstance(r.get('contains_all'), bool):
            errs.append(f'{key}: same_passage and contains_all must be true/false')
        else:
            ok.append(r)
    missing = pairs - {(r['secondary'], r['primary']) for r in ok}
    for e in errs:
        print('BAD', e)
    for m in sorted(missing):
        print('MISSING verdict', m)
    write_json(d / 'dupes.json', ok)
    print(f'{len(ok)} verdicts recorded, {len(errs)} bad, {len(missing)} missing')


def dupe_verdicts(book, chapter):
    return load_json(run_dir(book, chapter) / 'dupes.json', [])


# ---------------------------------------------------------------- manifest

def ledger():
    return [json.loads(l) for l in LEDGER.read_text().splitlines() if l.strip()] if LEDGER.is_file() else []


def ledger_fields(p):
    """What the ledger keeps of a proposal, the reviewer's own words included (cmd_tick's note)."""
    out = {k: p[k] for k in ('action', 'file', 'hash', 'targets', 'reason')}
    if p.get('review'):
        out['review'] = p['review']
    return out


def signature(p):
    """A keep-one delete of an exact duplicate ('copies': 'extra') is a different decision from
    deleting every copy, so it signs differently: deciding one never suppresses the other."""
    sig = '|'.join([p['action'], p['file'], p['hash'], ','.join(sorted(p.get('targets', [])))])
    if p.get('near'):  # one decision per pair, apart from any other flag on the block
        return sig + '|near|' + '|'.join(p['near'])
    return sig + '|extra' if p.get('copies') == 'extra' else sig


def placement_verses(bible, note):
    """Where a block belongs: the verses it expounds; if none, the verses it applies."""
    vv = note.get('verses', {})
    exp = [k for k, v in vv.items() if v['level'] == 'expounds']
    return sorted({parse_vs(k) for k in (exp or vv)}, key=lambda v: bible.index[v])


def cmd_manifest(a):
    bible = Bible(a.book)
    snap = snapshot_data(a.book, a.chapter)
    blocks = snap['blocks']
    hashes = {b['hash']: b for b in blocks}
    decided = {e['signature'] for e in ledger()}
    kept = {(e['file'], e['hash']) for e in ledger() if e['status'] == 'applied' and e.get('action') == 'copy'}
    filings = book_filings(a.book)
    props = []

    def add(p):
        """One proposal per signature: two reasons to delete one block in one file (an exact
        duplicate, inside another block, a Catena copy of a primary) are one proposal, so ticking
        or rejecting one can't silently decide another. A delete removes every copy of the block
        in the file ('copies': 'all'), except an exact-duplicate delete, which keeps the best-sourced
        copy ('extra', signed apart: see signature)."""
        if protected(p['file']):  # modern authors: never curated, not even flagged
            return
        p['signature'] = signature(p)
        if p['signature'] in decided:
            return
        if p['action'] == 'delete':
            p.setdefault('copies', 'all')
        same = next((x for x in props if x['signature'] == p['signature']), None)
        if same is None:
            props.append(p)
            return
        if p['reason'] not in same['reason']:
            same['reason'] += '; also: ' + p['reason']
        for k in ('primary',):
            if p.get(k) and not same.get(k):
                same[k] = p[k]

    missing = [b for b in blocks if not load_note(a.book, b['hash'])]
    if missing:
        print(f'WARNING: {len(missing)} blocks have no notes; they get no proposals')
    # The same passage twice by one father, one copy inside the other (an editorial prefix, a
    # trailing '...', a different title spelling), in one file or in a file whose range contains this
    # one's (CLAUDE.md rule (a); the user, 2026-12-19, after widened ranges in 1 Samuel left six such
    # pairs that a same-file check missed): the smaller (or, for identical text, the worse-sourced,
    # or the narrower-filed) copy is a duplicate. The same block filed again under a containing range
    # is one too. Never delete a better-sourced block in favour of a worse-sourced host.
    # Overlapping filings where neither range contains the other can't lose a copy without leaving
    # verses: flagged for the user, as are long passages two such blocks share.
    by_father = {}
    for b in {(x['file'], x['hash']): x for x in blocks}.values():
        by_father.setdefault(b['father'], []).append(b)
    inside, inside_flag, overlap_flag = {}, {}, {}
    for fbs in by_father.values():
        for b in fbs:
            bf = set(b['filed'])
            for x in fbs:
                if (x['file'], x['hash']) == (b['file'], b['hash']):
                    continue
                xf = set(x['filed'])
                if not bf & xf:
                    continue
                if x['hash'] == b['hash']:  # one block filed twice by this father
                    if bf < xf:
                        if source_rank(x) >= source_rank(b):
                            inside[(b['file'], b['hash'])] = x
                            break
                        inside_flag[(b['file'], b['hash'])] = x  # the wider copy is worse sourced
                    elif not (xf < bf):
                        overlap_flag.setdefault((b['file'], b['hash']), (x, 'is also filed in'))
                    continue
                if not contained(b['quote'], x['quote']):
                    continue
                if not bf <= xf:  # the host's filing doesn't cover this one's verses
                    if xf <= bf and contained(x['quote'], b['quote']):
                        continue  # the same text, x the narrower filing: x's own check decides it
                    overlap_flag.setdefault((b['file'], b['hash']), (x, 'has its text inside'))
                    continue
                rb, rx = source_rank(b), source_rank(x)
                same = contained(x['quote'], b['quote'])  # identical once normalized
                if rx > rb or (rx == rb and (not same or bf < xf or (bf == xf and x['hash'] < b['hash']))):
                    inside[(b['file'], b['hash'])] = x
                    break
                if not same or bf < xf:  # inside a worse-sourced block (or the same text, filed
                    inside_flag[(b['file'], b['hash'])] = x  # wider but worse sourced): the user decides
    for (bfile, bh), (x, how) in list(overlap_flag.items()):
        if (bfile, bh) in inside or (bfile, bh) in inside_flag:
            del overlap_flag[(bfile, bh)]
    near = [(s, g, own) for s, g, own in near_pairs(blocks)
            if not any((k['file'], k['hash']) in inside and signature(
                {'action': 'delete', 'file': k['file'], 'hash': k['hash']}) not in decided
                for k in (s, g))]  # an undecided delete of either comes first
    near_keys = {frozenset([(s['file'], s['hash']), (g['file'], g['hash'])]) for s, g, _ in near}
    shared_flag = {}
    for fbs in by_father.values():
        for i, b in enumerate(fbs):
            for x in fbs[i + 1:]:
                if (x['hash'] == b['hash'] or not set(b['filed']) & set(x['filed'])
                        or (b['file'], b['hash']) in inside or (x['file'], x['hash']) in inside
                        or (b['file'], b['hash']) in overlap_flag or (x['file'], x['hash']) in overlap_flag
                        or frozenset([(b['file'], b['hash']), (x['file'], x['hash'])]) in near_keys
                        or contained(b['quote'], x['quote']) or contained(x['quote'], b['quote'])):
                    continue
                n = shared_run(b['quote'], x['quote'])
                if n:
                    shared_flag[(b['file'], b['hash'])] = (x, n)
    seen_in_file = {}
    pending_splits = []
    for b in blocks:
        if protected(b['file']):  # modern authors: never curated (no split pending either)
            continue
        key = (b['file'], b['hash'])
        if key in seen_in_file:
            add({'action': 'delete', 'file': b['file'], 'hash': b['hash'], 'targets': [],
                 'father': b['father'], 'title': b['source_title'],
                 'reason': 'exact duplicate of another block in the same file', 'copies': 'extra'})
            continue
        seen_in_file[key] = b
        if key in inside:  # decided after the loop, once the host's own proposals are known
            continue
        if key in inside_flag:
            x = inside_flag[key]
            add({'action': 'flag', 'file': b['file'], 'hash': b['hash'], 'targets': [],
                 'father': b['father'], 'title': b['source_title'],
                 'reason': (f'it is filed again ({x["hash"]}) in {where(x, b)}' if x['hash'] == b['hash']
                            else f'its text is inside {x["hash"]} in {where(x, b)}')
                           + f', which is less well sourced ({x["source_title"] or "no title"}): keep both, '
                           'or merge by hand'})
        if key in overlap_flag:
            x, how = overlap_flag[key]
            rng = ('that filing is narrower than this one' if set(x['filed']) < set(b['filed'])
                   else 'neither range contains the other')
            add({'action': 'flag', 'file': b['file'], 'hash': b['hash'], 'targets': [],
                 'father': b['father'], 'title': b['source_title'],
                 'reason': f'duplicate in an overlapping filing: {how} {x["hash"]} in {x["file"]}, '
                           f'and {rng}: unless a move or delete proposed for it shows a filed verse it doesn\'t '
                           'treat, trim or split one by hand, keeping every verse covered (CLAUDE.md: never one '
                           'passage in overlapping filings)'})
        if key in shared_flag:
            x, n = shared_flag[key]
            add({'action': 'flag', 'file': b['file'], 'hash': b['hash'], 'targets': [],
                 'father': b['father'], 'title': b['source_title'],
                 'reason': f'partial duplicate: shares a {n}-word passage with {x["hash"]} in '
                           + ('the same file' if x['file'] == b['file'] else f'{x["file"]} (an overlapping filing)')
                           + ': if it is the same commentary (not one Scripture quotation both cite), trim '
                           'one by hand, keeping each verse covered'})
        n = load_note(a.book, b['hash'])
        if not n:
            continue
        filed = [parse_vs(v) for v in b['filed']]
        rel = placement_verses(bible, n)
        for flag in n.get('flags', []):
            add({'action': 'flag', 'file': b['file'], 'hash': b['hash'], 'targets': [],
                 'father': b['father'], 'title': b['source_title'], 'reason': flag})
        if n.get('split'):
            pieces = []
            for piece in n['split']:
                pv = sorted({parse_vs(x) for x in piece['verses']}, key=lambda v: bible.index[v])
                pieces.append([range_name(a.book, r) for r in placement_runs(bible, pv)])
            # Pieces already in another block of the same father are dropped (a trim), but only
            # once every block's proposals are known: see pending_splits after the loop.
            pending_splits.append((b, n, pieces))
            continue
        if not rel:
            add({'action': 'flag', 'file': b['file'], 'hash': b['hash'], 'targets': [],
                 'father': b['father'], 'title': b['source_title'],
                 'reason': f'expounds no verse of {a.book} (filed {Path(b["file"]).stem}); '
                           'a cross-reference or misfiled'})
            continue
        rel = [v for r in placement_runs(bible, rel) for v in r]
        if rel == filed:
            continue
        # Copies of the same quote already filed elsewhere by this folder, in any chapter, count as placed.
        here = Path(b['file']).stem
        other_files = set(filings.get((b['father'], b['hash']), [])) - {here}
        targets = [range_name(a.book, r) for r in placement_runs(bible, rel)]
        if here in targets:
            extra = [t for t in targets if t != here and t not in other_files]
            if extra:
                add({'action': 'copy', 'file': b['file'], 'hash': b['hash'], 'targets': extra,
                     'father': b['father'], 'title': b['source_title'],
                     'reason': 'also expounds ' + ', '.join(extra) + '; keep it here and add copies'})
            continue
        targets = [t for t in targets if t not in other_files]
        if not targets and key in inside_flag:
            continue  # flagged above: a worse-sourced copy elsewhere is no reason to delete this one
        if not targets:
            # The other copies are on other verses (one whose range covers this filing is handled above
            # as an overlapping duplicate), so CLAUDE.md gives no reason to delete. This was a DELETE
            # until 2026-12-22: 56 of 64 were rejected, and 3 of the 8 applied were wrong. A block a
            # reviewer already chose to keep here (an applied COPY, a rejected delete) is not raised again.
            if key not in kept and not set(n['verses']) & set(b['filed']) and signature({'action': 'delete', 'file': b['file'], 'hash': b['hash']}) not in decided:
                add({'action': 'flag', 'file': b['file'], 'hash': b['hash'], 'targets': [],
                     'father': b['father'], 'title': b['source_title'],
                     'reason': f'its notes name no verse of {here}, and the verses they name already hold a copy: '
                               + ', '.join(sorted(other_files)) + f'. If it does treat {here}, amend the note; '
                               'remove it only if it says nothing about that verse'})
            continue
        kind = ('narrower' if set(rel) < set(filed) else 'wider' if set(rel) > set(filed)
                else 'different')
        add({'action': 'move', 'file': b['file'], 'hash': b['hash'], 'targets': targets,
             'father': b['father'], 'title': b['source_title'],
             'reason': f'filed {Path(b["file"]).stem.split(" ")[-1]}, expounds '
                       + ', '.join(vs(v) for v in rel) + f' ({kind})'})

    # Blocks that won't stay where they are: a block another proposal relies on as "already
    # holding" some text (a split's dropped piece, a duplicate's primary, a same-file host) must
    # not be one of these, or the text leaves with it.
    leaving = {(x['file'], x['hash']) for x in props
               if x['action'] == 'move' or (x['action'] == 'delete' and x.get('copies') != 'extra')}
    leaving |= {(b['file'], b['hash']) for b, _, _ in pending_splits}

    for r in dupe_verdicts(a.book, a.chapter):
        s, p = hashes.get(r['secondary']), hashes.get(r['primary'])
        if not s or not p or not r['same_passage']:
            continue
        s_files = [x for x in blocks if x['hash'] == s['hash']]
        p_verses = {v for x in blocks if x['hash'] == p['hash'] and (x['file'], x['hash']) not in leaving
                    for v in x['filed']}
        for sf in s_files:
            covered = set(sf['filed']) <= p_verses
            if r['contains_all'] and covered:
                add({'action': 'delete', 'file': sf['file'], 'hash': s['hash'], 'targets': [],
                     'father': s['father'], 'title': s['source_title'], 'primary': p['hash'],
                     'reason': f'same passage as {p["file"]} ({p["source_title"]}), which contains '
                               'all of it and covers its verses'})
            else:
                why = [] if r['contains_all'] else ['primary lacks: ' + r.get('missing', '?')]
                if not covered:
                    why.append('primary covers only ' + ','.join(sorted(p_verses))
                               + ' (once its own proposals are applied)')
                add({'action': 'flag', 'file': sf['file'], 'hash': s['hash'], 'targets': [],
                     'father': s['father'], 'title': s['source_title'],
                     'reason': f'same passage as {p["hash"]} in {p["file"]} but kept: ' + '; '.join(why)})

    leaving |= {(x['file'], x['hash']) for x in props if x['action'] == 'delete' and x.get('copies') != 'extra'}
    for b, n, pieces in pending_splits:
        q = b['quote']
        starts = [0] + [q.find(pc['starts_with']) for pc in n['split'][1:]] + [len(q)]
        dropped = []
        for i in range(len(pieces)):
            piece = norm(q[starts[i]:starts[i + 1]])
            want = {vs(parse_vs(x)) for x in n['split'][i]['verses']}
            host = next((x for x in blocks if x['father'] == b['father'] and x['hash'] != b['hash']
                         and want <= set(x['filed'])
                         and (x['file'], x['hash']) not in inside and (x['file'], x['hash']) not in leaving
                         and source_rank(x) >= source_rank(b)
                         and piece and piece in norm(x['quote'])), None)
            if host:
                dropped.append(f'piece {i + 1} is already in {Path(host["file"]).stem} '
                               f'({host["hash"]}): dropped')
                pieces[i] = []
        targets = [t for ts in pieces for t in ts]
        add({'action': 'split', 'file': b['file'], 'hash': b['hash'], 'targets': targets,
             'pieces': [{'starts_with': pc['starts_with'] if i else '', 'targets': ts}
                        for i, (pc, ts) in enumerate(zip(n['split'], pieces))],
             'father': b['father'], 'title': b['source_title'],
             'reason': '; '.join([n.get('split_reason', 'separate stretches on different verses')]
                                 + dropped)})

    # Same-file duplicates: delete the smaller copy, unless its host is itself proposed to move,
    # split or be deleted (then the copy may be all that stays on this verse: flag it instead).
    for (file, h), x in inside.items():
        b = next(y for y in blocks if y['file'] == file and y['hash'] == h)
        what = f'it is filed again ({h}) in' if x['hash'] == h else f'its text is inside {x["hash"]} in'
        if (x['file'], x['hash']) in leaving:
            add({'action': 'flag', 'file': file, 'hash': h, 'targets': [], 'father': b['father'],
                 'title': b['source_title'],
                 'reason': f'{what} {where(x, b)}, which is itself proposed to '
                           'move, split or be deleted: decide this copy after that is applied'})
        else:
            bn, xn = load_note(a.book, h) or {}, load_note(a.book, x['hash']) or {}
            lost = sorted(set(bn.get('verses', {})) & set(b['filed']) - set(xn.get('verses', {})),
                          key=lambda v: parse_vs(v))
            add({'action': 'delete', 'file': file, 'hash': h, 'targets': [], 'father': b['father'],
                 'title': b['source_title'],
                 'reason': f'{what} {where(x, b)} ({x["source_title"]}), sourced at least as well'
                           + (f'; the host\'s notes don\'t list {", ".join(lost)}: amend them (plan '
                              'reports nothing here), or no summary counts the passage there' if lost else '')})

    # Near copies are flagged, never proposed for deletion: whether they are one passage, and what
    # of the wording to merge first, is a judgement (the user, 2026-12-22, after ten such pairs
    # survived the Romans run, some missed and some unread among 577 flags).
    # Last, once every move, split and delete is known: a copy about to leave can't be the one kept.
    leaving = {(x['file'], x['hash']) for x in props if x['action'] in ('move', 'split')
               or (x['action'] == 'delete' and x.get('copies') != 'extra')}
    for s, g, own in near:
        add({'action': 'flag', 'file': s['file'], 'hash': s['hash'], 'targets': [],
             'father': s['father'], 'title': s['source_title'], 'near': [g['file'], g['hash']],
             'reason': near_reason(s, g, own, leaving)})

    order = {'move': 0, 'copy': 1, 'split': 2, 'delete': 3, 'flag': 4}
    props.sort(key=lambda p: (order[p['action']], p['file'], p['hash']))
    for i, p in enumerate(props, 1):
        p['id'] = f'P{i:03d}'
    d = run_dir(a.book, a.chapter)
    # Keep the user's ticks across regenerations (matched by signature, not by id).
    old_ticks = {}
    if (d / 'manifest.md').is_file() and (d / 'manifest.json').is_file():
        old_sig = {p['id']: p['signature'] for p in load_json(d / 'manifest.json', [])}
        for line in (d / 'manifest.md').read_text().splitlines():
            m = re.match(r'- \[([xX-])\] (P\d{3}) ', line)
            if m and m[2] in old_sig:
                old_ticks[old_sig[m[2]]] = m[1].lower()
    write_json(d / 'manifest.json', props)
    lines = [f'# Proposals: {a.book} {a.chapter} (snapshot {snap["commit"][:10]})', '',
             'Tick each line: [x] apply, [-] reject (recorded, never proposed again), '
             '[ ] undecided (proposed again next run). Flags are informational: [x] or [-] only '
             'records that you saw them, except a near-duplicate: merge and delete by hand, or [-] if '
             'they are two passages. Then run `vs.py apply`.', '']
    for p in props:
        tgt = (' -> ' + ' + '.join(p['targets'])) if p['targets'] else ''
        tick = old_ticks.get(p['signature'], ' ')
        lines.append(f'- [{tick}] {p["id"]} {p["action"].upper()} `{p["file"]}`{tgt}')
        lines.append(f'      {p["father"]} | {p["title"] or "(no title)"} | {p["hash"]}')
        lines.append(f'      why: {p["reason"]}')
        b = next(x for x in blocks if x['hash'] == p['hash'])
        lines.append(f'      text: {b["quote"][:160].replace(chr(10), " ")}...')
        n = load_note(a.book, p['hash'])
        if n:
            for k, v in n['verses'].items():
                lines.append(f'      {k} ({v["level"]}): {v["gist"]}')
        lines.append('')
    (d / 'manifest.md').write_text('\n'.join(lines))
    counts = {k: sum(p['action'] == k for p in props) for k in order}
    print(f'{len(props)} proposals {counts}')
    print(f'Proposals list for the user (give them this full path): {d / "manifest.md"}')


# ---------------------------------------------------------------- apply

def block_literal(fields, quote):
    if "'''" in quote:
        die("a split piece contains ''' : split it by hand")
    out = ["[[commentary]]", "quote='''", quote.strip(), "'''"]
    for k, v in fields.items():
        if k == 'quote':
            continue
        out.append(f'{k}={json.dumps(v, ensure_ascii=False) if isinstance(v, str) else v}')
    return '\n'.join(out) + '\n'


def contained(a, b):
    """True if quote a's text is inside quote b's (normalized: case, punctuation, quote marks and
    whitespace ignored), and a is at least NEAR_DUP_MIN_CHARS long once normalized."""
    na, nb = norm(a), norm(b)
    return len(na) >= NEAR_DUP_MIN_CHARS and na in nb


@functools.lru_cache(maxsize=100_000)
def shingles(s, n=4):
    w = norm(s).split()
    return frozenset(tuple(w[i:i + n]) for i in range(len(w) - n + 1))


def near_contained(a, b):
    """None unless quote a is nearly all inside quote b, which is at least as long (NEAR_DUP_MIN_SHARE);
    then the phrases only a has (normalized; [] when b has all its words in order), so whoever
    decides sees what a delete would lose."""
    wa, wb = norm(a).split(), norm(b).split()
    if len(wa) < NEAR_DUP_MIN_WORDS or len(wa) > len(wb):
        return None
    sa = shingles(a)
    if len(sa & shingles(b)) < NEAR_DUP_MIN_SHARE * len(sa):
        return None
    ops = difflib.SequenceMatcher(None, wa, wb, autojunk=False).get_opcodes()
    return [' '.join(wa[i:j]) for op, i, j, _, _ in ops if op != 'equal' and j > i]


def near_pairs(blocks):
    """One father's near-identical blocks in one file or in overlapping filings, that `contained`
    misses: [(shorter, longer, phrases only the shorter has)], each pair once. Modern authors are
    left out (PROTECTED_FOLDERS)."""
    by_father, out = {}, []
    for b in {(x['file'], x['hash']): x for x in blocks if not protected(x['file'])}.values():
        by_father.setdefault(b['father'], []).append(b)
    for fbs in by_father.values():
        for i, b in enumerate(fbs):
            for x in fbs[i + 1:]:
                if (x['hash'] == b['hash'] or not set(b['filed']) & set(x['filed'])
                        or contained(b['quote'], x['quote']) or contained(x['quote'], b['quote'])):
                    continue
                for s, g in ((b, x), (x, b)):
                    own = near_contained(s['quote'], g['quote'])
                    if own is not None:
                        out.append((s, g, own))
                        break
    return out


def near_reason(s, g, own, leaving=frozenset()):
    """The flag on the shorter block s of a near pair: what only it has, and which copy can go. The
    copy that stays must cover the other's verses and be sourced at least as well (CLAUDE.md)."""
    out = (f'near-duplicate: nearly all of it is in {g["hash"]} in '
           + ('the same file' if g['file'] == s['file'] else g['file'])
           + '; only here: ' + ('; '.join(f'"{o}"' for o in own) or 'nothing'))
    if s['source_url'] and g['source_url'] and s['source_url'] != g['source_url']:
        out += ('; they cite different pages: check in the source that it is one passage, not one verse '
                'quoted in two works (a bare quotation may be a comment cut short: extend it)')
    if {(s['file'], s['hash']), (g['file'], g['hash'])} & leaving:
        return out + ('. One of the two is itself proposed to move, split or be deleted: decide after '
                      'that is applied, from a new manifest')
    sf, gf = set(s['filed']), set(g['filed'])
    if sf <= gf and source_rank(g) >= source_rank(s):
        return out + '. If it is one passage, merge that wording into the other, then delete this one'
    if gf <= sf and source_rank(s) >= source_rank(g):
        return out + ('. If it is one passage, KEEP this one (filed wider or better sourced): merge the '
                      'other\'s extra text into it, then delete the other')
    return out + ('. If it is one passage, merge by hand: neither copy can simply go (the wider filing is '
                  'the worse sourced, or neither range contains the other); keep every verse covered')


def where(x, b):
    """Where host x sits, from block b's side: its own file, or a file whose range contains b's."""
    return 'the same file' if x['file'] == b['file'] else f'{x["file"]}, whose range contains this one'


def shared_run(a, b, min_words=OVERLAP_MIN_WORDS):
    """Length in words of the longest passage quotes a and b share (normalized), if min_words or
    more; else 0. A cheap 8-word-shingle test first, so unrelated pairs cost nothing."""
    wa, wb = norm(a).split(), norm(b).split()
    if min(len(wa), len(wb)) < min_words:
        return 0
    sh = {tuple(wa[i:i + 8]) for i in range(len(wa) - 7)}
    if not any(tuple(wb[i:i + 8]) in sh for i in range(len(wb) - 7)):
        return 0
    m = difflib.SequenceMatcher(None, wa, wb, autojunk=False).find_longest_match(0, len(wa), 0, len(wb))
    return m.size if m.size >= min_words else 0


def overlap_duplicates(book, bible, paths):
    """After an apply: one father's same passage in two filings whose ranges overlap, at least one
    of them a touched path (a widened range can make two old blocks overlap). [(path, hash, other
    path, other hash, how)]. The next snapshot + manifest proposes the delete (or a flag)."""
    books = canonical_books()
    out, seen = [], set()

    def filed(f):
        pr = parse_range(f.stem, books)
        if not pr or pr[0] != book:
            return None
        try:
            return set(bible.span(pr[1], pr[2]))
        except ValueError:
            return None

    def quotes(f):
        return [parse_block(t)['quote'] for t in split_blocks(f.read_text(encoding='utf-8'))[1]]

    for t in paths:
        f = ROOT / t
        if not f.is_file() or protected(t):
            continue
        mine = filed(f)
        if not mine:
            continue
        mq = quotes(f)
        for g in sorted(f.parent.glob(f'{book} *.toml')):
            other = filed(g)
            if not other or not mine & other:
                continue
            gq = quotes(g)
            for q in mq:
                for r in gq:
                    hq, hr = quote_hash(q), quote_hash(r)
                    if g == f and hq == hr:
                        continue  # one block (an exact duplicate in one file is manifest's job)
                    key = frozenset([(t, hq), (str(g.relative_to(ROOT)), hr)])
                    if key in seen:
                        continue
                    how = ('the same block' if hq == hr else 'inside' if contained(q, r)
                           else 'contains' if contained(r, q)
                           else 'nearly the same as' if near_contained(q, r) is not None
                           or near_contained(r, q) is not None else None)
                    if how:
                        seen.add(key)
                        out.append((t, hq, str(g.relative_to(ROOT)), hr, how))
    return out


NEAR_DUPES = []  # (target file, appended hash, existing hash, how): same passage twice in one file


def source_rank(fields):
    """How well a block is sourced: a url beats none; a primary beats a Catena Aurea excerpt."""
    title = fields.get('source_title') or ''
    return (bool(fields.get('source_url')), not title.startswith('Catena Aurea'))


def append_block(path, block_text, leaving=frozenset()):
    """Append a block. A file already holding the same passage is not given it twice (a copy, move
    or split piece onto a filing that exists must not duplicate it):
    - same quote, or the new quote's text is inside a block already there that is sourced at least
      as well (source_rank): not appended;
    - otherwise appended, and if the new quote contains a block already there (or is inside a
      worse-sourced one) the pair goes in NEAR_DUPES for `apply` to report: the next `manifest`
      proposes deleting the redundant one, for its own reviewer.
    `leaving`: (file, hash) of blocks other proposals of this apply will move, split or delete:
    they are no host, since they won't stay. Returns True if appended."""
    path.parent.mkdir(exist_ok=True)
    if path.is_file():
        old = path.read_text(encoding='utf-8')
        new = parse_block(block_text)
        q = new['quote']
        h = quote_hash(q)
        rel = str(path.relative_to(ROOT))
        existing = [f for f in (parse_block(t) for t in split_blocks(old)[1])
                    if (rel, quote_hash(f['quote'])) not in leaving]
        same = [f for f in existing if quote_hash(f['quote']) == h]
        if same and all(source_rank(f) >= source_rank(new) for f in same):
            print(f'  already in {rel}: not appended again')
            return False
        host = next((f for f in existing if quote_hash(f['quote']) != h and contained(q, f['quote'])
                     and source_rank(f) >= source_rank(new)), None)
        if host is not None:  # checked before any upgrade cut: nothing is cut unless the block is appended
            print(f'  its text is already in {rel} (block {quote_hash(host["quote"])}): not appended')
            return False
        if same:  # the same text, less well sourced (a Catena or url-less copy): keep the better source
            for _ in same:
                cut_block(path, h)
            old = path.read_text(encoding='utf-8') if path.is_file() else ''
            existing = [f for f in existing if quote_hash(f['quote']) != h]
            NEAR_DUPES.append((rel, h, h, 'replaced a less well sourced copy of the same text:'))
            print(f'  {rel}: replaced a less well sourced copy of the same text')
        host = next((f for f in existing if contained(q, f['quote'])
                     and source_rank(f) >= source_rank(new)), None)
        if host is not None:
            print(f'  its text is already in {rel} (block {quote_hash(host["quote"])}): not appended')
            return False
        for f in existing:
            if contained(f['quote'], q):
                NEAR_DUPES.append((rel, h, quote_hash(f['quote']), 'contains'))
            elif contained(q, f['quote']):
                NEAR_DUPES.append((rel, h, quote_hash(f['quote']), 'is inside a less well sourced'))
        path.write_text((old.rstrip('\n') + '\n\n' if old.strip() else '') + block_text.rstrip('\n') + '\n',
                        encoding='utf-8')
    else:
        path.write_text(block_text.rstrip('\n') + '\n', encoding='utf-8')
    return True


def cut_block(path, h, worst=False):
    """Remove the first block whose quote hashes to h (with worst=True: the least well sourced of
    them, so a keep-one delete keeps the best source); return its text. Other blocks keep their bytes."""
    pre, texts = split_blocks(path.read_text(encoding='utf-8'))
    order = list(enumerate(texts))
    if worst:
        order.sort(key=lambda it: source_rank(parse_block(it[1])))  # stable: first of the worst
    for i, t in order:
        if quote_hash(parse_block(t)['quote']) == h:
            rest = texts[:i] + texts[i + 1:]
            if rest:
                body = pre + ''.join(rest)
                path.write_text(body.rstrip('\n') + '\n', encoding='utf-8')
            else:
                path.unlink()
            return t
    die(f'{path.relative_to(ROOT)}: no block {h} (changed since the snapshot? re-run snapshot)')


def cut_all(path, h):
    """Remove every copy of block h from a file (a move or split takes the block away entirely, an
    exact duplicate included); return the text of the best-sourced copy, the one to carry."""
    copies = []
    while path.is_file() and any(quote_hash(parse_block(x)['quote']) == h
                                 for x in split_blocks(path.read_text(encoding='utf-8'))[1]):
        copies.append(cut_block(path, h))
    if not copies:
        die(f'{path.relative_to(ROOT)}: no block {h} (changed since the snapshot? re-run snapshot)')
    return max(copies, key=lambda t: source_rank(parse_block(t)))


def file_sha(path):
    """sha1 of a file's bytes, or 'deleted' if it doesn't exist."""
    return hashlib.sha1(path.read_bytes()).hexdigest() if path.is_file() else 'deleted'


def stem_verses(bible, stem, book):
    """The verses of `book` a filename stem names ('Acts 15_1-20' -> {(15,1)...(15,20)})."""
    pr = parse_range(stem, canonical_books())
    if not pr or pr[0] != book or pr[1] not in bible.index or pr[2] not in bible.index:
        return set()
    return set(bible.order[bible.index[pr[1]]: bible.index[pr[2]] + 1])


def conflict_losers(book, chapter, props, runnable, leaving=frozenset()):
    """Two approved proposals on one block: a delete of a duplicate (it has a primary) and a move,
    copy or split. The delete wins only if its primary is filed on every verse the other proposal
    would file the block on (and, for a copy, the verses it stays on): then nothing is lost by
    deleting. Otherwise the move/copy/split wins (and the delete is superseded when it runs).
    Only proposals that will actually run this time (approved, not yet decided, not in a dirty
    folder) count, so a loser is never recorded for a winner that gets skipped.
    Returns {proposal id: why it is superseded}."""
    bible = Bible(book)
    live = [props[pid] for pid in runnable]
    by_block = {}
    for p in live:
        by_block.setdefault((p['file'], p['hash']), []).append(p)
    verdicts = {r['secondary']: r['primary'] for r in dupe_verdicts(book, chapter)
                if r.get('same_passage') and r.get('contains_all')}
    filings, losers = None, {}
    for (file, h), ps in by_block.items():
        # A keep-one delete ('extra') always leaves a copy behind: it never beats a move.
        dels = [p for p in ps if p['action'] == 'delete' and p.get('copies') != 'extra'
                and (p.get('primary') or verdicts.get(h))]
        others = [p for p in ps if p['action'] in ('move', 'copy', 'split')]
        if not dels or not others:
            continue
        if filings is None:
            filings = book_filings(book)
        folder = file.split('/')[0]
        for d in dels:
            primary = d.get('primary') or verdicts[h]
            p_verses = set().union(*[stem_verses(bible, st, book) for st in filings.get((folder, primary), [])
                                     if (f'{folder}/{st}.toml', primary) not in leaving])
            for o in others:
                stems = list(o['targets']) + ([Path(file).stem] if o['action'] == 'copy' else [])
                want = set().union(*[stem_verses(bible, st, book) for st in stems])
                if want and want <= p_verses:
                    losers[o['id']] = (f'{d["id"]} deletes this duplicate: its primary {primary} is filed '
                                       f'on every verse {o["action"]} would put it on')
                else:
                    verb = {'move': 'moves', 'copy': 'copies', 'split': 'splits'}[o['action']]
                    losers[d['id']] = (f'{o["id"]} {verb} this block onto verses its primary '
                                       f'{primary} does not cover')
    return losers


def cmd_apply(a):
    d = run_dir(a.book, a.chapter)
    props = {p['id']: p for p in load_json(d / 'manifest.json', [])}
    ticks = {}
    for line in (d / 'manifest.md').read_text().splitlines():
        m = re.match(r'- \[([ xX-])\] (P\d{3}) ', line)
        if m:
            ticks[m[2]] = m[1].lower()
    # Folders with uncommitted changes may have an import running: skip them. Changes this skill
    # made itself don't count: a path is ours only while its content is still what an apply wrote
    # (work/*/apply_hashes.json), so a committed path another session edits later counts as dirty.
    own = set()
    for f in WORK.glob('*/apply_hashes.json'):
        for path, h in load_json(f, {}).items():
            if file_sha(ROOT / path) == h:
                own.add(path)
    dirty = set()
    for line in git('status', '--porcelain', '--untracked-files=all').splitlines():
        path = line[3:].strip().strip('"')
        if path not in own:
            dirty.add(path.split('/')[0])
    done = {e['signature'] for e in ledger() if e['status'] in ('applied', 'rejected', 'superseded')}
    touched, applied, rejected, skipped = set(), 0, 0, []
    today = datetime.date.today().isoformat()
    runnable = {pid for pid, t in ticks.items()
                if t == 'x' and props[pid]['signature'] not in done
                and not protected(props[pid]['file'])
                and (props[pid]['action'] == 'flag' or a.allow_dirty
                     or props[pid]['file'].split('/')[0] not in dirty)}
    moving = frozenset((props[pid]['file'], props[pid]['hash']) for pid in runnable
                       if props[pid]['action'] in ('move', 'split'))
    losers = conflict_losers(a.book, a.chapter, props, runnable, moving)
    leaving = frozenset((props[pid]['file'], props[pid]['hash']) for pid in runnable
                        if pid not in losers and (props[pid]['action'] in ('move', 'split') or (
                            props[pid]['action'] == 'delete' and props[pid].get('copies') != 'extra')))
    NEAR_DUPES.clear()
    with LEDGER.open('a') as led:
        for pid, tick in ticks.items():
            p = props[pid]
            if p['signature'] in done:
                continue
            if tick == 'x' and pid in losers:
                print(f'SUPERSEDED {pid}: {losers[pid]}')
                led.write(json.dumps({'date': today, 'status': 'superseded', 'signature': p['signature'],
                                      **ledger_fields(p),
                                      'superseded_by': losers[pid]}, ensure_ascii=False) + '\n')
                continue
            if tick == '-':
                led.write(json.dumps({'date': today, 'status': 'rejected', 'signature': p['signature'],
                                      **ledger_fields(p)},
                                     ensure_ascii=False) + '\n')
                rejected += 1
                continue
            if tick != 'x':
                continue
            if p.get('near'):  # nothing to apply; recording it would hide a pair still filed twice
                skipped.append(f'{pid}: a near-duplicate is settled by hand (merge, then delete one copy) '
                               'or rejected with [-]; [x] does nothing')
                continue
            if protected(p['file']):  # a manifest written before the rule: never applied
                skipped.append(f'{pid}: {p["file"].split("/")[0]}/ is a modern author, never curated')
                continue
            folder = p['file'].split('/')[0]
            if p['action'] != 'flag' and folder in dirty and not a.allow_dirty:
                skipped.append(f'{pid}: {folder}/ has uncommitted changes (another session?)')
                continue
            src = ROOT / p['file']
            # An earlier proposal of this run (or a later edit) may already have moved or deleted
            # the block (two approved proposals on one block): record it, don't crash.
            if p['action'] != 'flag' and not (src.is_file() and any(
                    quote_hash(parse_block(x)['quote']) == p['hash']
                    for x in split_blocks(src.read_text(encoding='utf-8'))[1])):
                print(f'SUPERSEDED {pid}: block {p["hash"]} is no longer in {p["file"]}')
                led.write(json.dumps({'date': today, 'status': 'superseded', 'signature': p['signature'],
                                      **ledger_fields(p)},
                                     ensure_ascii=False) + '\n')
                continue
            if p['action'] == 'copy':
                _, texts = split_blocks(src.read_text(encoding='utf-8'))
                t = max((x for x in texts if quote_hash(parse_block(x)['quote']) == p['hash']),
                        key=lambda x: source_rank(parse_block(x)))  # carry the best-sourced copy
                for tgt in p['targets']:
                    append_block(src.parent / f'{tgt}.toml', t, leaving)
                    touched.add(str((src.parent / f'{tgt}.toml').relative_to(ROOT)))
            elif p['action'] == 'move':
                t = cut_all(src, p['hash'])
                for tgt in p['targets']:
                    append_block(src.parent / f'{tgt}.toml', t, leaving)
                    touched.add(str((src.parent / f'{tgt}.toml').relative_to(ROOT)))
            elif p['action'] == 'split':
                t = cut_all(src, p['hash'])
                fields = parse_block(t)
                q = fields['quote']
                starts = [0] + [q.find(pc['starts_with']) for pc in p['pieces'][1:]]
                if any(s <= 0 for s in starts[1:]) or starts != sorted(starts):
                    die(f'{pid}: split anchors no longer match')
                bounds = starts + [len(q)]
                for pc, x, y in zip(p['pieces'], bounds, bounds[1:]):
                    for tgt in pc['targets']:
                        append_block(src.parent / f'{tgt}.toml', block_literal(fields, q[x:y]), leaving)
                        touched.add(str((src.parent / f'{tgt}.toml').relative_to(ROOT)))
            elif p['action'] == 'delete':
                # 'all': every copy of the block in the file goes; 'extra' (an exact duplicate): one
                # copy always stays, even if an earlier step of this apply already removed the others.
                keep = 1 if p.get('copies') == 'extra' else 0
                while src.is_file() and sum(quote_hash(parse_block(x)['quote']) == p['hash'] for x in
                                            split_blocks(src.read_text(encoding='utf-8'))[1]) > keep:
                    cut_block(src, p['hash'], worst=True)
            if p['action'] != 'flag':
                touched.add(p['file'])
            led.write(json.dumps({'date': today, 'status': 'applied', 'signature': p['signature'],
                                  **ledger_fields(p)},
                                 ensure_ascii=False) + '\n')
            if p.get('orig_signature'):
                led.write(json.dumps({'date': today, 'status': 'edited', 'signature': p['orig_signature'],
                                      'file': p['file'], 'hash': p['hash'], 'now': p['signature']},
                                     ensure_ascii=False) + '\n')
            applied += 1
    for t in sorted(touched):
        f = ROOT / t
        if f.is_file():
            tomllib.loads(f.read_text(encoding='utf-8'))  # parse check
    paths = sorted(touched)
    prev = (d / 'apply_paths.txt').read_text().splitlines() if (d / 'apply_paths.txt').is_file() else []
    paths = sorted(set(paths) | {x for x in prev if x and not x.startswith('.claude/')})
    (d / 'apply_paths.txt').write_text('\n'.join(paths) + '\n')
    hashes = load_json(d / 'apply_hashes.json', {})
    hashes.update({t: file_sha(ROOT / t) for t in touched})
    write_json(d / 'apply_hashes.json', hashes)
    for s in skipped:
        print('SKIPPED', s)
    for path, new, old, how in NEAR_DUPES:
        if new == old:
            print(f'SOURCE-UPGRADE {path}: block {new} {how.rstrip(":")} (same quote hash: links still hold)')
            continue
        print(f'NEAR-DUPLICATE {path}: the appended block {new} {how} block {old}; '
              're-run snapshot and manifest: it proposes a delete or a flag for the redundant one')
    for path, h, other, oh, how in overlap_duplicates(a.book, Bible(a.book), sorted(touched)):
        print(f'OVERLAP-DUPLICATE {path} block {h}: {how} {other} block {oh} (one father, overlapping '
              'filings); re-run snapshot and manifest: it proposes a delete or a flag')
    print(f'applied {applied} (flags included), rejected {rejected}; {len(paths)} files touched '
          f'-> {(d / "apply_paths.txt").relative_to(ROOT)}')


# ---------------------------------------------------------------- plan

def verse_chars(b, note, v):
    """Characters of block b about verse v: its spans for v; a single-verse note means the whole
    block; a note without spans (older notes) falls back to an even share."""
    e = note['verses'][v]
    if e.get('spans'):
        iv = span_intervals(b['quote'], e['spans'])
        if iv:
            return union_len(iv)
    return b['chars'] // max(1, len(note['verses']))


def verse_text(b, note, vv):
    """The block's passages about verses vv (in order), or the whole block."""
    iv = []
    for v in vv:
        if v not in note['verses']:
            continue
        e = note['verses'][v]
        got = span_intervals(b['quote'], e.get('spans', [])) if e.get('spans') else None
        if not got:
            return b['quote']
        iv += got
    merged = []
    for a, z in sorted(iv):
        if merged and a <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], z)
        else:
            merged.append([a, z])
    return '\n[...]\n'.join(b['quote'][a:z].strip() for a, z in merged)


def verse_inputs(book, chapter, snap):
    """{C:V: {'covering': [...], 'counted': [(block, note, level, chars)]}}.
    Counted: filed on the verse, its note lists the verse, not Scripture only; one per quote; a
    Catena/url-less excerpt judged the same passage as a counted primary counts once."""
    same = {}
    for r in dupe_verdicts(book, chapter):
        if r['same_passage']:
            same.setdefault(r['secondary'], set()).add(r['primary'])
    out = {}
    for v in snap['verses']:
        covering = [b for b in snap['blocks'] if v in b['filed']]
        counted, seen = [], set()
        for b in covering:
            n = load_note(book, b['hash'])
            if not n or v not in n['verses'] or b['hash'] in seen or n.get('voice') == 'scripture':
                continue
            seen.add(b['hash'])
            counted.append((b, n, n['verses'][v]['level'], verse_chars(b, n, v)))
        counted = [c for c in counted if not (same.get(c[0]['hash'], set()) & seen)]
        out[v] = {'covering': covering, 'counted': counted}
    return out


def unit_id(vv):
    """['5:36', '5:37'] -> '5_36-37'; ['5:9'] -> '5_9' (also the Summary file's verse part)."""
    c, a = vv[0].split(':')
    return f'{c}_{a}' if len(vv) == 1 else f'{c}_{a}-{vv[-1].split(":")[1]}'


def unit_verses(u):
    c, rng = u.split('_')
    a, _, z = rng.partition('-')
    return [f'{c}:{x}' for x in range(int(a), int(z or a) + 1)]


def summary_path(book, u):
    return ROOT / SUMMARY_FOLDER / f'{book} {u}.toml'


def existing_summaries(book, chapter):
    """{unit id: path} of the Summary files on this chapter."""
    folder = ROOT / SUMMARY_FOLDER
    out = {}
    for f in folder.glob(f'{book} {chapter}_*.toml') if folder.is_dir() else []:
        u = f.stem[len(book) + 1:]
        if re.fullmatch(rf'{chapter}_\d+(-\d+)?', u):
            out[u] = f
    return out


def existing_summary(path):
    if not path.is_file():
        return None
    return tomllib.loads(path.read_text(encoding='utf-8'))['summary']


def declines():
    if not DECLINES.is_file():
        return {}
    out = {}
    for line in DECLINES.read_text().splitlines():
        if line.strip():
            r = json.loads(line)
            out[(r['book'], r['unit'], r['input_hash'])] = r
    return out


def year_str(y):
    try:
        y = int(y)
    except (TypeError, ValueError):
        return '?'
    return f'{-y} BC' if y < 0 else f'AD {y}'


def word_band(n):
    return (40, 240) if n <= 4 else (120, 440) if n <= 30 else (150, 550) if n <= 40 else (200, 880)


def build_plan(book, chapter, snap):
    """Per-verse stats, eligibility (with hysteresis), and units (runs of eligible verses with
    identical counted inputs share one range summary)."""
    vi = verse_inputs(book, chapter, snap)
    existing = existing_summaries(book, chapter)
    covered_by_existing = {v for u in existing for v in unit_verses(u)}
    verses = {}
    for v, d in vi.items():
        cnt = d['counted']
        n = len(cnt)
        total = sum(c[3] for c in cnt)
        exp = sum(c[3] for c in cnt if c[2] == 'expounds')
        new_ok = ((n >= ELIGIBLE_MIN_BLOCKS and any(c[2] == 'expounds' for c in cnt)
                   and total >= ELIGIBLE_MIN_BLOCK_CHARS) or exp >= ELIGIBLE_MIN_CHARS)
        keep_ok = v in covered_by_existing and (n >= KEEP_MIN_BLOCKS or total >= KEEP_MIN_CHARS)
        verses[v] = {'counted': n, 'covering': len(d['covering']), 'chars': total, 'expounds_chars': exp,
                     'eligible': new_ok or keep_ok, 'by': 'threshold' if new_ok else 'kept' if keep_ok else '',
                     'inputs': sorted(c[0]['hash'] for c in cnt),
                     'covering_hashes': sorted({b['hash'] for b in d['covering']})}
    def overlap(a, b):
        a, b = set(a), set(b)
        return len(a & b) / len(a | b) if a | b else 0

    units, cur = [], []
    for v in snap['verses']:
        if (verses[v]['eligible'] and cur
                and overlap(set().union(*(verses[x]['inputs'] for x in cur)), verses[v]['inputs'])
                >= RANGE_MIN_OVERLAP):
            cur.append(v)
            continue
        if cur:
            units.append(cur)
        cur = [v] if verses[v]['eligible'] else []
    if cur:
        units.append(cur)
    dec = declines()
    plan = {'verses': verses, 'units': {}, 'existing': {u: str(p) for u, p in existing.items()}}
    for vv in units:
        u = unit_id(vv)
        inputs = sorted(set().union(*(verses[v]['inputs'] for v in vv)))
        ih = sha16('\n'.join(inputs))
        ch = sha16('\n'.join(sorted({h for v in vv for h in verses[v]['covering_hashes']})))
        ex = existing_summary(existing[u]) if u in existing else None
        state = ('declined' if (book, u, ih) in dec else 'current' if ex and ex['input_hash'] == ih
                 else 'stale' if ex else 'new')
        plan['units'][u] = {'verses': vv, 'inputs': inputs, 'input_hash': ih, 'covering_hash': ch,
                            'state': state}
    in_units = {v for x in plan['units'].values() for v in x['verses']}
    plan['orphans'] = [u for u in existing if u not in plan['units']]
    plan['orphans_ready'] = [u for u in plan['orphans']
                             if all(v not in in_units for v in unit_verses(u))]
    return plan, vi


def cmd_plan(a):
    bible = Bible(a.book)
    snap = snapshot_data(a.book, a.chapter)
    d = run_dir(a.book, a.chapter)
    pk = d / 'packets'
    pk.mkdir(exist_ok=True)
    for f in pk.iterdir():
        f.unlink()
    incomplete = sorted({b['hash'] for b in snap['blocks'] if not note_complete(load_note(a.book, b['hash']))})
    if incomplete:
        print(f'WARNING: {len(incomplete)} blocks lack complete notes (missing, or no spans): '
              'run snapshot and the notes agents first')
    decided = {e['signature'] for e in ledger()}
    near = [(s, g) for s, g, _ in near_pairs(snap['blocks'])
            if signature({'action': 'flag', 'file': s['file'], 'hash': s['hash'],
                          'near': [g['file'], g['hash']]}) not in decided]
    if near:
        print(f'WARNING: {len(near)} near-duplicate pairs undecided: merge or delete them before writing '
              '(a later delete makes the summaries stale), or reject the flag ([-], then apply) if they '
              f'are two passages: see `vs.py manifest` and `vs.py flags "{a.book}" {a.chapter}`')
        for s, g in near:
            print(f'  {s["file"]} {s["hash"]} / {g["file"]} {g["hash"]}')
    plan, vi = build_plan(a.book, a.chapter, snap)
    report_uncounted(a.book, a.chapter, snap, d)
    # --revise: rewrite current summaries a review found faults in (same inputs, new text). The
    # draft in work/<run>/drafts/ is edited, verified and published like a stale one.
    # A unit already in revision (an earlier plan --revise, inputs unchanged) stays so, and keeps its
    # draft: re-running plan must neither drop the revision nor overwrite the fixer's edits.
    old = load_json(d / 'plan.json', {}).get('units', {})
    for u, info in plan['units'].items():
        o = old.get(u, {})
        if info['state'] == 'current' and o.get('state') == 'revise' and o.get('input_hash') == info['input_hash']:
            info['state'] = 'revise'
            print(f'{u}: still in revision (plan --revise earlier)')
    for u in norm_units(a.revise or []):
        if u not in plan['units']:
            die(f'--revise {u}: not a unit of this chapter ({", ".join(plan["units"])})')
        if plan['units'][u]['state'] == 'revise':
            continue
        if plan['units'][u]['state'] != 'current':
            die(f'--revise {u}: state is {plan["units"][u]["state"]}, not current')
        plan['units'][u]['state'] = 'revise'
        ver = load_json(d / 'verified.json', {})
        if ver.pop(u, None):  # the published text was verified once; a revision needs its own verdict
            write_json(d / 'verified.json', ver)
        dp = draft_path(a.book, a.chapter, u)  # start from the published text
        dp.parent.mkdir(exist_ok=True)
        dp.write_text(existing_summary(summary_path(a.book, u))['text'].strip() + '\n')
        # The published text may still have the ok it was published on: a revision needs a newer one.
        record_verdicts(a.book, a.chapter, [{
            'unit': u, 'draft_key': draft_key(a.book, a.chapter, u, plan), 'ok': False, 'file': 'plan --revise',
            'problems': [{'type': 'in revision', 'detail': 'a review found faults in this text'}]}])
    for u, info in plan['units'].items():
        if info['state'] in ('current', 'declined'):
            continue
        vv = info['verses']
        counted = {c[0]['hash']: c for v in vv for c in vi[v]['counted']}
        texts = {h: verse_text(c[0], c[1], vv) for h, c in counted.items()}
        full = sum(len(t) for t in texts.values()) <= PACKET_FULLTEXT_CHARS
        label = f'{a.book} {u.replace("_", ":")}'
        lo, hi = word_band(len(counted))
        lines = [f'# Packet: {label} (input_hash {info["input_hash"]})', '',
                 f'Draft goes to: {d / "drafts" / (u + ".md")}', '']
        if len(vv) > 1:
            lines += [f'This is a RANGE summary: verses {vv[0]}-{vv[-1].split(":")[1]} have (nearly) the '
                      'same commentaries, so they get one summary. Treat the passage as a whole and say '
                      'which verse a reading is about when it matters.', '']
        lines += [f'KJV {v}: {bible.text[parse_vs(v)]}' for v in vv]
        lines += ['', 'Context:']
        for x in bible.around([parse_vs(vv[0]), parse_vs(vv[-1])], 2):
            lines.append(f'  {vs(x)} {bible.text[x]}')
        lines += ['', f'{len(counted)} inputs (link each as [Name](#c-<hash>)); length {lo}-{hi} words. '
                      'Each input gives its passage about these verses (cuts marked [...]), or the whole '
                      'block when the whole block is about them'
                  + ('.' if full else '; inputs too large for full text: notes for all, text for the '
                     'expounding ones up to the budget.'), '']
        budget = PACKET_FULLTEXT_CHARS
        for h, (b, n, level, chars) in sorted(counted.items(), key=lambda kv: (
                int(kv[1][0]['year']) if str(kv[1][0]['year']).lstrip('-').isdigit() else 9999)):
            lines += [f'## {b["hash"]} {b["father"]} ({year_str(b["year"])}; {b["category"]}'
                      + ('; condemned by a council' if b['condemned'] else '') + ')',
                      f'work: {b["source_title"] or "(untitled)"} | filed: {b["file"]}'
                      + (' | Catena Aurea excerpt' if b['catena'] else ''),
                      f'voice: {n["voice"]}' + (f' ({n["voice_note"]})' if n.get('voice_note') else '')]
            for v in vv:
                if v in n['verses']:
                    e = n['verses'][v]
                    lines += [f'{v} {e["level"]}: {e["gist"]}', f'  key quote: "{e["quote"]}"']
            t = texts[h]
            if n['voice'] != 'own' and t != b['quote']:
                t = b['quote']  # whose view it is may hang on what precedes the passage
            if full or (level == 'expounds' and budget >= len(t)):
                budget -= len(t)
                lines += ['text:', '<<<', t, '>>>']
            lines.append('')
        (pk / f'{u}.md').write_text('\n'.join(lines))
    write_json(d / 'plan.json', plan)
    units = plan['units']
    todo = [u for u in units if units[u]['state'] in ('new', 'stale', 'revise')]
    kept = [v for v, x in plan['verses'].items() if x['by'] == 'kept']
    print(f'{a.book} {a.chapter}: {sum(x["eligible"] for x in plan["verses"].values())} of '
          f'{len(plan["verses"])} verses eligible, in {len(units)} summaries '
          f'({sum(len(x["verses"]) > 1 for x in units.values())} ranges)')
    print(f'to write ({len(todo)}): ' + ', '.join(todo))
    for st in ('current', 'declined'):
        xs = [u for u in units if units[u]['state'] == st]
        if xs:
            print(f'{st}: ' + ', '.join(xs))
    if kept:
        print('below the threshold but kept (an existing summary, above the keep floor): ' + ', '.join(kept))
    if plan['orphans']:
        print('Summary files publish will delete (verses no longer eligible, or merged into a range): '
              + ', '.join(plan['orphans']))


def uncounted(book, snap):
    """Blocks filed on a range whose verses their note names none of (not Scripture-only): no
    summary counts them where they are filed. They got there by a rejected move, an applied copy or
    split piece whose target the notes don't list, or an old import nobody re-filed (the user,
    2026-12-19, after 1 Samuel 10:22 and 26:9 summaries silently left out a block filed on them)."""
    out, seen = [], set()
    for b in snap['blocks']:
        n = load_note(book, b['hash'])
        if not n or n.get('voice') == 'scripture' or (b['file'], b['hash']) in seen:
            continue
        seen.add((b['file'], b['hash']))
        if not set(n.get('verses', {})) & set(b['filed']):
            out.append((b, n))
    return out


def report_uncounted(book, chapter, snap, d):
    """Print the uncounted filings and write them, with each block's text, its note's verses and
    its ledger history, to work/<run>/uncounted.md for an agent to amend the notes (notes-amend):
    either the block treats its filed verse (add the verse), or it doesn't (the manifest proposes a
    move, and the reviewer's verdict stands)."""
    rows = uncounted(book, snap)
    f = d / 'uncounted.md'
    if not rows:
        if f.is_file():
            f.unlink()
        return
    hist = {}  # by hash: entries about this filing, or that put the block here (a copy, move, split)
    splits = []  # a split piece has its own hash: its history is the split that put it here
    for e in ledger():
        if e.get('hash'):
            hist.setdefault(e['hash'], []).append(e)
        if e.get('action') == 'split' and e.get('status') == 'applied':
            splits.append(e)
    lines = [f'# Uncounted filings: {book} {chapter}', '',
             'Each block below is filed on verses its note names none of, so no summary counts it '
             'there. For each, decide from the text whether it expounds or applies its filed verse(s); '
             f'if so, write an amendment line to {d / "amend_out.jsonl"}: {{"key", "verse", "level", '
             '"gist", "quote", "spans"} (spans for every verse once the note lists 2+; level "none" '
             'removes a verse the block no longer treats), then run '
             f'`vs.py notes-amend "{book}" {chapter}`.', '']
    print(f'UNCOUNTED: {len(rows)} blocks are filed on verses their notes name none of; no summary '
          f'counts them there: {f}')
    for b, n in rows:
        print(f'  {b["file"]} {b["hash"]} (note: {", ".join(n["verses"]) or "no verse"})')
        lines += [f'## {b["hash"]} {b["file"]}', f'filed: {", ".join(b["filed"])}',
                  f'note verses: ' + ('; '.join(f'{k} {v["level"]}: {v["gist"]}' for k, v in n['verses'].items())
                                      or 'none') + (f' | flags: {n["flags"]}' if n.get('flags') else '')]
        stem = Path(b['file']).stem
        here = [e for e in hist.get(b['hash'], []) if e.get('file') == b['file']
                or (Path(e.get('file', '')).parent == Path(b['file']).parent and stem in (e.get('targets') or []))]
        here += [e for e in splits if Path(e['file']).parent == Path(b['file']).parent
                 and stem in (e.get('targets') or []) and e not in here]
        for e in here:
            lines.append(f'ledger: {e.get("status")} {e.get("action")} -> {e.get("targets")}: '
                         f'{e.get("reason", "")[:300]}')
        lines += ['<<<', b['quote'], '>>>', '']
    f.write_text('\n'.join(lines))


def cmd_notes_amend(a):
    """Merge verse entries into cached notes (work/<run>/amend_out.jsonl, or the files given): one
    line per {key, verse, level, gist, quote, spans}, for a verse the block is filed on; level "none"
    removes the verse from the note (it no longer treats it: a refiled block). A verse already in the
    note only gains the line's spans, unless the line says "replace": true. The merged note must
    validate as a whole (a note
    listing 2+ verses needs spans on each: an amendment may restate an existing verse to give it
    spans). Records each amendment in the note's 'amended' list."""
    bible = Bible(a.book)
    snap = snapshot_data(a.book, a.chapter)
    by_hash = {b['hash']: b for b in snap['blocks']}
    d = run_dir(a.book, a.chapter)
    files = [Path(f) for f in a.files] or [d / 'amend_out.jsonl']
    rows = [r for f in files if f.is_file() for r in read_jsonl(f)]
    if not rows:
        die(f'no amendments in {", ".join(map(str, files))}')
    filed = {}
    for b in snap['blocks']:
        filed.setdefault(b['hash'], set()).update(b['filed'])
    groups = {}
    bad = 0
    for r in rows:
        if not isinstance(r, dict) or '_error' in r or not isinstance(r.get('key'), str) or r['key'] not in by_hash:
            if not isinstance(r, dict):
                print(f'BAD line is not an object: {json.dumps(r)[:120]}')
                bad += 1
                continue
            print('BAD', r.get('_error') or f'unknown key: {json.dumps(r)[:120]}')
            bad += 1
            continue
        try:
            r['verse'] = vs(parse_vs(str(r.get('verse', ''))))
        except ValueError as e:
            print(f'BAD {r["key"]}: {e}')
            bad += 1
            continue
        known = set((load_note(a.book, r['key']) or {}).get('verses', {}))
        if r.get('level') == 'none' and r['verse'] not in known:
            print(f'skip {r["key"]} {r["verse"]}: removal of a verse the note doesn\'t list')
            continue
        typed = (all(isinstance(r.get(k, ''), str) for k in ('level', 'gist', 'quote'))
                 and (r.get('spans') is None or (isinstance(r['spans'], list)
                                                 and all(isinstance(x, dict) for x in r['spans']))))
        if not typed:
            print(f'BAD {r["key"]} {r["verse"]}: level, gist and quote must be strings, spans a list of objects')
            bad += 1
            continue
        if r['verse'] not in filed[r['key']] and r['verse'] not in known:
            print(f'BAD {r["key"]} {r["verse"]}: not a verse the block is filed on (amendments add filed '
                  'verses; a verse elsewhere is a refiling, for the manifest)')
            bad += 1
            continue
        groups.setdefault(r['key'], []).append(r)
    today = datetime.date.today().isoformat()
    good, changed = 0, []
    for h, rs in groups.items():
        n = load_note(a.book, h)
        if not n:
            print(f'BAD {h}: no cached note to amend (run the notes agents first)')
            bad += 1
            continue
        n = json.loads(json.dumps(n))
        before = set(n['verses'])
        for r in rs:
            if r.get('level') == 'none':
                n['verses'].pop(r['verse'], None)
                continue
            if r['verse'] in n['verses'] and not r.get('replace'):
                # an existing entry only gains spans, unless the line says "replace": true
                if r.get('spans'):
                    n['verses'][r['verse']]['spans'] = r['spans']
                continue
            e = {k: r[k] for k in ('level', 'gist', 'quote') if k in r}
            if r.get('spans'):
                e['spans'] = r['spans']
            n['verses'][r['verse']] = e
        errs = validate_note(n, by_hash[h], bible)
        if errs:
            print(f'BAD {h}:\n  ' + '\n  '.join(errs))
            bad += 1
            continue
        hist_rows = [{'verse': r['verse'], 'date': today, **({'removed': True} if r.get('level') == 'none' else {})}
                     for r in rs if r.get('level') != 'none' or r['verse'] in before]
        n.setdefault('amended', []).extend(x for x in hist_rows if x not in n.get('amended', []))
        was = (load_note(a.book, h) or {}).get('verses', {})
        for v in dict.fromkeys(r['verse'] for r in rs if r['verse'] in was):
            now = n['verses'].get(v, {}).get('gist', '(removed)')
            if now != was[v].get('gist'):
                changed.append((h, v, was[v].get('gist'), now))
        write_json(note_path(a.book, h), n)
        good += 1
        print(f'amended {h}: ' + ', '.join(r['verse'] for r in rs))
    if not a.files and not bad:  # processed: keep a record, so a later run doesn't apply it again
        done = d / 'amend_done.jsonl'
        with done.open('a') as out:
            text = files[0].read_text()
            out.write(text if text.endswith('\n') else text + '\n')
        files[0].unlink()
    for h, v, was, now in changed:  # input_hash covers the blocks, not their notes: nothing goes stale by itself
        print(f'GIST CHANGED {h} {v}\n  was: {was}\n  now: {now}')
        c = parse_vs(v)[0]
        for u in existing_summaries(a.book, c):
            if f'#c-{h}' in (existing_summary(summary_path(a.book, u)) or {}).get('text', '') and v in unit_verses(u):
                print(f'  published summary {u} may rest on the old gist: plan "{a.book}" {c} --revise {u}')
        for f in sorted((run_dir(a.book, c) / 'drafts').glob('*.md')):
            if v in unit_verses(f.stem) and f'#c-{h}' in f.read_text():
                print(f'  draft {f.stem} may too: check it before publishing')
    print(f'amended {good} notes, rejected {bad}; re-run plan'
          + ('' if a.files or bad else f' (lines moved to {d / "amend_done.jsonl"})'))


def load_plan(book, chapter):
    plan = load_json(run_dir(book, chapter) / 'plan.json')
    if not plan or 'units' not in plan:
        die('run plan first')
    return plan


# ---------------------------------------------------------------- check / verify / publish

def father_tokens():
    """Name tokens that identify a father in prose: full folder names, and the X of "X of Y"
    names (Augustine, Origen, Cyril), unless X is also a Bible book (John)."""
    toks = {}
    books = {b.split(' ')[-1] for b in canonical_books()}
    for folder in ROOT.iterdir():
        if not folder.is_dir() or folder.name.startswith('.') or folder.name == SUMMARY_FOLDER:
            continue
        if not (folder / 'metadata.toml').is_file():
            continue
        if father_meta(folder)['category'] == 'Canonical Scriptures':
            continue
        name = folder.name
        toks.setdefault(name, set()).add(name)
        parts = name.split(' ')
        if len(parts) >= 3 and parts[1] == 'of' and parts[0] not in books and len(parts[0]) > 3:
            toks.setdefault(parts[0], set()).add(name)
    return toks


def draft_path(book, chapter, u):
    return run_dir(book, chapter) / 'drafts' / f'{u}.md'


def is_decline(text):
    return text.lstrip().startswith('DECLINE:')


def check_draft(book, chapter, u, plan, snap):
    errs = []
    f = draft_path(book, chapter, u)
    if not f.is_file():
        return [f'no draft {f}']
    text = f.read_text()
    info = plan['units'].get(u)
    if not info:
        return [f'{u} is not a unit of the plan (re-run plan?)']
    if is_decline(text):
        reason = text.strip()[len('DECLINE:'):].strip()
        return [] if len(reason) >= 10 else ['DECLINE needs a reason']
    inputs = {b['hash']: b for b in snap['blocks'] if b['hash'] in info['inputs']}
    if "'''" in text:
        errs.append("the draft contains ''' ")
    for label, h in LINK_RE.findall(text):
        b = inputs.get(h)
        if not b:
            errs.append(f'link to {h} ({label}) is not an input of {u}')
            continue
        name = norm(b['father'] + ' ' + b['source_title'])
        bad = [w for w in norm(label).split() if w not in name.split() and w not in ('of', 'the', 'st')]
        if bad:
            errs.append(f'link text "{label}" does not name {b["father"]} ({h})')
    plain = LINK_RE.sub(lambda m: m[1], text)
    paras = [p for p in re.split(r'\n\s*\n', text.strip()) if p.strip()]
    for p in paras:
        if not LINK_RE.search(p):
            errs.append(f'paragraph without a link: {p[:70]!r}')
    # A name is fine if it is an input's father or appears in an input ("Aquinas, citing Augustine").
    known = ' ' + ' '.join(norm(b['father'] + ' ' + b['source_title'] + ' ' + b['quote'])
                           for b in inputs.values()) + ' '
    for tok, names in father_tokens().items():
        if re.search(r'(?<![\w-])' + re.escape(tok) + r'(?![\w-])', plain):
            if f' {norm(tok)} ' not in known:
                errs.append(f'names "{tok}", who is neither an input nor named in one')
    corpus = [norm(b['quote']) for b in inputs.values()]
    scripture = norm(' '.join(snap['verses'].values()))
    for q in re.findall(r'["\u201c]([^"\u201d]*)["\u201d]', plain):
        if len(q) < 12:
            continue
        segs = [s for s in re.split(r'\.\.\.|\u2026', q) if len(norm(s).split()) >= 2]
        if not segs:
            continue
        ok = any(all(norm(s) in c for s in segs) for c in corpus) or all(norm(s) in scripture for s in segs)
        if not ok:
            errs.append(f'quotation not verbatim in one input (or the verse): "{q[:80]}"')
    low = plain.lower()
    for ban in BANNED:
        if ban in low:
            errs.append(f'unanimity wording "{ban}": name who says it instead')
    nw = len(plain.split())
    lo, hi = word_band(len(info['inputs']))
    if not lo <= nw <= hi:
        errs.append(f'{nw} words; want {lo}-{hi} for {len(info["inputs"])} inputs')
    if re.search(r'\*?\d+ commentar', text):
        errs.append('remove the counts line ("N commentaries..."): the summary has no footer')
    return errs


def norm_units(xs):
    return [x.replace(':', '_') for x in xs]


def cmd_check(a):
    snap = snapshot_data(a.book, a.chapter)
    plan = load_plan(a.book, a.chapter)
    targets = ([u for u, x in plan['units'].items() if x['state'] in ('new', 'stale', 'revise')] if a.all
               else norm_units(a.units))
    bad = 0
    for u in targets:
        errs = check_draft(a.book, a.chapter, u, plan, snap)
        declined = not errs and is_decline(draft_path(a.book, a.chapter, u).read_text())
        print(f'{u}: ' + ('DECLINE (ok)' if declined else 'OK' if not errs else 'FAIL\n  ' + '\n  '.join(errs)))
        bad += bool(errs)
    sys.exit(1 if bad else 0)


def draft_key(book, chapter, u, plan):
    return sha16(draft_path(book, chapter, u).read_text() + plan['units'][u]['input_hash'])


def cmd_draft_keys(a):
    """Print each unit's draft key. A verifier takes it BEFORE reading and gives it back in its verdict, so a
    verdict can't be recorded for a draft that changed while it was being read, or since."""
    plan = load_plan(a.book, a.chapter)
    for u in norm_units(a.units):
        if u not in plan['units'] or not draft_path(a.book, a.chapter, u).is_file():
            die(f'{u}: no such unit, or no draft')
        print(f'{u} {draft_key(a.book, a.chapter, u, plan)}')


def record_verdicts(book, chapter, rows):
    """Append rows to work/<run>/verdicts.jsonl (ASCII-escaped: a U+2028 in a problem must not split a line)."""
    with (run_dir(book, chapter) / 'verdicts.jsonl').open('a', encoding='utf-8') as out:
        for r in rows:
            out.write(json.dumps({**r, 'at': datetime.datetime.now().isoformat(timespec='seconds')}) + '\n')


def cmd_verdicts(a):
    """The verifier's last step: check its line for each unit named ({"unit", "draft_key", "ok", "problems"}; the
    last line for a unit counts) and append it to work/<run>/verdicts.jsonl, the append-only record that
    mark-verified and publish trust. Running it again on the same line records nothing new."""
    plan = load_plan(a.book, a.chapter)
    f, log = Path(a.file), run_dir(a.book, a.chapter) / 'verdicts.jsonl'
    if f.resolve() == log.resolve():
        die('give your own output file, not the record')
    rows, errs = {}, []
    for i, r in enumerate(read_jsonl(f) if f.is_file() else [], 1):
        if not isinstance(r, dict) or not isinstance(r.get('unit'), str):
            errs.append(f'line {i}: not a verdict ({(r.get("_error") if isinstance(r, dict) else "") or "no unit"})')
        else:
            rows[r['unit'].replace(':', '_')] = r
    good = []
    for u in norm_units(a.units):
        r = rows.get(u)
        if r is None:
            errs.append(f'{u}: no verdict in {f.name}')
        elif u not in plan['units'] or not draft_path(a.book, a.chapter, u).is_file():
            errs.append(f'{u}: no such unit, or no draft')
        elif not isinstance(r.get('ok'), bool) or not isinstance(r.get('problems'), list):
            errs.append(f'{u}: needs "ok" (true/false) and "problems" (a list)')
        elif r['ok'] == bool(r['problems']):
            errs.append(f'{u}: "ok" is {json.dumps(r["ok"])} but {len(r["problems"])} problems are listed')
        elif r.get('draft_key') != draft_key(a.book, a.chapter, u, plan):
            errs.append(f'{u}: "draft_key" is not this draft\'s: it was missing, or the draft changed since you read '
                        'it. Run `vs.py draft-keys`, read the draft again and write a new line')
        else:
            good.append({'unit': u, 'draft_key': r['draft_key'], 'ok': r['ok'], 'problems': r['problems'],
                         'file': f.name})
    old = [{k: v for k, v in x.items() if k != 'at'} for x in read_jsonl(log)] if log.is_file() else []
    for x in good:
        same_draft = [y for y in old if y.get('draft_key') == x['draft_key']]
        if x not in old:
            record_verdicts(a.book, a.chapter, [x])
        elif same_draft[-1] != x:
            errs.append(f'{x["unit"]}: this line is already recorded, and a later verdict on the draft followed it; '
                        'a new check needs an output file of its own')
            continue
        print(f'recorded: {x["unit"]} ' + ('ok' if x['ok'] else f'{len(x["problems"])} problem(s)'))
    if errs:
        die('not recorded:\n  ' + '\n  '.join(errs))


def last_verdict(book, chapter, key):
    """The latest recorded verdict on the draft with this key, or None."""
    log = run_dir(book, chapter) / 'verdicts.jsonl'
    rows = [r for r in read_jsonl(log) if r.get('draft_key') == key] if log.is_file() else []
    return rows[-1] if rows else None


def cmd_mark_verified(a):
    """Record units as verified. Each needs a recorded verdict (cmd_verdicts) on its present text, the latest one
    ok: a draft edited since, by hand too, needs a fresh verifier. Good units are saved even if others are refused."""
    d = run_dir(a.book, a.chapter)
    plan = load_plan(a.book, a.chapter)
    snap = snapshot_data(a.book, a.chapter)
    ver, refused = load_json(d / 'verified.json', {}), []
    for u in norm_units(a.units):
        if check_draft(a.book, a.chapter, u, plan, snap):
            refused.append(f'{u} fails the checks; fix it first')
            continue
        key = draft_key(a.book, a.chapter, u, plan)
        r = last_verdict(a.book, a.chapter, key)
        if not r:
            refused.append(f'{u}: no recorded verdict on this draft as it stands (edited since, or the verifier did '
                           'not run `vs.py verdicts`): it needs a fresh verifier')
        elif not r['ok']:
            refused.append(f'{u}: its last verifier found problems in this draft: fix it, then a fresh verifier')
        else:
            ver[u] = key
            print(f'{u}: verified')
    write_json(d / 'verified.json', ver)
    if refused:
        die('not verified:\n  ' + '\n  '.join(refused))


def cmd_publish(a):
    d = run_dir(a.book, a.chapter)
    plan = load_plan(a.book, a.chapter)
    snap = snapshot_data(a.book, a.chapter)
    ver = load_json(d / 'verified.json', {})
    bible = Bible(a.book)
    live, _ = build_plan(a.book, a.chapter, {**snap, 'blocks': scan(a.book, a.chapter, bible)})
    changed, deleted, declined = [], [], []
    changed_units = set()
    done_units = {u for u, x in plan['units'].items() if x['state'] == 'current'}
    today = datetime.date.today().isoformat()
    for u, info in plan['units'].items():
        if info['state'] not in ('new', 'stale', 'revise') or u not in ver:
            if info['state'] == 'revise':
                print(f'{u}: in revision but not verified: not published')
            continue
        if ver[u] != draft_key(a.book, a.chapter, u, plan):
            print(f'{u}: draft changed after verification: verify again')
            continue
        r = last_verdict(a.book, a.chapter, ver[u])
        if r and not r['ok']:
            print(f'{u}: a later verifier found problems in this draft: not published')
            continue
        if live['units'].get(u, {}).get('input_hash') != info['input_hash']:
            print(f'{u}: inputs changed since plan (another commit?): re-run snapshot and plan')
            continue
        if check_draft(a.book, a.chapter, u, plan, snap):
            print(f'{u}: fails checks')
            continue
        p = summary_path(a.book, u)
        body = draft_path(a.book, a.chapter, u).read_text().strip()
        if is_decline(body):
            with DECLINES.open('a') as f:
                f.write(json.dumps({'date': today, 'book': a.book, 'unit': u,
                                    'input_hash': info['input_hash'],
                                    'reason': body[len('DECLINE:'):].strip()}, ensure_ascii=False) + '\n')
            declined.append(u)
            if p.is_file():
                p.unlink()
                deleted.append(str(p.relative_to(ROOT)))
            done_units.add(u)
            continue
        if info['state'] == 'revise' and p.is_file() and existing_summary(p)['text'].strip() == body:
            print(f'{u}: re-checked, text unchanged: file kept as it is')  # its date and model are the text's
            done_units.add(u)
            continue
        inputs = list({b['hash']: b for b in snap['blocks'] if b['hash'] in info['inputs']}.values())
        where = 'these verses' if len(info['verses']) > 1 else 'this verse'
        out = [f'# AI-generated summary of the commentaries filed on {where} (verse-summary skill).',
               '# Not a church father: compiled into the verse_summary table. Regenerated, never appended to.',
               '[summary]',
               f'generated = "{today}"',
               f'model = {json.dumps(a.model)}',
               f'input_hash = "{info["input_hash"]}"',
               f'covering_hash = "{info["covering_hash"]}"',
               f'input_count = {len(inputs)}',
               "text = '''", body, "'''", '']
        p.parent.mkdir(exist_ok=True)
        p.write_text('\n'.join(out), encoding='utf-8')
        tomllib.loads(p.read_text(encoding='utf-8'))
        changed.append(str(p.relative_to(ROOT)))
        changed_units.add(u)
        done_units.add(u)
    # A current summary whose verses gained or lost only blocks it doesn't count (e.g. a block
    # refiled away) keeps its text; refresh its covering_hash so `stale` stops flagging it.
    for u, info in plan['units'].items():
        p = summary_path(a.book, u)
        if info['state'] in ('current', 'revise') and u not in changed_units and p.is_file():
            t = p.read_text(encoding='utf-8')
            new = re.sub(r'^covering_hash = "[0-9a-f]*"$', f'covering_hash = "{info["covering_hash"]}"', t,
                         count=1, flags=re.M)
            if new != t:
                p.write_text(new, encoding='utf-8')
                tomllib.loads(new)
                changed.append(str(p.relative_to(ROOT)))
    # Delete Summary files no longer wanted: verses no longer eligible, or now covered by a unit
    # that is current or was just published (a range replacing single-verse files, or vice versa).
    unit_of = {v: u for u, x in plan['units'].items() for v in x['verses']}
    for u in plan['orphans']:
        if all(unit_of.get(v) is None or unit_of[v] in done_units for v in unit_verses(u)):
            p = summary_path(a.book, u)
            if p.is_file():
                p.unlink()
                deleted.append(str(p.relative_to(ROOT)))
    # A published (or declined) revision is done: its unit is current again, so the next plan
    # neither lists it to write nor republishes it.
    ended = [u for u in done_units if plan['units'].get(u, {}).get('state') == 'revise']
    for u in ended:
        plan['units'][u]['state'] = 'current'
    if ended:
        write_json(d / 'plan.json', plan)
    paths = changed + deleted
    (d / 'publish_paths.txt').write_text('\n'.join(paths) + ('\n' if paths else ''))
    print(f'wrote {len(changed)}, deleted {len(deleted)}, declined {len(declined)}'
          + (f' ({", ".join(declined)})' if declined else ''))
    print(f'paths to commit: {d / "publish_paths.txt"}')


FLAG_INFO_RE = re.compile(r'catena|tagged|tag[: ]|marked \[|complexio|paraphrase|same thought|'
                          r'voice not checked|no writings_path', re.I)
FLAG_DECIDE_RE = re.compile(r'misfiled|misattribut|garbled|corrupt|spurious|dubious|not by |wrong|'
                            r'run-together|duplicate|no verse|lacks|truncat|inside|merge by hand|decide', re.I)
DUP_FLAG_RE = re.compile(r'duplicate|same (passage|text|sentence|argument)|another translation|its text is '
                         r'inside|filed again|repeats|contained in|also (in|under|filed|ends|appears)', re.I)


def write_dup_review(book, chapter, d, blocks, dups):
    """work/<run>/dup_review.md: every pair the duplicate flags name, both texts in full, for one
    agent per ~10 pairs (prompts/dup_review.md). One reviewer per pair cost ~40k tokens for ~800
    of text."""
    at = {(b['file'], b['hash']): b for b in blocks}
    pairs = {}
    ruled = {frozenset([(e['file'], e['hash']), tuple(e['signature'].split('|near|')[1].split('|'))])
             for e in ledger() if '|near|' in e.get('signature', '') and e['status'] == 'rejected'}
    for key, reasons in dups.items():
        b = at[key]
        for r in reasons:
            for h in re.findall(r'\b[0-9a-f]{16}\b', r):
                for x in blocks:
                    if (x['hash'] == h and x['father'] == b['father'] and (x['file'], h) != key
                            and set(x['filed']) & set(b['filed'])
                            and frozenset([key, (x['file'], h)]) not in ruled):
                        pairs.setdefault(frozenset([key, (x['file'], h)]), []).append(r)
    lines = [f'# Possible duplicates: {book} {chapter} ({len(pairs)} pairs)', '']
    for i, (pair, reasons) in enumerate(sorted(pairs.items(), key=lambda kv: sorted(kv[0])), 1):
        x, y = (at[k] for k in sorted(pair))
        lines += [f'## {book} {chapter} D{i:02d} | {x["father"]}', 'flagged: ' + ' || '.join(dict.fromkeys(reasons)), '']
        for tag, b in (('A', x), ('B', y)):
            lines += [f'### {tag}: {b["file"]} {b["hash"]} | {b["source_title"] or "(no title)"} | '
                      f'{writings_path(b["source_url"]) or b["source_url"] or "(no url)"}', '<<<', b['quote'], '>>>', '']
    (d / 'dup_review.md').write_text('\n'.join(lines))


def cmd_flags(a):
    """The manifest's FLAGs for the user: the ones that may need a decision listed in full
    (blocks about no verse of the book, misattributions, corrupt text...), informational ones
    (catena tags, missing url...) only counted. Writes work/<run>/flags.md."""
    d = run_dir(a.book, a.chapter)
    flags = [p for p in load_json(d / 'manifest.json', []) if p['action'] == 'flag'
             and not protected(p['file'])]  # an older manifest may still list modern authors
    decided = {e['signature'] for e in ledger()}
    flags = [p for p in flags if not (p.get('near') and p['signature'] in decided)]
    live = {}
    for p in flags:
        f = ROOT / p['file']
        if f.is_file() and any(quote_hash(parse_block(t)['quote']) == p['hash']
                               for t in split_blocks(f.read_text(encoding='utf-8'))[1]):
            live.setdefault((p['file'], p['hash']), []).append(p['reason'])
    # A block the script or a notes agent calls a duplicate of another named one, when that one is
    # still filed by the same father on an overlapping range (a copy under other verses is welcome).
    now = scan(a.book, a.chapter, Bible(a.book))
    filed = {(b['file'], b['hash']): b for b in now}

    def twice(key, reason):
        b = filed.get(key)
        named = set(re.findall(r'\b[0-9a-f]{16}\b', reason))
        return bool(b and DUP_FLAG_RE.search(reason) and any(
            x['hash'] in named and x['father'] == b['father'] and set(x['filed']) & set(b['filed'])
            and (x['file'], x['hash']) != key for x in now))
    dups = {k: v for k, v in live.items() if any(twice(k, r) for r in v)}
    write_dup_review(a.book, a.chapter, d, now, dups)
    live = {k: v for k, v in live.items() if k not in dups}
    placement = {k: v for k, v in live.items()
                 if any(r.startswith('expounds no verse') or 'no verse anchor' in r.lower() for r in v)}
    other = {k: [r for r in v if FLAG_DECIDE_RE.search(r) or not FLAG_INFO_RE.search(r)]
             for k, v in live.items() if k not in placement}
    other = {k: v for k, v in other.items() if v}
    info = len(live) - len(placement) - len(other)
    lines = [f'# Flags: {a.book} {a.chapter} ({len(live) + len(dups)} flagged blocks still in place)', '',
             f'## Perhaps one passage filed twice ({len(dups)}): settle these before the summaries', '']
    lines += [f'- `{f}` {h}: ' + ' || '.join(v) for (f, h), v in dups.items()]
    lines += ['', f'## About no verse of {a.book} ({len(placement)}): refile, keep (an application), or remove', '']
    lines += [f'- `{f}` {h}: ' + ' || '.join(v) for (f, h), v in placement.items()]
    lines += ['', f'## Other flags that may need a decision ({len(other)})', '']
    lines += [f'- `{f}` {h}: ' + ' || '.join(v) for (f, h), v in other.items()]
    lines += ['', f'Informational only (catena tags, missing url, voice unchecked...): {info} blocks.']
    (d / 'flags.md').write_text('\n'.join(lines) + '\n')
    print(f'{a.book} {a.chapter}: {len(dups)} perhaps filed twice, {len(placement)} about no verse, {len(other)} other, {info} informational '
          f'-> {d / "flags.md"}')


def cmd_stale(a):
    """Without notes, only the covering set can be checked: a Summary whose verses gained, lost or
    changed any block (text included, so a dead #c- link is caught) needs its chapter re-run."""
    books = canonical_books()
    folder = ROOT / SUMMARY_FOLDER
    if not folder.is_dir():
        print('no Summary folder')
        return
    by_chapter = {}
    for f in sorted(folder.glob('*.toml')):
        pr = parse_range(f.stem, books)
        if not pr or (a.book and pr[0] != a.book):
            continue
        by_chapter.setdefault((pr[0], pr[1][0]), []).append(f)
    stale = 0
    for (book, ch), files in sorted(by_chapter.items()):
        bible = Bible(book)
        blocks = scan(book, ch, bible)
        for f in files:
            vv = unit_verses(f.stem[len(book) + 1:])
            ch_hash = sha16('\n'.join(sorted({b['hash'] for b in blocks if set(vv) & set(b['filed'])})))
            if existing_summary(f).get('covering_hash') != ch_hash:
                stale += 1
                print(f'CHANGED {f.relative_to(ROOT)}: re-run /verse-summary {book} {ch}')
    print(f'{stale} summaries whose commentaries changed')


# ---------------------------------------------------------------- review (agent per proposal)

def cmd_review_packets(a):
    """One self-contained packet per actionable proposal (flags excluded) for review agents."""
    bible = Bible(a.book)
    snap = snapshot_data(a.book, a.chapter)
    d = run_dir(a.book, a.chapter)
    props = [p for p in load_json(d / 'manifest.json', [])
             if not protected(p['file'])]  # an older manifest may still list modern authors
    filings = book_filings(a.book)
    history = ledger()
    out_dir = d / 'review'
    out_dir.mkdir(exist_ok=True)
    for f in out_dir.glob('P*.md'):
        f.unlink()
    items = []
    for p in props:
        if p['action'] == 'flag':
            continue
        b = next(x for x in snap['blocks'] if x['hash'] == p['hash'] and x['file'] == p['file'])
        n = load_note(a.book, p['hash']) or {}
        books = canonical_books()
        ranges = [Path(p['file']).stem] + p['targets']
        verses = set()
        for r in ranges:
            pr = parse_range(r, books)
            if pr:
                try:
                    verses.update(bible.span(pr[1], pr[2]))
                except ValueError:
                    pass
        near = bible.around(sorted(verses, key=lambda v: bible.index[v]), 2) if verses else []
        lines = [f'# Proposal {p["id"]} ({a.book} {a.chapter}): {p["action"].upper()}', '',
                 f'block file: {p["file"]}',
                 f'proposed: {p["action"]}' + (' -> ' + ' + '.join(p['targets']) if p['targets'] else ''),
                 f'why (derived from an earlier notes pass): {p["reason"]}', '',
                 'What the actions do: MOVE = cut the block from its file and file it under the target(s) '
                 '(several targets = a copy under each); COPY = keep it where it is and add a copy under '
                 'the target(s); DELETE = remove the block from this file.', '',
                 f'## The block ({p["hash"]})',
                 f'father: {b["father"]} | source: {b["source_title"] or "(no title)"} | {b["source_url"] or "(no url)"}',
                 f'writings_path: {writings_path(b["source_url"]) or "(none)"}',
                 f'also filed in: ' + (', '.join(f'{b["father"]}/{st}.toml' for st in sorted(set(
                     filings.get((b['father'], p['hash']), [])) - {Path(p['file']).stem})) or '(nowhere else)'),
                 'other proposals on this block (reviewed separately; if one is applied first, this one may '
                 'no longer make sense): ' + ('; '.join(
                     f'{q["id"]} {q["action"].upper()} {q["file"]}' + (' -> ' + ' + '.join(q['targets']) if q['targets'] else '')
                     for q in props if q['hash'] == p['hash'] and q['id'] != p['id'] and q['action'] != 'flag') or '(none)'),
                 '<<<', b['quote'], '>>>', '']
        folder = p['file'].split('/')[0]
        past = [e for e in history if e.get('hash') == p['hash'] and e.get('file', '').split('/')[0] == folder
                and e.get('action') != 'flag']
        if past:
            lines.append('## Past rulings on this block (to reverse one, say what it got wrong)')
            for e in past:
                if e['status'] == 'edited':  # the proposal as it was before the reviewer changed it
                    lines.append(f'- {e.get("date", "?")} a reviewer changed the proposal {e.get("signature")}'
                                 + (f' to {e["now"]}' if e.get('now') else ''))
                    continue
                lines.append(f'- {e.get("date", "?")} {e["status"]} {e.get("action")} {e["file"]}'
                             + (' -> ' + ' + '.join(e['targets']) if e.get('targets') else '')
                             + f': {e.get("reason", "")}'
                             + (f' | the reviewer: {e["review"]}' if e.get('review') else ''))
            lines.append('')
        if n:
            lines.append('## What the notes pass said the block treats (per verse)')
            for k, e in n.get('verses', {}).items():
                lines.append(f'- {k} {e["level"]}: {e["gist"]}')
            if n.get('flags'):
                lines.append('flags: ' + '; '.join(n['flags']))
            lines.append('')
        lines.append('## KJV (filed range and targets, with 2 verses either side)')
        lines += [f'  {vs(v)} {bible.text[v]}' for v in near]
        others = [x for x in snap['blocks'] if x['father'] == b['father'] and x['hash'] != b['hash']
                  and Path(x['file']).stem in ranges]
        if others:
            lines += ['', '## Other blocks by this father in the files involved (first 400 chars)']
            for x in others:
                lines += [f'- {x["file"]} ({x["hash"]}, {x["source_title"]}): '
                          + x['quote'][:400].replace('\n', ' ')]
        f = out_dir / f'{p["id"]}.md'
        f.write_text('\n'.join(lines))
        items.append({'book': a.book, 'chapter': a.chapter, 'id': p['id'], 'packet': str(f)})
    write_json(out_dir / 'items.json', items)
    print(f'{len(items)} review packets -> {out_dir}')


def cmd_tick(a):
    """Turn review verdicts into manifest ticks. verdicts: [{id, decision: apply|reject,
    action?, targets?, note}]; an edited proposal gets its new action/targets."""
    bible = Bible(a.book)
    books = canonical_books()
    d = run_dir(a.book, a.chapter)
    props = load_json(d / 'manifest.json', [])
    by_id = {p['id']: p for p in props}
    raw = json.loads(Path(a.verdicts).read_text())
    if isinstance(raw, dict):  # the review workflow's output: {"result": [{dir, id, decision, ...}]}
        raw = [r for r in raw.get('result', []) if r.get('dir') == d.name]
    verdicts = {v['id']: v for v in raw}
    for v in verdicts.values():
        p = by_id.get(v['id'])
        if not p or p['action'] == 'flag':
            continue
        if v['decision'] == 'apply' and (v.get('action') or v.get('targets') is not None):
            act, tg = v.get('action') or p['action'], v.get('targets') if v.get('targets') is not None else p['targets']
            bad = [t for t in tg if not parse_range(t, books) or parse_range(t, books)[0] != a.book]
            for t in tg:
                pr = parse_range(t, books)
                if pr:
                    try:
                        bible.span(pr[1], pr[2])
                    except ValueError:
                        bad.append(t)
            if act not in ('move', 'copy', 'delete') or bad or (act != 'delete' and not tg):
                print(f'{p["id"]}: edit rejected (action {act}, bad targets {bad}): proposal dropped')
                v['decision'] = 'reject'
            elif (act, sorted(tg)) != (p['action'], sorted(p['targets'])):
                p['orig_signature'] = p['signature']
                if act != p['action']:
                    p.pop('copies', None)  # 'extra' (keep one copy) belongs to the delete it was
                    if act == 'delete':
                        p['copies'] = 'all'
                p['action'], p['targets'] = act, tg
                p['reason'] += f' | edited in review: {v.get("note", "")}'
                p['signature'] = signature(p)
        p['review'] = v.get('note', '')
    write_json(d / 'manifest.json', props)
    md = (d / 'manifest.md').read_text().splitlines()
    out = []
    for line in md:
        m = re.match(r'- \[[ xX-]\] (P\d{3}) ', line)
        if m and m[1] in verdicts and by_id[m[1]]['action'] != 'flag':
            p = by_id[m[1]]
            tick = 'x' if verdicts[m[1]]['decision'] == 'apply' else '-'
            tgt = (' -> ' + ' + '.join(p['targets'])) if p['targets'] else ''
            line = f'- [{tick}] {p["id"]} {p["action"].upper()} `{p["file"]}`{tgt}'
        out.append(line)
    (d / 'manifest.md').write_text('\n'.join(out) + '\n')
    n_apply = sum(v['decision'] == 'apply' for v in verdicts.values())
    print(f'ticked {n_apply} to apply, {len(verdicts) - n_apply} rejected; edits: '
          + ', '.join(p['id'] for p in props if p.get('orig_signature')))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd', required=True)

    def chap(name, fn, **kw):
        p = sub.add_parser(name)
        p.add_argument('book')
        p.add_argument('chapter', type=int)
        p.set_defaults(fn=fn)
        return p

    chap('snapshot', cmd_snapshot)
    chap('notes-check', cmd_notes_check).add_argument('files', nargs='*')
    chap('dupes', cmd_dupes)
    chap('dupes-check', cmd_dupes_check)
    chap('manifest', cmd_manifest)
    chap('apply', cmd_apply).add_argument('--allow-dirty', action='store_true')
    chap('review-packets', cmd_review_packets)
    chap('tick', cmd_tick).add_argument('verdicts')
    chap('plan', cmd_plan).add_argument('--revise', nargs='*', metavar='C_V',
                                        help='also rewrite these current units (a review found faults)')
    p = chap('check', cmd_check)
    p.add_argument('units', nargs='*')
    p.add_argument('--all', action='store_true')
    chap('notes-amend', cmd_notes_amend).add_argument('files', nargs='*')
    chap('flags', cmd_flags)
    chap('draft-keys', cmd_draft_keys).add_argument('units', nargs='+')
    p = chap('verdicts', cmd_verdicts)
    p.add_argument('file')
    p.add_argument('units', nargs='+')
    chap('mark-verified', cmd_mark_verified).add_argument('units', nargs='+')
    chap('publish', cmd_publish).add_argument('--model', required=True)
    p = sub.add_parser('stale')
    p.add_argument('book', nargs='?')
    p.set_defaults(fn=cmd_stale)
    a = ap.parse_args()
    if a.cmd != 'stale' and a.book not in canonical_books():
        die(f'unknown book "{a.book}" (see book_names.json)')
    a.fn(a)


if __name__ == '__main__':
    main()
