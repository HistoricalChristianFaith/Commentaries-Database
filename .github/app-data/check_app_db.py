#!/usr/bin/env python3
"""Decide whether a new app database may be published, compared with the previous release (SPEC section 8).

    python3 check_app_db.py new.sqlite --previous old.sqlite --summary summary.md
    python3 check_app_db.py new.sqlite --first-release
    python3 check_app_db.py new.sqlite --previous old.sqlite --override "Removed 2,000 copyrighted texts"

Exit status 0 means publish, 1 means stop. --override publishes despite the comparison limits and
the fixed reads and searches, and records the reason in the summary. It can't rescue a database that is
damaged, has the wrong layout or an old version number: phones would refuse it.
"""
import argparse
import json
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from collections import Counter, defaultdict
from contextlib import closing
from pathlib import Path
from typing import NamedTuple

from build_app_db import CITATION, FORMAT, HERE, SCHEMA, UNIT, fts_statements, open_readonly

MAX_TOTAL_LOSS = 0.01        # of commentaries, or of characters
FATHER_MIN = 200             # a father with at least this many commentaries...
MAX_FATHER_LOSS = 0.25       # ...may not lose more than this share of them, or of their characters
SHORT = 20                   # characters
MAX_SHORT_RISE = 50
MAX_CHANGED = 0.25           # of the previous release's texts
FIXED_CHECKS = HERE / 'data' / 'fixed_checks.json'

CHAPTER_ORDER = 'book_id, location_start, year, location_end, father_id, quote_hash'


class Check(NamedTuple):
    name: str
    ok: bool
    detail: str
    can_override: bool = True


class Release:
    """What the comparison needs from one database, read once."""

    def __init__(self, path):
        with closing(open_readonly(path)) as db:
            self.meta = dict(db.execute('SELECT key, value FROM meta'))
            self.rows = db.execute(
                'SELECT b.key, c.location_start, c.location_end, f.name, c.quote_hash, length(c.text), '
                'length(trim(c.text, char(9, 10, 13, 32))) '
                'FROM commentary c JOIN book b ON b.id = c.book_id JOIN father f ON f.id = c.father_id').fetchall()
            self.summaries, self.hidden = db.execute(
                'SELECT count(*), coalesce(sum(hidden), 0) FROM verse_summary').fetchone()
            self.verse_counts = {(k, c): n for k, c, n in db.execute(
                'SELECT b.key, c.chapter, c.verse_count FROM chapter c JOIN book b ON b.id = c.book_id')}
        self.places = Counter(r[:5] for r in self.rows)
        self.texts = Counter(r[4] for r in self.rows)
        self.characters = sum(r[5] for r in self.rows)
        self.empty = sum(r[6] == 0 for r in self.rows)
        self.short = sum(r[6] < SHORT for r in self.rows)
        self.fathers = defaultdict(lambda: [0, 0])
        self.father_texts = defaultdict(Counter)
        for r in self.rows:
            self.fathers[r[3]][0] += 1
            self.fathers[r[3]][1] += r[5]
            self.father_texts[r[3]][r[4]] += 1

    @property
    def version(self):
        return int(self.meta['data_version'])


def layout(db):
    return {(kind, name, re.sub(r'\s+', ' ', sql)) for kind, name, sql in db.execute(
        "SELECT type, name, sql FROM sqlite_master WHERE sql IS NOT NULL")}


