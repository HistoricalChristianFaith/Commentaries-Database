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
- No other run of this book. This lists what runs, each with its whole book name after the script's name (1 John is not John):

      pgrep -fl '^[^ ]*[Pp]ython[^ ]* ([^ ]*/)?(run_book|check_filing|check_duplicates|write_summaries)\.py'

  If this book is there, say so and stop. Other books may run beside it, in this same checkout (not a worktree: it would lack `runs/`
  and `decisions.jsonl`); they take turns to commit. Note the tool each is at. If only `run_book.py` is listed for a book, it is
  between tools or waits for the usage limit: `grep '^== ' .claude/pipeline/runs/book_<Book>/log.txt | tail -1` says which (spaces in
  the name as `_`).
- `git --no-optional-locks status --short -uall` is empty (a plain `git status` can make another run's commit fail). While another book runs,
  it may show a commit being made: look again after some seconds. If changes stay:
  - A `.claude/pipeline/runs/*/journal.json` lists them: a run was cut off while it applied them. Don't clean up by hand. If it is this
    book's, go on to step 2: the run settles it. If it is another book's, say that that book's command settles it, and stop. (Should
    `run_book.py` stop there at "staged changes", run the journal's own tool on that chapter first: folder `sum_...` is write_summaries,
    `dup_...` check_duplicates, no prefix check_filing; with `--rewrite` for write_summaries if the run had it.)
  - For any that no journal lists, name the folders and who may be at work there (another session, an import, the owner). If any
    is staged, stop: no run can commit then. Otherwise, unless the first point says stop, the owner decides: ask in step 2 whether
    to start now or wait until they are committed. The tools refuse only where they need to change a folder with uncommitted
    changes, or to summarise verses with uncommitted commentaries; but a run that meets this stops partway and needs its command
    once more after the commit. Advise to wait if files of this book, or any in `Summary/`, are among them.

## 2. Show the work, and get a yes

    python3 .claude/pipeline/run_book.py "<Book>" --dry-run [--rewrite]

Tell the owner in a few sentences what will be done, and roughly the cost at list price (their plan pays) and the time. The
estimate is rough, and at a usage limit the run waits for the reset. Go on only after they say yes.

If other books are being run, name them and the tool each is at. All share the usage limit and the computer (6 agents each; `--jobs N` in
step 3 for fewer), so advise against more than two at once. check_filing also files some passages into other books. A book still at
check_filing takes them in as it goes on; one past that may end with "there is work again" and need its command once more. Nothing is lost,
and waiting until it has ended doesn't save that work: its summaries are then out of date instead. Say which case it is.

## 3. Start it

With the Bash tool and `run_in_background: true`, so that it outlives the turn and you are told when it ends:

    nohup python3 .claude/pipeline/run_book.py "<Book>" [--rewrite] > ".claude/pipeline/runs/book_<Book>.out" 2>&1

Say in one line that it runs and that the log is `.claude/pipeline/runs/book_<Book>/log.txt` (spaces in the name become `_`; give the
absolute path). Then end your turn: don't poll. If it stops, or the session closes, the same command goes on from there.

## 4. When it ends

Look at the exit code first. With 2 nothing ran: say why from the end of the `.out` file, and leave `report.md` alone, for it is an
older run's. Otherwise read `report.md` in the folder of the log. Its first lines say whether it is done; if it still says "running", it was cut off: see the end
of the log. Tell the owner in plain words:

1. What changed: filings, duplicates, summaries, and which other books got passages, whose summaries may now be out of date.
2. What waits for their decision. Read each passage first (and its source, where there is one), then give your recommendation
   and the reason, with absolute paths. Group those that are alike.
3. What failed and why, and what you suggest. Usually: clear the cause, then run the same command. "There is work again" or "NOT
   PUBLISHED, changed while this ran" often comes from another book's check_filing: the same command settles it, best once that book is
   past check_filing. "Changed by someone else while it was being judged" does not come from another book's run: find out who it was.

What they want kept as it is, record with the ids in the report, so that it isn't listed again:

    python3 .claude/pipeline/run_book.py "<Book>" --keep <id> <id> ...

Other sessions may be at work in this checkout, so repeat the checks of step 1 before you change a commentary. If a folder you
will touch has uncommitted changes, or anything is staged, or another book is at check_filing or check_duplicates, or the change
touches a book that is being run, change nothing yet: tell the owner what is still to do and what it waits for. Uncommitted
changes in other folders don't matter here. Beside a book at write_summaries, or waiting for the usage limit, you may go on. Leave
nothing uncommitted: delete and rename with plain `rm` and `mv`, then stage and commit in one command, only your own files:

    git add -- <files>; git commit -m "<message>" -- <files>

If it fails at `index.lock`, another commit was being made: repeat it until the commit is there ("did not match any files" from `git add`
does no harm then), and don't remove the lock. If it still fails after a minute, tell the owner: a git that crashed may have left the
lock. What stays staged stops every run.

Change only what they decide, by the rules in `CLAUDE.md`, with deletions in a commit of their own. Never edit a `Summary/` file by
hand: a verse whose commentaries changed is written again by `write_summaries.py "<Book>" <chapter>`.

## 5. Offer to rebuild their local site's database

If they want it (the new file and the checks stay outside both repos; the site's repo ignores only `data.sqlite` and `data2.sqlite`):

1. Build from the last commit, so that no half-made change gets in; use the path that `mktemp -d` prints as `<tmp>` (the
   script compiles the folder it is run in):

       mkdir <tmp>/src && git -C /Users/seankooyman/Desktop/Commentaries-Database archive HEAD | tar -x -C <tmp>/src
       cd <tmp>/src && python3 compile_data.py sqlite -o <tmp>/data.sqlite

   If a book is being run, say that some of its summaries may be out of date in this build.

2. Check it against the present `/Users/seankooyman/Desktop/Commentaries-Interface/data.sqlite`: `pragma integrity_check` says ok, every
   table of the present one is there, and the row counts of `commentary`, `father_meta` and `verse_summary` differ by no more than
   this work, and what else was committed since that one was built (`git log`), explains. If not, delete it, say what is wrong and stop.
3. Back up the present one as `/Users/seankooyman/Desktop/Commentaries-Interface/data2.sqlite`. If there is a file of that name already, ask
   before you overwrite it (say its date and size).
4. `mv <tmp>/data.sqlite /Users/seankooyman/Desktop/Commentaries-Interface/data.sqlite`. Say where the backup is.
