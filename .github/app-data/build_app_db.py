#!/usr/bin/env python3
"""Build the app's content database (schema.sql) from a compiled Commentaries-Database and kjv.sqlite.

    python3 build_app_db.py compiled.sqlite kjv.sqlite -o app.sqlite \
        --data-version 20261225 --source-commit dec54095f3 --published 2026-12-25

The same inputs give a byte-identical file (with the same SQLite version). Anything unexpected in the
inputs stops the build with a list of what is wrong; no row is ever skipped quietly.

Modern authors (modern_author in their metadata.toml) are left out, and the notes say how many texts
that was. Summaries that mention them stay, with the name as plain text instead of a link.
"""
import argparse
import datetime
import json
import os
import re
import sqlite3
import tempfile
import unicodedata
from collections import Counter
from contextlib import closing
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCHEMA = HERE / 'schema.sql'
BOOKS_JSON = HERE / 'data' / 'books.json'
FORMAT = 1
UNIT = 1_000_000          # location = chapter * UNIT + verse
END_OF_CHAPTER = 99_999   # a location_end verse meaning "to the end of the chapter"
UNKNOWN_YEAR = 9999
KJV_HEADER_ROW = ('book', 'txt_location', 'txt')  # kjv.sqlite was imported from a CSV, header included
CITATION = re.compile(r'\(#c-([^)\s]*)\)')
LINK = re.compile(r'\[([^\]]+)\]\(#c-([0-9a-f]{16})\)')  # the same as SummaryMarkup in the app
HASH = re.compile(r'[0-9a-f]{16}')


class BuildError(Exception):
    """The inputs contain something this script does not expect."""


class Problems:
    def __init__(self):
        self.items = []

    def add(self, text):
        self.items.append(text)

    def stop_if_any(self, what):
        if self.items:
            more = f'\n  ... and {len(self.items) - 25} more' if len(self.items) > 25 else ''
            raise BuildError(f'{len(self.items)} problem(s) in {what}:\n  ' + '\n  '.join(self.items[:25]) + more)


def open_readonly(path):
    path = Path(path).resolve()
    if not path.is_file():
        raise BuildError(f'no such file: {path}')
    return sqlite3.connect(f'{path.as_uri()}?mode=ro', uri=True)


def load_books(path=BOOKS_JSON):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def fts_statements(table):
    """The CREATE and rebuild statements for an FTS table, taken from the comments at the end of schema.sql."""
    found = re.findall(rf'^-- ((?:CREATE VIRTUAL TABLE|INSERT INTO) {table}\b.*;)$', SCHEMA.read_text(encoding='utf-8'), re.M)
    if len(found) != 2:
        raise BuildError(f'schema.sql should have two commented statements for {table}, found {len(found)}')
    return found


def father_key(name):
    """Father names come from folder names, and macOS may hand the "é" of Lérins back as two characters
    where git stores one. Without this, the same commit gives a different name depending on where it was compiled."""
    return unicodedata.normalize('NFC', name) if isinstance(name, str) else name


def filled(value):
    return isinstance(value, str) and value.strip() != ''


# ---- reading the inputs

