-- App content database, format 1. Written by tools/build_app_db.py, read by HCFCore.
-- The two FTS tables at the bottom are NOT in the published file: the phone creates them (HCFInstall).
PRAGMA user_version = 1;

-- keys: format, data_version, source_commit, published (YYYY-MM-DD)
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL) WITHOUT ROWID;

-- id is Bible order: Old Testament, deuterocanonical, New Testament. key is "1corinthians".
CREATE TABLE book (
  id INTEGER PRIMARY KEY,
  key TEXT NOT NULL UNIQUE,
  name TEXT NOT NULL,
  testament TEXT NOT NULL CHECK (testament IN ('old', 'deutero', 'new')),
  chapter_count INTEGER NOT NULL
);
CREATE TABLE chapter (
  book_id INTEGER NOT NULL REFERENCES book(id),
  chapter INTEGER NOT NULL,
  verse_count INTEGER NOT NULL,
  PRIMARY KEY (book_id, chapter)
) WITHOUT ROWID;
-- alias is lowercase with everything except letters and digits removed: "1cor", "songofsongs"
CREATE TABLE book_alias (alias TEXT PRIMARY KEY, book_id INTEGER NOT NULL REFERENCES book(id)) WITHOUT ROWID;

-- location = chapter * 1000000 + verse. Overrides already applied (Daniel 13 is filed under Daniel).
CREATE TABLE bible_kjv (
  id INTEGER PRIMARY KEY,
  book_id INTEGER NOT NULL REFERENCES book(id),
  location INTEGER NOT NULL,
  text TEXT NOT NULL
);
CREATE UNIQUE INDEX bible_kjv_place ON bible_kjv (book_id, location);

-- ids are assigned in binary (UTF-8 byte) order of name, so ordering by father_id is ordering by name.
CREATE TABLE father (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL UNIQUE,
  default_year INTEGER,
  wiki_url TEXT,
  category TEXT,
  condemned INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE source (id INTEGER PRIMARY KEY, title TEXT NOT NULL, url TEXT);

-- ids are assigned in chapter order: book_id, location_start, year, location_end, father_id, quote_hash.
-- Chapter mode is ORDER BY id.
-- Verse mode is ORDER BY year, location_start, location_end, father_id, quote_hash.
-- year is negative for BC and 9999 for unknown. location_end may have verse 99999 (end of chapter).
CREATE TABLE commentary (
  id INTEGER PRIMARY KEY,
  book_id INTEGER NOT NULL REFERENCES book(id),
  location_start INTEGER NOT NULL,
  location_end INTEGER NOT NULL,
  year INTEGER NOT NULL,
  father_id INTEGER NOT NULL REFERENCES father(id),
  qualifier TEXT,
  text TEXT NOT NULL,
  source_id INTEGER REFERENCES source(id),
  quote_hash TEXT NOT NULL
);
CREATE INDEX commentary_place ON commentary (book_id, location_start, location_end);
CREATE INDEX commentary_hash ON commentary (quote_hash);

-- hidden = 1 when the text cites a quote_hash that no commentary has.
-- Modern authors are left out of this database; where a summary names one, the link is already plain text.
CREATE TABLE verse_summary (
  id INTEGER PRIMARY KEY,
  book_id INTEGER NOT NULL REFERENCES book(id),
  location_start INTEGER NOT NULL,
  location_end INTEGER NOT NULL,
  text TEXT NOT NULL,
  generated TEXT NOT NULL,
  model TEXT NOT NULL,
  hidden INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX verse_summary_place ON verse_summary (book_id, location_start, location_end);

-- Built on the phone after unpacking:
-- CREATE VIRTUAL TABLE commentary_fts USING fts5(text, content='commentary', content_rowid='id', tokenize='unicode61 remove_diacritics 2');
-- INSERT INTO commentary_fts(commentary_fts) VALUES ('rebuild');
-- CREATE VIRTUAL TABLE bible_fts USING fts5(text, content='bible_kjv', content_rowid='id', tokenize='unicode61 remove_diacritics 2');
-- INSERT INTO bible_fts(bible_fts) VALUES ('rebuild');
