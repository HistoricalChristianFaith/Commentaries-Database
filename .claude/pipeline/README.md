# Pipeline tools

Standalone headless tools over the commentaries, meant to be chained later. Each launches its own `claude -p` agents
on the owner's plan. The rules they follow are the project's `CLAUDE.md`.

## check_filing.py: is every commentary filed under the right verses?

    python3 .claude/pipeline/check_filing.py "Colossians" 4 --dry-run     # verses, blocks, job count; launches nothing
    python3 .claude/pipeline/check_filing.py "Colossians" 4 --no-apply    # read and review, change nothing
    python3 .claude/pipeline/check_filing.py "Colossians" 4               # the whole thing (resumes from the above)
    python3 .claude/pipeline/check_filing.py "Colossians" all --jobs 8

1. **Read.** One agent per verse reads every commentary whose range starts at that verse and proposes a fix for each
   that is misfiled: refile (move or add filings), split, or remove. A verse with over 300,000 characters is shared out.
2. **Review.** Once every verse is read, each proposal gets a fresh adversarial reviewer, who approves, edits or denies.
   An edit goes to another fresh reviewer, with the history. After 4 reviews without an answer, it is left for the owner.
3. **Apply.** The script (no agent) applies the approved ones and makes one commit per chapter. It never pushes.

The agents can only read, search and list files. GK Chesterton, CS Lewis and JRR Tolkien are left alone.

It applies nothing if a job failed, the git index has staged changes, or a father folder it would touch has uncommitted
changes (another session). Fix that and run the same command: finished work is kept, unless its packet, prompt or model
changed. A finished chapter is not read again unless blocks came in since, other than from the two checks; to force it, delete its folder in `runs/`.
So that a change of prompt doesn't have every finished chapter read again, add the old signature (in `result.json`) to `STILL_GOOD` in
check_filing.py; then only blocks that came in since are read, under the new prompt.

A removal is applied only if the father has the same passage under another filing; otherwise it is listed for the owner.

Exit codes: 0 done; 1 something failed or was not applied; 2 usage or refusal (e.g. `ANTHROPIC_API_KEY` is set);
3 plan usage limit (run it again after the reset); 130 interrupted.

Written here, none of it tracked:
- `runs/<Book>_<ch>/report.md` (for a person), `result.json` (for an orchestrator), `read_*.json` and `review_*.json`
  (each job's answer), `jobs.jsonl` (tokens, cost, time per call), `journal.json` (only during an apply; a rerun uses it to
  settle an apply that was cut off)
- `decisions.jsonl`: every outcome; reviewers of a later run see the past rulings on their block

## check_duplicates.py: is a passage filed twice where a reader sees both?

    python3 .claude/pipeline/check_duplicates.py "Colossians" 4 --dry-run    # and the other options, as above

A duplicate is one father's same passage (the same words, or another translation of them) twice in one file, or in
filings that overlap (`5_1-3` and `5_2`). The same passage under separate verses is wanted and left alone.

1. **Read.** One agent per father reads those of his blocks in the chapter that share a verse with another of his blocks
   (the others are skipped). Filings that overlap in a chain stay together, in the chapter where the first one starts; over
   300,000 characters they are shared out. For each passage found twice the agent proposes a new arrangement: a copy kept, cut or
   filed anew, or a stretch of the original page in the Writings-Database, which the script then copies out. A copy
   linked to historicalchristian.faith goes before any other, then one with a source title, then the fuller
   one; an untitled copy that stays because it is fuller takes over the title of the one that goes.
2. **Review.** As above. The reviewer gets the blocks as they are and as they would be, the verses that would lose or gain
   the passage, and the runs of six words or more that would be gone.
3. **Apply.** As above, one commit per chapter. An arrangement is refused if it leaves no block, drops a verse its reason
   doesn't name, or leaves or makes a duplicate.

When a re-cut page and a copy it replaces differ in single words (often a scanning error), the reviewer is told and the
report lists them under "Wording to check in the source", with the page's path. The script never corrects the text.

