import sys
import os
import json
import sqlite3
import csv
from pathlib import Path
import rtoml
import uuid
from typing import NamedTuple, Dict
import re
import argparse
import hashlib


# AI-generated verse summaries (see .claude/skills/verse-summary): not a father. Compiled into
# their own sqlite table, verse_summary, never into commentary or father_meta.
SUMMARY_FOLDER = 'Summary'


class VerseRange(NamedTuple):
    start_chapter: int
    start_verse: int
    end_chapter: int
    end_verse: int


def string_to_verse_range(verse_string: str) -> VerseRange:
    """

    :param verse_string: A verse string i.e. 1_57-58 or 1_57-2_32
    :return:
    """
    verse_pieces = re.split('[_-]', verse_string)
    start_chapter = verse_pieces[0]
    start_verse = verse_pieces[1]
    if len(verse_pieces) == 2:
        # i.e. 1_56
        end_chapter = start_chapter
        end_verse = start_verse
    elif len(verse_pieces) == 3:
        # i.e. 1_57-57
        end_chapter = start_chapter
        end_verse = verse_pieces[2]
    elif len(verse_pieces) == 4:
        # i.e. 1_57-2_32
        end_chapter = verse_pieces[2]
        end_verse = verse_pieces[3]
    else:
        raise ValueError(f'Unexpected format of verse_string: {verse_string}')

    return VerseRange(
        start_chapter=int(start_chapter),
        start_verse=int(start_verse),
        end_chapter=int(end_chapter),
        end_verse=int(end_verse)
    )


def encode_chapter_verse(chapter: int, verse: int) -> int:
    return (chapter * 1000000) + verse


def quote_hash(quote: str) -> str:
    """A block's stable id: the first 16 hex digits of the SHA-256 of its quote (parsed,
    trimmed, UTF-8). The same definition as the Portuguese mirror's quote_hash (issue #54)."""
    return hashlib.sha256(quote.strip().encode('utf-8')).hexdigest()[:16]


def parse_location(file: Path, canonical_books):
    """'<Book> C_V[-V | -C_V].toml' -> (book key, location_start, location_end)."""
    fn_pieces = file.stem.split(" ")
    book_name = " ".join(fn_pieces[:-1])
    if book_name not in canonical_books:
        raise ValueError(
            f'Unrecognized book name "{book_name}" in {file.relative_to(Path.cwd())}. '
            f'See book_names.json for the list of valid book names.'
        )
    verse_range = string_to_verse_range(fn_pieces[-1])
    return (book_name.lower().replace(" ", ""),
            encode_chapter_verse(verse_range.start_chapter, verse_range.start_verse),
            encode_chapter_verse(verse_range.end_chapter, verse_range.end_verse))


SUMMARY_KEYS = ('text', 'generated', 'model', 'input_hash', 'input_count')


def process_summaries(file_list, canonical_books):
    """Summary/<Book C_V>.toml: exactly one [summary] table (see the verse-summary skill)."""
    rows = []
    for file in file_list:
        if file.parent.name != SUMMARY_FOLDER or file.parent.parent != Path.cwd():
            continue
        try:
            book, location_start, location_end = parse_location(file, canonical_books)
            toml_obj = rtoml.load(file.read_text(encoding='utf-8'))
            s = toml_obj.get('summary')
            if not isinstance(s, dict) or set(toml_obj) != {'summary'}:
                raise ValueError('a Summary file holds exactly one [summary] table and nothing else')
            missing = [k for k in SUMMARY_KEYS if k not in s]
            if missing:
                raise ValueError(f'[summary] is missing {", ".join(missing)}')
            rows.append([book, location_start, location_end, file.name, s['text'].strip(),
                         str(s['generated']), s['model'], s['input_hash'], int(s['input_count'])])
        except BaseException as error:
            print("******Error in", file)
            print("Error Reads: ", error)
            raise
    return rows