def structure_checks(path):
    """Is this a sound database in the agreed layout? Nothing here can be overridden."""
    checks = []

    def add(name, bad, good='ok'):
        checks.append(Check(name, not bad, str(bad) if bad else good, False))
    try:
        with closing(open_readonly(path)) as db, closing(sqlite3.connect(':memory:')) as wanted:
            result = [r[0] for r in db.execute('PRAGMA integrity_check').fetchmany(3)]
            add('SQLite integrity', result != ['ok'] and result)
            add('Foreign keys', db.execute('PRAGMA foreign_key_check').fetchmany(3))
            wanted.executescript(SCHEMA.read_text(encoding='utf-8'))
            different = sorted({name for _, name, _ in layout(db) ^ layout(wanted)})
            add('Layout matches schema.sql', different and f'different: {", ".join(different)}')
            if different:
                return checks
            meta = dict(db.execute('SELECT key, value FROM meta'))
            version = db.execute('PRAGMA user_version').fetchone()[0]
            wrong = (set(meta) != {'format', 'data_version', 'source_commit', 'published'} or version != FORMAT
                     or meta['format'] != str(FORMAT) or not re.fullmatch(r'[1-9]\d*', meta['data_version']))
            add('Format and version', wrong and f'user_version {version}, meta {meta}', f'format {FORMAT}')

            ids = [r[0] for r in db.execute(f'SELECT id FROM commentary ORDER BY {CHAPTER_ORDER}')]
            add('Commentary ids are in chapter order', ids != list(range(1, len(ids) + 1)) and 'out of order')
            names = [r[0] for r in db.execute('SELECT name FROM father ORDER BY id')]
            add('Father ids are in name order', names != sorted(names) and 'out of order')

            hashes = {r[0] for r in db.execute('SELECT DISTINCT quote_hash FROM commentary')}
            wrong = [i for i, text, hidden in db.execute('SELECT id, text, hidden FROM verse_summary')
                     if hidden != any(h not in hashes for h in CITATION.findall(text))]
            add('Summaries with missing citations are hidden', wrong and f'{len(wrong)} wrong, e.g. id {wrong[0]}')

            lost = db.execute(f'''
                SELECT count(*) FROM (SELECT book_id, location_start AS l FROM commentary
                                      UNION ALL SELECT book_id, location_end FROM commentary
                                      UNION ALL SELECT book_id, location FROM bible_kjv) p
                LEFT JOIN chapter c ON c.book_id = p.book_id AND c.chapter = p.l / {UNIT}
                WHERE c.chapter IS NULL OR (p.l % {UNIT} > c.verse_count AND p.l % {UNIT} <> 99999)''').fetchone()[0]
            add('Every verse and commentary is reachable', lost and f'{lost} beyond the last chapter or verse')
    except (sqlite3.Error, ValueError, KeyError) as error:
        checks.append(Check('Database can be read', False, str(error), False))
    return checks


def comparison_checks(new, old):
    checks = [Check('Data version goes up', new.version > old.version, f'{old.version} to {new.version}', False)]

    def loss(before, after):
        return (before - after) / before if before else 0

    for name, before, after in (('Total commentaries', len(old.rows), len(new.rows)),
                                ('Total characters', old.characters, new.characters)):
        checks.append(Check(f'{name} fall by at most {MAX_TOTAL_LOSS:.0%}', loss(before, after) <= MAX_TOTAL_LOSS,
                            f'{before:,} to {after:,} ({-loss(before, after):+.2%})'))
    shrunk = []
    for father, (count, characters) in sorted(old.fathers.items()):
        now = new.fathers.get(father, (0, 0))
        if count >= FATHER_MIN and max(loss(count, now[0]), loss(characters, now[1])) > MAX_FATHER_LOSS:
            shrunk.append(f'{father}: {count:,} to {now[0]:,} commentaries, {characters:,} to {now[1]:,} characters')
    checks.append(Check(f'No large father loses over {MAX_FATHER_LOSS:.0%}', not shrunk, '; '.join(shrunk) or 'ok'))
    checks.append(Check(f'Texts under {SHORT} characters rise by at most {MAX_SHORT_RISE}',
                        new.short - old.short <= MAX_SHORT_RISE, f'{old.short:,} to {new.short:,}'))
    changed = changed_share(new, old)
    checks.append(Check(f'At most {MAX_CHANGED:.0%} of texts changed', changed <= MAX_CHANGED, f'{changed:.2%}'))
    return checks