Where nothing settles which copy should stay, the reader leaves them all, and the report lists them for the owner.

Exit codes, resuming, refusals and files are those of check_filing.py; the run folder is `runs/dup_<Book>_<ch>/`, with
a `read_<father>.json` per father. Both tools write to `decisions.jsonl`, told apart by `tool`.

## write_summaries.py: the summary above each verse's commentaries

    python3 .claude/pipeline/write_summaries.py "Colossians" 4 --dry-run       # and the other options, as above
    python3 .claude/pipeline/write_summaries.py "Colossians" 4 --verses 5,7-9  # only these verses
    python3 .claude/pipeline/write_summaries.py "Colossians" all --rewrite     # published ones too, afresh (see below)

It takes the filings as right and proposes no change to them: run the two checks first. A verse gets a summary with 3 or more
commentaries that have 1,000 characters between them, or with 3,000 characters. Verses with exactly the same commentaries
share one. A summary whose commentaries have not changed is left alone; one whose commentaries have is revised, and it is
removed once fewer than 2 commentaries and fewer than 1,000 characters are left. Over 300,000 characters, a verse is
only listed, unless named with `--verses`.

With `--rewrite` a published summary is written anew, as if there were none, and is replaced only by an approved text. Those that
this tool wrote from scratch, for the same commentaries and in the present generation, are skipped, so the command can be repeated.
When the summaries are worth making anew after a change of prompts or steps, raise `GENERATION` in write_summaries.py: `--rewrite` then
replaces what earlier generations wrote. Verses named with `--verses` are written anew in any case. A range whose verses
don't have exactly the same commentaries is split up, all at once or not at all. It takes no summary away: where the new process
finds none worth having, the old one stays and the verse is on the owner's list. `--dry-run --rewrite` counts the work by size.

1. **Divide.** Where several of the summaries to write afresh have commentaries in common, an agent divides the points of these among the
   verses, so that each verse tells its own and names in a sentence a question that is treated at another. The writers and reviewers get
   it as an index ("Who tells what"). It serves this run only and isn't kept. A revision is not divided: the check below compares it
   with its neighbours.
2. **Write.** One agent per summary reads every commentary in full, says which of them speak of the verse, and writes,
   revises or declines. A script checks links, names and quotations, then shows it each quotation where it stands in its
   source, to check what the words mean there.
   There is no opening paragraph that sums up the rest: the paragraphs go by weight, the most important first, and each opens with a bold
   label that states its main view as a sentence, so that the labels alone tell a reader what is there and which paragraphs to read (the script refuses one
   of more than `LABEL_WORDS`, or that names a commentator of its paragraph). A disputed or surprising view opens with "One view:". Summaries of generations 1 and 2 have such a lead, often with views that stand nowhere below, and labels that name a
   topic. A revision keeps both; never cut the lead off, but write them anew with `--rewrite`.
3. **Review.** A fresh adversarial reviewer approves or edits, by exact replacements; an edited text goes to another. With
   13 or more commentaries that count, two must approve the same text, the second reading them in reverse order.
   A summary that a reviewer still faults after 4 edits is left for the owner. A decline is reviewed too.
   The prompts hold a summary to the usual length for the number of commentaries, or a quarter more for a view worth it; the script
   refuses none for its length, but the report points out one more than half again above it (`LONG`).
4. **Check the chapter.** Now the approved summaries are read together, beside those already published on its other verses (which are
   not changed). Four kinds of checker, a prompt each (`prompts/sum_check_*.md`): `repeats`, the same point told at several verses;
   `sources`, each commentary against every sentence of the chapter about it; `lost`, a view worth having that no verse tells; `alone`,
   what a reader of this one verse can't follow. An editor gets the findings on neighbouring verses together, and mends or rejects each;
   what was only unclear may be reworded or cut, but gains no claim (the script counts the words). A fresh reviewer judges the edits, and
   edited ones go to another. Then what changed is checked again: two rounds of edits at most. If the script refuses an editor's answer three
   times, it uses what is sound in the last one: findings that touch the same paragraph stand or fall together, since one edit may rest on
   another. What was left out, and edits that no reviewer approved, go to another editor in the second round; if that fails too, the
   summaries stay as they were there, and the report says why ("not applied"). What is still open is in the report, and what is more than minor in the book's list for the owner; it
   doesn't stop the publishing. Of a finding marked "misleads" that the editor rejects, the reviewer judges too. To look for another kind of fault, add a checker: a prompt, its name in `CHECKS`, its answer in
   `CHECK_SCHEMAS`, and what it is shown in `Check.jobs` and `Check.look`.
