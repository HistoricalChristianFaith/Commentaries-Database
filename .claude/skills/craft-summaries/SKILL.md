---
name: craft-summaries
description: For a whole book, check how its commentaries are filed, take out duplicates and write the verse summaries, unattended (.claude/pipeline/run_book.py); then go through the result with the owner.
argument-hint: <Book> [rewrite]
disable-model-invocation: true
---

# Craft summaries

Asked for: `$ARGUMENTS` (a book; with "rewrite", published summaries are written afresh too: add `--rewrite` below).

`.claude/pipeline/run_book.py` does the work and makes the commits; `.claude/pipeline/README.md` explains it. Never push.
Run everything from the repo root.

## 1. Check

- The book's name is in `book_names.json`, spelt so.
- `git status --short` is empty. If not, name the folders with changes and who may be at work there (another session, an import,
  the owner), and stop. The tools apply nothing in a folder with uncommitted changes.
- No other run: `pgrep -fl 'run_book|check_filing|check_duplicates|write_summaries'` finds nothing. If it finds one, say so and stop.

## 2. Show the work, and get a yes

    python3 .claude/pipeline/run_book.py "<Book>" --dry-run [--rewrite]

Tell the owner in a few sentences what will be done, and roughly the cost at list price (their plan pays) and the time. The
estimate is rough, and at a usage limit the run waits for the reset. Go on only after they say yes.

## 3. Start it

With the Bash tool and `run_in_background: true`, so that it outlives the turn and you are told when it ends:

    nohup python3 .claude/pipeline/run_book.py "<Book>" [--rewrite] > .claude/pipeline/runs/book_<Book>.out 2>&1

Say in one line that it runs and that the log is `.claude/pipeline/runs/book_<Book>/log.txt` (spaces in the name become `_`; give the
absolute path). Then end your turn: don't poll. If it stops, or the session closes, the same command goes on from there.

## 4. When it ends

Look at the exit code first. With 2 nothing ran: say why from the end of the `.out` file, and leave `report.md` alone, for it is an
older run's. Otherwise read `report.md` in the folder of the log. Its first lines say whether it is done; if it still says "running", it was cut off: see the end
of the log. Tell the owner in plain words:

1. What changed: filings, duplicates, summaries, and which other books got passages, whose summaries may now be out of date.
2. What waits for their decision. Read each passage first (and its source, where there is one), then give your recommendation
   and the reason, with absolute paths. Group those that are alike.
3. What failed and why, and what you suggest. Usually: clear the cause, then run the same command.

What they want kept as it is, record with the ids in the report, so that it isn't listed again:

    python3 .claude/pipeline/run_book.py "<Book>" --keep <id> <id> ...

Change only what they decide, by the rules in `CLAUDE.md`, with deletions in a commit of their own. Never edit a `Summary/` file by
hand: a verse whose commentaries changed is written again by `write_summaries.py "<Book>" <chapter>`.

## 5. Offer to rebuild their local site's database

If they want it (the new file and the checks stay outside both repos; the site's repo ignores only `data.sqlite` and `data2.sqlite`):

1. Build in a new temporary folder; use the path that `mktemp -d` prints as `<tmp>` (the script compiles the folder it is run in):

       cd /Users/seankooyman/Desktop/Commentaries-Database && python3 compile_data.py sqlite -o <tmp>/data.sqlite

2. Check it against the present `/Users/seankooyman/Desktop/Commentaries-Interface/data.sqlite`: `pragma integrity_check` says ok, every
   table of the present one is there, and the row counts of `commentary`, `father_meta` and `verse_summary` differ by no more than
   this work explains. If not, delete it, say what is wrong and stop.
3. Back up the present one as `/Users/seankooyman/Desktop/Commentaries-Interface/data2.sqlite`. If there is a file of that name already, ask
   before you overwrite it (say its date and size).
4. `mv <tmp>/data.sqlite /Users/seankooyman/Desktop/Commentaries-Interface/data.sqlite`. Say where the backup is.