def changed_share(new, old):
    """Share of the previous release's texts that no longer exist word for word."""
    return 1 - (old.texts & new.texts).total() / old.texts.total() if old.texts else 0


def clone(source, target):
    # An APFS clone is instant; anywhere else, copy.
    if sys.platform != 'darwin' or subprocess.run(['cp', '-c', source, target], capture_output=True).returncode:
        shutil.copyfile(source, target)


def fixed_checks(path, wanted):
    """Known reads and searches, on a copy with the search index built just as the phone builds it."""
    problems = []
    with tempfile.TemporaryDirectory(prefix='hcf-check-') as folder:
        copy = Path(folder) / 'copy.sqlite'
        clone(path, copy)
        copy.chmod(0o644)
        with closing(sqlite3.connect(copy)) as db:
            db.execute('PRAGMA journal_mode = OFF')
            db.execute('PRAGMA synchronous = OFF')
            for table in ('commentary_fts', 'bible_fts'):
                for statement in fts_statements(table):
                    db.execute(statement)
                db.execute(f"INSERT INTO {table}({table}, rank) VALUES ('integrity-check', 1)")
            book = dict(db.execute('SELECT key, id FROM book'))
            for key, chapter, verse, text in wanted['verses']:
                found = db.execute('SELECT text FROM bible_kjv WHERE book_id = ? AND location = ?',
                                   (book.get(key), chapter * UNIT + verse)).fetchone()
                if found != (text,):
                    problems.append(f'{key} {chapter}:{verse} reads {found}')
            for key, chapter, least in wanted['chapter_commentaries']:
                found = db.execute('SELECT count(*) FROM commentary WHERE book_id = ? AND location_end >= ? AND location_start < ?',
                                   (book.get(key), chapter * UNIT, (chapter + 1) * UNIT)).fetchone()[0]
                if found < least:
                    problems.append(f'{key} {chapter} has {found} commentaries, expected at least {least}')
            for query, least, key, chapter, verse in wanted['bible_searches']:
                found = db.execute('SELECT k.book_id, k.location FROM bible_fts JOIN bible_kjv k ON k.id = bible_fts.rowid '
                                   'WHERE bible_fts MATCH ?', (query,)).fetchall()
                if len(found) < least or (book.get(key), chapter * UNIT + verse) not in found:
                    problems.append(f'Bible search {query}: {len(found)} hits, expected at least {least} including {key} {chapter}:{verse}')
            for query, least, contains in wanted['commentary_searches']:
                found = db.execute('SELECT c.text FROM commentary_fts JOIN commentary c ON c.id = commentary_fts.rowid '
                                   'WHERE commentary_fts MATCH ?', (query,)).fetchall()
                # Punctuation between the words still matches a phrase, so ignore it here too.
                right = sum(contains in ' '.join(re.findall(r'\w+', t.lower())) for t, in found)
                if len(found) < least or right < len(found):
                    problems.append(f'commentary search {query}: {len(found)} hits, {right} of them right, expected at least {least}')
    return Check('Fixed reads and searches', not problems, '; '.join(problems) or 'ok')


def run_checks(new_path, old_path=None, wanted=None):
    """Returns (checks, new Release or None, old Release or None)."""
    checks = structure_checks(new_path)
    if not all(c.ok for c in checks):
        return checks, None, None
    new, old = Release(new_path), None
    checks.append(Check('No empty commentary', new.empty == 0, f'{new.empty} empty'))
    if old_path:
        try:
            old = Release(old_path)
            checks += comparison_checks(new, old)
        except (sqlite3.Error, ValueError, KeyError) as error:
            checks.append(Check('Previous release can be read', False, str(error), False))
    checks.append(fixed_checks(new_path, wanted or json.loads(FIXED_CHECKS.read_text(encoding='utf-8'))))
    return checks, new, old