def process_toml():
    all_toml = [path for path in Path.cwd().glob('**/*') if path.is_file() and path.suffix == '.toml']
    summary_dir = Path.cwd() / SUMMARY_FOLDER
    file_list = [path for path in all_toml if path.parent != summary_dir]

    book_names_path = Path(__file__).parent / 'book_names.json'
    with book_names_path.open('r', encoding='utf-8') as f:
        book_names_data = json.load(f)
    canonical_books = set(book_names_data['canonical_names'])

    father_meta_data = {}

    # First loop through all metadata files, build them up into default lookup table
    total_file_count = 0
    for file in file_list:
        # Pseudo-Jerome/Mark 6_35-44.toml
        short_file_name = file.relative_to(Path.cwd())
        if short_file_name.name == 'metadata.toml':
            toml_str = file.read_text()
            toml_obj = rtoml.load(toml_str)
            father_meta_data[file.parent.name] = toml_obj
        elif file.suffix == '.toml':
            total_file_count += 1

    # Every father folder needs a metadata.toml (default_year, wiki, father_category): without
    # one the father has no father_meta row and his commentaries have no default year
    metadata_problems = []
    father_folders = {file.parent for file in file_list if file.name != 'metadata.toml'}
    for folder in sorted(father_folders):
        if not (folder / 'metadata.toml').is_file():
            metadata_problems.append(f'{folder.relative_to(Path.cwd())}: no metadata.toml')
    for file in file_list:
        if file.name != 'metadata.toml':
            continue
        meta = father_meta_data[file.parent.name]
        meta_path = file.relative_to(Path.cwd())
        for key in ('default_year', 'wiki', 'father_category'):
            if key not in meta:
                metadata_problems.append(f'{meta_path}: "{key}" missing')
        if 'default_year' in meta and not isinstance(meta['default_year'], int):
            metadata_problems.append(f'{meta_path}: default_year must be an integer')
    if metadata_problems:
        raise ValueError(
            'Father metadata problems (take default_year and wiki from the Writings-Database '
            'metadata.toml; see README.md for father_category):\n  ' + '\n  '.join(metadata_problems)
        )

    data_values = []

    # Then loop through all files, load them into an object
    current_file_count = 0
    for file in file_list:
        try:
            if file.name == 'metadata.toml':
                continue

            for i in range(10):
                if current_file_count == int(total_file_count * (0.1 * i)):
                    print(f"{i}0% done ({current_file_count} / {total_file_count})")
            current_file_count += 1

            father_name = file.parent.name
            book_key, location_start, location_end = parse_location(file, canonical_books)

            toml_str = file.read_text(encoding='utf-8')
            toml_obj = rtoml.load(toml_str)

            for c in toml_obj['commentary']:
                source_url = c.get('source_url', '')
                source_title = c.get('source_title', '')

                time = c.get('time', father_meta_data[father_name]['default_year'])

                append_to_author_name = c.get('append_to_author_name', '')

                data_values.append([
                    str(uuid.uuid4()),
                    father_name,
                    file.name,
                    append_to_author_name,
                    time,
                    book_key,
                    location_start,
                    location_end,
                    c['quote'],
                    source_url,
                    source_title,
                    quote_hash(c['quote']),
                ])
        except BaseException as error:
            print("******Error in", file)
            print("Error Reads: ", error)
            raise
    print(f"*Files processed: {current_file_count}")

    formatted_father_meta_data = [
        [
            fn,
            father_meta_data[fn]['default_year'],
            father_meta_data[fn]['wiki'],
            father_meta_data[fn].get('father_category', ''),
            1 if father_meta_data[fn].get('condemned_by_council', False) else 0,
            1 if father_meta_data[fn].get('modern_author', False) else 0,
        ] for fn in father_meta_data
    ]
    summary_data = process_summaries(all_toml, canonical_books)
    print(f"*Summaries processed: {len(summary_data)}")
    # A summary links its sources as #c-<quote_hash>; a link to no commentary means the summary is
    # stale (its source was edited, moved or removed): re-run the verse-summary skill on it.
    known_hashes = {row[11] for row in data_values}
    for row in summary_data:
        for h in sorted(set(re.findall(r'\(#c-([0-9a-f]{16})\)', row[4])) - known_hashes):
            print(f'WARNING {SUMMARY_FOLDER}/{row[3]}: links #c-{h}, which no commentary has (stale summary)')

    return {
        "father_meta_data": formatted_father_meta_data,
        "commentary_data": data_values,
        "summary_data": summary_data,
    }