def read_kjv(kjv_path, books):
    """Rows (book key, location, text), filed under the app's books, in Bible order."""
    order = {b['key']: i for i, b in enumerate(books['books'])}
    chapters = {b['key']: len(b['site_verse_counts']) for b in books['books']}
    moved = {(o['kjv_book'], o['kjv_chapter']): (o['book'], o['chapter']) for o in books['kjv_overrides']}
    not_in_app = books['kjv_not_in_app']
    problems, verses, left_out = Problems(), {}, {}
    with closing(open_readonly(kjv_path)) as db:
        rows = db.execute('SELECT book, txt_location, txt FROM bible_kjv').fetchall()
    for book, location, text in rows:
        if (book, location, text) == KJV_HEADER_ROW:
            continue
        if type(location) is not int or not filled(text) or '\0' in text:
            problems.add(f'KJV {book} {location!r}: bad location or empty text')
            continue
        # Every verse in kjv.sqlite starts with a stray space.
        text = text.strip()
        if book in not_in_app:
            left_out[book, location] = text
            continue
        chapter, verse = divmod(location, UNIT)
        book, chapter = moved.get((book, chapter), (book, chapter))
        if book not in order:
            problems.add(f'KJV: unknown book "{book}"')
        elif not 1 <= chapter <= chapters[book]:
            problems.add(f'KJV {book} {chapter}:{verse}: the book has {chapters[book]} chapters')
        elif (book, chapter * UNIT + verse) in verses:
            problems.add(f'KJV {book} {chapter}:{verse} appears twice')
        else:
            verses[book, chapter * UNIT + verse] = text
    for (book, location), text in left_out.items():
        # "duplicate of X" must stay true, or text would be lost.
        same_as = re.fullmatch(r'duplicate of (\w+)', not_in_app[book])
        if same_as and verses.get((same_as[1], location)) != text:
            problems.add(f'KJV {book} {location}: left out as a duplicate of {same_as[1]}, but the text differs')
    have = {(b, l // UNIT) for b, l in verses}
    for book, count in chapters.items():
        for chapter in range(1, count + 1):
            if (book, chapter) not in have:
                problems.add(f'KJV has no text for {book} {chapter}')
    problems.stop_if_any('the KJV text')
    return [(b, l, t) for (b, l), t in sorted(verses.items(), key=lambda v: (order[v[0][0]], v[0][1]))]


def check_place(problems, where, book, start, end, chapters):
    if book not in chapters:
        problems.add(f'{where}: unknown book "{book}"')
        return
    if type(start) is not int or type(end) is not int:
        problems.add(f'{where}: location is not an integer')
        return
    (c1, v1), (c2, v2) = divmod(start, UNIT), divmod(end, UNIT)
    if not (1 <= c1 <= chapters[book] and 1 <= c2 <= chapters[book]):
        problems.add(f'{where}: {book} has {chapters[book]} chapters')
    elif not 1 <= v1 < END_OF_CHAPTER or not 1 <= v2 <= END_OF_CHAPTER:
        problems.add(f'{where}: impossible verse {v1} or {v2}')
    elif end < start:
        problems.add(f'{where}: ends before it starts')


def read_fathers(db):
    """Returns ({name: (year, wiki, category, condemned)}, {names of modern authors}), the modern ones in both."""
    # Older commits of Commentaries-Database don't have the column: nobody is marked there.
    columns = {row[1] for row in db.execute('PRAGMA table_info(father_meta)')}
    modern_author = 'modern_author' if 'modern_author' in columns else '0'
    problems, fathers, modern = Problems(), {}, set()
    for name, year, wiki, category, condemned, is_modern in db.execute(
            f'SELECT name, default_year, wiki_url, father_category, condemned_by_council, {modern_author} FROM father_meta'):
        name = father_key(name)
        if not filled(name) or name != name.strip():
            problems.add(f'father name {name!r} is empty or has spaces around it')
            continue
        if name in fathers:
            problems.add(f'father {name!r} appears twice')
        # The compiled column is text, so an integer arrives as "437".
        if not re.fullmatch(r'-?\d+', str(year)):
            problems.add(f'father {name}: default year {year!r} is not an integer')
            continue
        if condemned not in (0, 1):
            problems.add(f'father {name}: condemned flag is {condemned!r}')
        if is_modern not in (0, 1):
            problems.add(f'father {name}: modern author flag is {is_modern!r}')
        fathers[name] = (int(year), wiki or None, category or None, condemned)
        if is_modern:
            modern.add(name)
    problems.stop_if_any('the fathers')
    return fathers, modern


def read_commentary(db, fathers, chapters):
    """Rows (book, start, end, year, father, qualifier, text, source title, source URL, quote hash)."""
    problems, rows = Problems(), []
    for file_name, *row in db.execute(
            'SELECT file_name, book, location_start, location_end, ts, father_name, append_to_author_name, '
            'txt, source_title, source_url, quote_hash FROM commentary'):
        book, start, end, year, father, qualifier, text, title, url, quote_hash = row
        father = father_key(father)
        where = f'{father}/{file_name}'
        check_place(problems, where, book, start, end, chapters)
        if father not in fathers:
            problems.add(f'{where}: father missing from father_meta')
        if type(year) is not int or not (-4000 <= year <= 2100 or year == UNKNOWN_YEAR):
            problems.add(f'{where}: year {year!r} is not an integer from -4000 to 2100, or {UNKNOWN_YEAR}')
        if not filled(text) or '\0' in text:
            problems.add(f'{where}: empty text or a NUL character')
        if not isinstance(quote_hash, str) or not HASH.fullmatch(quote_hash):
            problems.add(f'{where}: bad quote_hash {quote_hash!r}')
        rows.append((book, start, end, year, father, qualifier or None, text, title or '', url or None, quote_hash))
    if not rows:
        problems.add('there are no commentaries')
    problems.stop_if_any('the commentaries')
    return rows


def read_summaries(db, known_hashes, left_out, chapters):
    """Rows (book, start, end, text, generated, model, hidden), and how many summaries cite a removed text.

    A link to a text that isn't in the app becomes plain text: "[Lewis](#c-...)" reads "Lewis". The summary is
    shown all the same, whether the text was left out on purpose or removed since the summary was written.
    Only a citation that isn't a proper link, which would show as "(#c-...)", hides it."""
    problems, rows, outdated = Problems(), [], 0
    for file_name, book, start, end, text, generated, model in db.execute(
            'SELECT file_name, book, location_start, location_end, txt, generated, model FROM verse_summary'):
        where = f'Summary/{file_name}'
        check_place(problems, where, book, start, end, chapters)
        if not (filled(text) and filled(generated) and filled(model)):
            problems.add(f'{where}: empty text, date or model')
            continue
        cited = CITATION.findall(text)
        for h in cited:
            if not HASH.fullmatch(h):
                problems.add(f'{where}: malformed citation #c-{h}')
        outdated += any(h not in known_hashes and h not in left_out for h in cited)
        text = LINK.sub(lambda link: link[0] if link[2] in known_hashes else link[1], text)
        cited = CITATION.findall(text)
        rows.append((book, start, end, text, generated, model, int(any(h not in known_hashes for h in cited))))
    problems.stop_if_any('the summaries')
    return rows, outdated


def count_verses(books, kjv, places):
    """Verses per chapter: the highest verse the KJV text, a commentary or a summary reaches.

    So nothing is unreachable, and no chapter offers a verse that has neither text nor commentary.
    Returns ({(book, chapter): count}, [notes on every disagreement]).
    """
    kjv_last, last = {}, {}
    for book, location, _ in kjv:
        chapter, verse = divmod(location, UNIT)
        kjv_last[book, chapter] = max(verse, kjv_last.get((book, chapter), 0))
    last.update(kjv_last)
    for book, start, end in places:
        for chapter, verse in (divmod(start, UNIT), divmod(end, UNIT)):
            if verse != END_OF_CHAPTER and verse > last[book, chapter]:
                last[book, chapter] = verse
    notes = []
    for b in books['books']:
        for chapter, site in enumerate(b['site_verse_counts'], 1):
            key = b['key'], chapter
            if not site == kjv_last[key] == last[key]:
                notes.append(f'{b["name"]} {chapter}: site {site}, KJV {kjv_last[key]}, using {last[key]}')
    return last, notes


# ---- writing

def write_database(out, books, meta, verse_counts, kjv, fathers=None, commentary=(), summaries=(), bible_index=False):
    """Write to a temporary file beside `out`, check it, then move it into place in one step."""
    out = Path(out)
    fathers = fathers or {}
    book_id = {b['key']: i for i, b in enumerate(books['books'], 1)}
    # Sorting str compares code points, which is the same order as UTF-8 bytes.
    father_id = {name: i for i, name in enumerate(sorted(fathers), 1)}
    # Title and URL both empty means there is no source at all.
    sources = sorted({(r[7], r[8]) for r in commentary if r[7] or r[8]}, key=lambda s: (s[0], s[1] or ''))
    source_id = {s: i for i, s in enumerate(sources, 1)}

    def commentary_order(r):
        book, start, end, year, father, qualifier, text, title, url, quote_hash = r
        # After quote_hash comes only a tie-break, so that the output can't depend on input order.
        return (book_id[book], start, year, end, father_id[father], quote_hash, text, qualifier or '', title, url or '')

    out.parent.mkdir(parents=True, exist_ok=True)
    handle, staged = tempfile.mkstemp(prefix=f'.{out.name}.', suffix='.tmp', dir=out.parent)
    os.close(handle)
    try:
        with closing(sqlite3.connect(staged, isolation_level=None)) as db:
            db.execute('PRAGMA page_size = 4096')
            db.execute('PRAGMA journal_mode = OFF')
            db.execute('PRAGMA synchronous = OFF')
            db.executescript(SCHEMA.read_text(encoding='utf-8'))
            db.execute('PRAGMA foreign_keys = ON')
            db.execute('BEGIN')
            db.executemany('INSERT INTO meta VALUES (?, ?)', sorted((k, str(v)) for k, v in meta.items()))
            db.executemany('INSERT INTO book VALUES (?, ?, ?, ?, ?)', (
                (book_id[b['key']], b['key'], b['name'], b['testament'], len(b['site_verse_counts']))
                for b in books['books']))
            db.executemany('INSERT INTO chapter VALUES (?, ?, ?)', sorted(
                (book_id[b], c, n) for (b, c), n in verse_counts.items()))
            db.executemany('INSERT INTO book_alias VALUES (?, ?)', sorted(
                (a, book_id[b['key']]) for b in books['books'] for a in b['aliases']))
            db.executemany('INSERT INTO bible_kjv VALUES (?, ?, ?, ?)', (
                (i, book_id[b], l, t) for i, (b, l, t) in enumerate(kjv, 1)))
            db.executemany('INSERT INTO father VALUES (?, ?, ?, ?, ?, ?)', (
                (i, name, *fathers[name]) for name, i in father_id.items()))
            db.executemany('INSERT INTO source VALUES (?, ?, ?)', ((i, *s) for s, i in source_id.items()))
            db.executemany('INSERT INTO commentary VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)', (
                (i, book_id[r[0]], r[1], r[2], r[3], father_id[r[4]], r[5], r[6], source_id.get((r[7], r[8])), r[9])
                for i, r in enumerate(sorted(commentary, key=commentary_order), 1)))
            db.executemany('INSERT INTO verse_summary VALUES (?, ?, ?, ?, ?, ?, ?, ?)', (
                (i, book_id[r[0]], *r[1:]) for i, r in enumerate(
                    sorted(summaries, key=lambda r: (book_id[r[0]], *r[1:])), 1)))
            db.execute('COMMIT')
            if bible_index:
                for statement in fts_statements('bible_fts'):
                    db.execute(statement)
                db.execute("INSERT INTO bible_fts(bible_fts) VALUES ('optimize')")
            db.execute('VACUUM')
            if (result := db.execute('PRAGMA integrity_check').fetchall()) != [('ok',)]:
                raise BuildError(f'integrity_check: {result[:5]}')
            if result := db.execute('PRAGMA foreign_key_check').fetchall():
                raise BuildError(f'foreign_key_check: {result[:5]}')
            counts = {t: db.execute(f'SELECT count(*) FROM {t}').fetchone()[0]
                      for t in ('commentary', 'verse_summary', 'father', 'bible_kjv')}
        expected = dict(commentary=len(commentary), verse_summary=len(summaries), father=len(fathers), bible_kjv=len(kjv))
        if counts != expected:
            raise BuildError(f'wrote {counts}, expected {expected}')
        os.chmod(staged, 0o644)
        os.replace(staged, out)
    finally:
        Path(staged).unlink(missing_ok=True)
    return counts


def build(compiled, kjv_path, out, data_version, source_commit, published, books=None, kjv_only_out=None):
    """Build the app database, and optionally the small KJV-only one from the same inputs.

    Returns {'counts', 'notes', 'hidden_summaries'}.
    """
    books = books or load_books()
    if type(data_version) is not int or data_version < 1:
        raise BuildError(f'data version {data_version!r} is not a positive integer')
    if not re.fullmatch(r'[0-9a-f]{7,40}', source_commit):
        raise BuildError(f'source commit {source_commit!r} is not a commit hash')
    try:
        if datetime.date.fromisoformat(published).isoformat() != published:
            raise ValueError
    except ValueError:
        raise BuildError(f'published date {published!r} is not YYYY-MM-DD') from None
    aliases = Counter(a for b in books['books'] for a in b['aliases'])
    if bad := [a for a, n in aliases.items() if n > 1 or not re.fullmatch('[a-z0-9]+', a)]:
        raise BuildError(f'aliases are ambiguous or not normalized: {bad}')

    chapters = {b['key']: len(b['site_verse_counts']) for b in books['books']}
    kjv = read_kjv(kjv_path, books)
    with closing(open_readonly(compiled)) as db:
        fathers, modern = read_fathers(db)
        everything = read_commentary(db, fathers, chapters)
        commentary = [r for r in everything if r[4] not in modern]
        # A text that someone else has too is still in the app, so its links still work.
        known = {r[9] for r in commentary}
        summaries, outdated = read_summaries(db, known, {r[9] for r in everything} - known, chapters)
    fathers = {name: values for name, values in fathers.items() if name not in modern}
    verse_counts, notes = count_verses(books, kjv, [r[:3] for r in commentary] + [r[:3] for r in summaries])
    keys = Counter((r[0], r[1], r[2], r[3], r[4], r[9]) for r in commentary)
    if repeated := [k for k, n in keys.items() if n > 1]:
        notes.append(f'{len(repeated)} commentaries repeat exactly (same place, father, year and text), e.g. {repeated[0]}')
    if modern:
        notes.append(f'left out {len(everything) - len(commentary):,} commentaries by modern authors: {", ".join(sorted(modern))}')
    if outdated:
        notes.append(f'{outdated:,} summaries cite a commentary that is gone; they are shown, with its link as plain text')
    meta = dict(format=FORMAT, data_version=data_version, source_commit=source_commit, published=published)
    counts = write_database(out, books, meta, verse_counts, kjv, fathers, commentary, summaries)
    if kjv_only_out:
        write_database(kjv_only_out, books, meta, verse_counts, kjv, bible_index=True)
    return {'counts': counts, 'notes': notes, 'hidden_summaries': sum(r[6] for r in summaries)}


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('compiled', type=Path, help='output of compile_data.py sqlite')
    parser.add_argument('kjv', type=Path, help="the website's kjv.sqlite")
    parser.add_argument('-o', '--out', type=Path, required=True)
    parser.add_argument('--data-version', type=int, required=True)
    parser.add_argument('--source-commit', required=True)
    parser.add_argument('--published', required=True, help='YYYY-MM-DD')
    parser.add_argument('--kjv-only-out', type=Path, help='also write the small KJV-only database here')
    args = parser.parse_args()
    try:
        result = build(args.compiled, args.kjv, args.out, args.data_version, args.source_commit, args.published,
                       kjv_only_out=args.kjv_only_out)
    except BuildError as error:
        raise SystemExit(f'BUILD STOPPED: {error}')
    print(f'Wrote {args.out} ({args.out.stat().st_size:,} bytes): {result["counts"]}')
    print(f'Hidden summaries: {result["hidden_summaries"]}')
    for note in result['notes']:
        print(f'Note: {note}')


if __name__ == '__main__':
    main()