5. **Publish.** Once every summary of the run is settled, the script writes `Summary/<Book C_V>.toml` and makes one commit per
   chapter. A verse whose commentaries changed meanwhile is skipped and reported.

The run folder is `runs/sum_<Book>_<ch>/`: `unit_<verse>.json` (`published_<verse>.json` once it is published) has each step's answer (`unit_divide_*` and `unit_check_*`
those for the whole chapter), `draft_<verse>.md` the text as it stands (with `--no-apply`, read it there). Outcomes go to `decisions.jsonl`; a decline there is not asked again until the commentaries change.
A published summary is never declined while the rule above keeps it. `--import-declines <file>` adds the old skill's declines to
`decisions.jsonl` once (repeating it does no harm).

## run_book.py: all three over a whole book

    python3 .claude/pipeline/run_book.py "Acts" --dry-run --rewrite    # the work and a rough cost; launches nothing
    python3 .claude/pipeline/run_book.py "Acts" --rewrite              # check_filing, check_duplicates, write_summaries

In a Claude session, `/craft-summaries Acts` does this and goes through the result with you. `--rewrite` goes to write_summaries;
`--jobs` and `--model` go to all. Filing moves commentaries between chapters, so a tool starts only when the one before has finished
every chapter. If what the two checks changed gives them work again (a passage filed anew beside one not yet compared with it), they
run again, up to twice, before the summaries. The same command resumes after a stop: the tools skip what is finished.

- **Usage limit:** it waits until just after the reset that the limit's message names, or tries every 30 minutes if it can't read
  one, and gives up after 8 days. A time without a date is the 5-hour limit's: if that is over 5 hours ahead, it has passed.
- **A failure:** the tool is run once more; if it fails again, the run stops before the next tool. What waits for the owner
  never stops it. A commentary that somebody changed while it was judged counts as a failure of its chapter.
- **Another run in a chapter:** it tries again every minute, for an hour.
- **Stopping it:** Ctrl-C or `kill` (not `kill -9`): it stops the tool, which stops its agents. It keeps a Mac from idle sleep, but
  not from sleep with the lid closed. One run per book at a time. Agents of a tool that was killed are ended before it goes on.

`runs/book_<Book>/` has `log.txt` (the tools' output too), and at the end `report.md` and `result.json`: the status, each tool's
counts, commits and cost, what failed, one list of all that waits for the owner, and the passages filed into other books.
The counts run from the first start of a run, through its stops. It says done only if a second run would find nothing to do.

An item leaves the owner's list once its commentary is changed or gone, or with `run_book.py "Acts" --keep <id> ...` (the ids are in
the report), for what is to stay as it is; that goes into `kept.json` there, and the item comes back if its text or the proposal changes.

Exit codes: 0 done; 1 stopped, or something failed; 2 usage.

## common.py

What the tools share: KJV lookup and verse ranges, block reading/cutting/appending, the `claude -p` runner, and the frame
of a tool (`Chapter`, `Apply`, `main`): saved jobs, the review loop, report, ledger, commit, crash recovery, command line.

## Tests

    python3 .claude/pipeline/tests/test_check_filing.py            # all, in parallel
    python3 .claude/pipeline/tests/test_check_filing.py split      # those with "split" in the name
    python3 .claude/pipeline/tests/test_check_duplicates.py
    python3 .claude/pipeline/tests/test_write_summaries.py
    python3 .claude/pipeline/tests/test_run_book.py

They use throwaway repos and a fake `claude`.