def to_sqlite(toml_data: Dict, out_path: Path):
    if out_path.is_file():
        os.remove(out_path)

    sqlite_connection = None

    try:
        sqlite_connection = sqlite3.connect(out_path)
        cursor = sqlite_connection.cursor()

        cursor.execute('''CREATE TABLE IF NOT EXISTS "father_meta" (
            "name" VARCHAR,
            "default_year" VARCHAR,
            "wiki_url" VARCHAR,
            "father_category" VARCHAR,
            "condemned_by_council" INTEGER,
            "modern_author" INTEGER
        )
        ;''')
        cursor.execute('''CREATE UNIQUE INDEX idx_father_meta_name ON father_meta (name);''')
        cursor.execute('''CREATE TABLE IF NOT EXISTS "commentary" (
            "id" VARCHAR,
            "father_name" VARCHAR,
            "file_name" VARCHAR,
            "append_to_author_name" VARCHAR,
            "ts" INTEGER,
            "book" VARCHAR,
            "location_start" INTEGER,
            "location_end" INTEGER,
            "txt" TEXT,
            "source_url" VARCHAR,
            "source_title" VARCHAR,
            "quote_hash" VARCHAR
        )
        ;''')
        cursor.execute('''CREATE UNIQUE INDEX idx_commentary_id ON commentary (id);''')
        cursor.execute('''CREATE INDEX idx_commentary_book ON commentary (book);''')
        cursor.execute('''CREATE INDEX idx_commentary_location_start ON commentary (location_start);''')
        cursor.execute('''CREATE INDEX idx_commentary_location_end ON commentary (location_end);''')
        cursor.execute('''CREATE INDEX idx_commentary_book_loc ON commentary (book, location_start, location_end);''')
        cursor.execute('''CREATE INDEX idx_commentary_quote_hash ON commentary (quote_hash);''')
        # AI-generated summaries of the commentaries on a verse: markdown text whose links
        # (#c-<quote_hash>) point at the commentary rows it summarizes. Not patristic text.
        cursor.execute('''CREATE TABLE IF NOT EXISTS "verse_summary" (
            "book" VARCHAR,
            "location_start" INTEGER,
            "location_end" INTEGER,
            "file_name" VARCHAR,
            "txt" TEXT,
            "generated" VARCHAR,
            "model" VARCHAR,
            "input_hash" VARCHAR,
            "input_count" INTEGER,
            "ai_generated" INTEGER DEFAULT 1
        )
        ;''')
        cursor.execute('''CREATE INDEX idx_verse_summary_book_loc ON verse_summary (book, location_start, location_end);''')

        sqlite_insert_query = """INSERT INTO father_meta
                            (name, default_year, wiki_url, father_category, condemned_by_council, modern_author)
                            VALUES (?, ?, ?, ?, ?, ?);"""
        cursor.executemany(sqlite_insert_query, toml_data['father_meta_data'])
        sqlite_insert_query = """INSERT INTO commentary
                            (id, father_name, file_name, append_to_author_name, ts, book, location_start, location_end, txt, source_url, source_title, quote_hash) 
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);"""
        cursor.executemany(sqlite_insert_query, toml_data['commentary_data'])
        print("Total", cursor.rowcount, "Records inserted successfully")
        sqlite_insert_query = """INSERT INTO verse_summary
                            (book, location_start, location_end, file_name, txt, generated, model, input_hash, input_count)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?);"""
        cursor.executemany(sqlite_insert_query, toml_data['summary_data'])
        print("Total", len(toml_data['summary_data']), "summaries inserted successfully")
        sqlite_connection.commit()
        cursor.close()

    except sqlite3.Error as error:
        # Re-raise: a half-built database must fail the release workflow, not be published.
        print("Error:", error)
        raise
    finally:
        if sqlite_connection:
            sqlite_connection.close()


def to_json(toml_data: Dict, out_path: Path):
    final_data = []
    for d in toml_data['commentary_data']:
        final_data.append({
            "id": d[0],
            "father_name": d[1],
            "file_name": d[2],
            "append_to_author_name": d[3],
            "ts": d[4],
            "book": d[5],
            "location_start": d[6],
            "location_end": d[7],
            "txt": d[8],
            "source_url": d[9],
            "source_title": d[10],
            "quote_hash": d[11],
        })
    with out_path.open('w') as f:
        json.dump(final_data, f)


def to_csv(toml_data: Dict, out_path: Path):
    data = toml_data['commentary_data']
    writer = csv.writer(out_path.open('w', encoding='utf-8'))
    writer.writerow(["id", "father_name", "file_name", "append_to_author_name", "ts", "book", "location_start", "location_end", "txt", "source_url",
                     "source_title", "quote_hash"])
    for row in data:
        writer.writerow(row)


def parse_arguments():
    parser = argparse.ArgumentParser(
        prog='CompileData',
        description='Compiles the Commentaries Database into various formats'
    )

    parser.add_argument('output_format', choices=['json', 'csv', 'sqlite', 'dryrun'], default='dryrun')
    parser.add_argument('-o', '--out', type=Path, default=Path('data.out'))
    return parser.parse_args()


def main():
    args = parse_arguments()

    print('Starting to Compile')
    toml_data = process_toml()
    if args.output_format == 'json':
        print("Saving into JSON...")
        to_json(toml_data, args.out)
    elif args.output_format == 'csv':
        print("Saving into CSV...")
        to_csv(toml_data, args.out)
    elif args.output_format == 'sqlite':
        print("Saving into SQLITE...")
        to_sqlite(toml_data, args.out)
    else:  # dryrun
        print("Dryrun finished")


if __name__ == '__main__':
    main()