def verdict(checks, override):
    failed = [c for c in checks if not c.ok]
    if not failed:
        return True, 'PUBLISH: every check passed'
    if any(not c.can_override for c in failed):
        return False, 'STOP: a check failed that cannot be overridden'
    if override:
        return True, f'PUBLISH: overridden. Reason: {override}'
    return False, 'STOP: a check failed'


def summary(checks, new, old, message):
    lines = ['# App data release', '', f'**{message}**', '']
    if new:
        m = new.meta
        lines += [f'Version {m["data_version"]}, published {m["published"]}, from commit {m["source_commit"]}. '
                  + (f'Compared with version {old.version}.' if old else 'First release: nothing to compare with.'), '']
    if new and old:
        added, removed = (new.places - old.places).total(), (old.places - new.places).total()
        lines += ['| | Before | Now |', '|---|---|---|']
        for name, a, b in (('Commentaries', len(old.rows), len(new.rows)), ('Characters', old.characters, new.characters),
                           ('Fathers with commentaries', len(old.fathers), len(new.fathers)),
                           ('Summaries', old.summaries, new.summaries), ('Hidden summaries', old.hidden, new.hidden)):
            lines.append(f'| {name} | {a:,} | {b:,} |')
        lines += ['', f'- Rows added: {added:,}', f'- Rows removed: {removed:,} (an edited or moved text counts as one of each)',
                  f'- Texts changed or removed: {changed_share(new, old):.2%} of the previous release', '']
        affected = []
        for father in set(new.father_texts) | set(old.father_texts):
            now, before = new.father_texts.get(father, Counter()), old.father_texts.get(father, Counter())
            plus, minus = (now - before).total(), (before - now).total()
            if plus or minus:
                affected.append((-(plus + minus), father, before.total(), now.total(), plus, minus))
        if affected:
            lines += ['## Fathers most affected', '', '| Father | Before | Now | Texts added | Texts removed |', '|---|---|---|---|---|']
            lines += [f'| {f} | {b:,} | {n:,} | {p:,} | {m:,} |' for _, f, b, n, p, m in sorted(affected)[:15]]
            lines.append('')
        moved = [f'{k} {c}: {old.verse_counts.get((k, c), "none")} to {new.verse_counts.get((k, c), "none")}'
                 for k, c in sorted(new.verse_counts.keys() | old.verse_counts.keys())
                 if new.verse_counts.get((k, c)) != old.verse_counts.get((k, c))]
        if moved:
            lines += [f'**Verse counts changed** (often a mistyped file name): {"; ".join(moved[:20])}', '']
    lines += ['## Checks', '', '| Check | Result | Detail |', '|---|---|---|']
    lines += [f'| {c.name} | {"pass" if c.ok else "**FAIL**"} | {c.detail.replace("|", "/")[:600]} |' for c in checks]
    return '\n'.join(lines) + '\n'


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('new', type=Path)
    compare = parser.add_mutually_exclusive_group(required=True)
    compare.add_argument('--previous', type=Path, help='the last published database, unpacked')
    compare.add_argument('--first-release', action='store_true', help='there is nothing to compare with')
    parser.add_argument('--override', metavar='REASON', help='publish anyway, recording why')
    parser.add_argument('--summary', type=Path, help='also write the one-page summary here')
    parser.add_argument('--fixed-checks', type=Path, default=FIXED_CHECKS)
    args = parser.parse_args(argv)
    if args.override is not None and not args.override.strip():
        parser.error('--override needs a reason')
    wanted = json.loads(args.fixed_checks.read_text(encoding='utf-8'))
    checks, new, old = run_checks(args.new, args.previous, wanted)
    publish, message = verdict(checks, args.override)
    page = summary(checks, new, old, message)
    if args.summary:
        args.summary.write_text(page, encoding='utf-8')
    print(page)
    return 0 if publish else 1


if __name__ == '__main__':
    sys.exit(main())
