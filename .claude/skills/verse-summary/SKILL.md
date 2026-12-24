---
name: verse-summary
description: For one chapter (book + chapter), read every commentary filed on it, propose fixes to misfiled blocks and duplicates for the user to approve, apply the approved ones, then write, verify and publish an AI summary for every verse with enough commentary (Summary/<Book C_V>.toml).
argument-hint: <Book> <chapter>
disable-model-invocation: true
---

**Replaced by `/craft-summaries <Book>` for new work.**

# Verse summaries

Chapter: `$ARGUMENTS`

For each verse of a chapter that has enough commentary, this skill writes a short AI summary of
what the commentaries filed on it say: their readings, applications, and real disagreements,
every claim linked to the commentary it comes from. Along the way it reads every block on the
chapter once, and proposes fixes to blocks filed on the wrong verses and to duplicates, which
the user approves line by line.

Read this file and the project `CLAUDE.md` first. Run commands from the repo root;
`vs.py` means `python3 .claude/skills/verse-summary/scripts/vs.py`. Everything lives in this
folder:

- `scripts/vs.py` (tracked): every deterministic step. `vs.py -h` lists the commands.
- `scripts/notes_workflow.js`, `scripts/review_workflow.js`, `scripts/summary_workflow.js`
  (tracked): the Workflow scripts for step 1 (notes), step 3 (per-proposal review) and step 5
  (write / verify / fix).
- `prompts/` (tracked): the agent prompts (notes, dupes, review, confirm, write, verify).
- `decisions.jsonl` (gitignored, local): the ledger of applied, rejected and edited proposals.
  A proposal in it is never made again on this machine; another checkout would re-review it.
- `declines.jsonl` (gitignored, local): the writers' declines, by unit and input hash.
- `work/` (gitignored): per-chapter runs (`work/<Book>_<ch>/`) and the notes cache
  (`work/notes/<book>/<quote_hash>.json`).

## Rules (approved by the user, 2026-12-18)

- **Curation never runs inside the summary loop.** All notes first, then proposals, then the
  approved fixes in their own commit, then the summaries from the fixed state.
- **Every proposal is decided by its own adversarial reviewer** (the user's rule, 2026-12-18:
  the proposals were too numerous to tick by hand). One reviewer agent per actionable proposal:
  agree, it is applied; drop, it is rejected; edit, a second independent reviewer must confirm
  the edited action and targets, else it is dropped. Flags are informational and get no
  reviewer. Rejections are recorded and never proposed again.
- **Who counts: every folder in the database**, whatever its date or category (Aquinas,
  Reformation & Modern, Canonical Scriptures, condemned figures...). The writer places later or
  condemned voices when it matters. Only `Summary/` itself is never an input.
- **Modern authors are never curated** (the user, 2026-12-19: they chose these authors' verses
  on purpose): no block in `GK Chesterton/`, `CS Lewis/` or `JRR Tolkien/` is moved, copied,
  split, deleted or flagged, and no proposal or flag about one goes to a reviewer or into the
  report. `PROTECTED_FOLDERS` in `vs.py` lists them: `manifest`, `dupes`, `flags` and
  `review-packets` skip them, and `apply` refuses them, even from a manifest written before the
  rule. Their blocks are still commentaries: they get notes and count as summary inputs like any
  other.
- **Threshold** (revised 2026-12-18 after four agents tested it on real chapters). A commentary
  *counts* on a verse when it is filed on it and its notes say it expounds or applies it, and it
  is not Scripture only. Individual blocks count, even by one father (each may take the verse a
  different way); a Catena Aurea or url-less excerpt judged the same passage as a counted primary
  counts once. Near-verbatim copies otherwise count separately: the writer merges them, and may
  decline. **Characters are measured on each block's passage about the verse** (the notes' spans),
  never the whole block, so a homily over 27 verses doesn't make each verse "substantial", and
  refiling a block never moves the line. A verse is eligible with:
  - 3+ counted commentaries, at least one expounding it, with 1,000+ characters about the verse
    between them; or
  - 3,000+ characters expounding the verse (one substantial commentary is enough).

  Constants at the top of `vs.py`. **Hysteresis:** a verse that already has a summary keeps it
  (regenerated when stale) while it has 2+ counted commentaries or 1,000+ characters; below that,
  `publish` deletes it.
- **Ranges:** consecutive eligible verses whose counted commentaries overlap 80%+ (Jaccard;
  Gideon's fleece, all filed on `Judges 6_36-40`; the bronze serpent, Numbers 21:8-9) get one
  range summary of the union, `Summary/Judges 6_36-40.toml`.
- **Declines:** a writer may answer `DECLINE: <reason>` (one reading restated, glosses only, a
  summary nearly as long as its sources). `publish` records it in `declines.jsonl` (local) and
  the unit isn't retried until its commentaries change.
- **Every claim from a block filed on that verse**, linked `[Name](#c-<quote_hash>)`. No outside
  knowledge, even true. Voice matters: a father reporting or refuting a view doesn't hold it.
- **Catena Aurea / url-less duplicates:** propose deleting the secondary only when the dupes agent
  judged it the same passage, the primary contains all of it, and the primary (with a source
  url, not itself url-less) covers all its verses. Otherwise keep it (flag it) and count it once.
- **Misfiled blocks, including old imports: fixed block by block.** The proposal comes from what
  the exposition treats, never the lemma's span (memory: lemma-block-placement).
- **Summary files are overwritten, never appended to** (`CLAUDE.md`). One `[summary]` table each,
  compiled into the `verse_summary` table, not `commentary`. Third parties see it only if they
  query that table.
- **Staleness:** a Summary records `input_hash` (the quote hashes of the commentaries it
  summarizes) and `covering_hash` (of every block filed on its verses). `vs.py stale [Book]`
  (no notes needed) lists summaries whose covering set changed, text included, so an edited or
  removed source, whose `#c-` link would be dead, is caught; `compile_data.py` also warns about
  dead links. Re-running the chapter regenerates only units whose counted inputs changed. A typo
  fix in a source therefore regenerates its summaries (the link must follow the new hash).

## The process

### 0. Snapshot
`vs.py snapshot "<Book>" <ch>`: reads every block (any folder but `Summary/`) whose filed range
touches the chapter, including ranges crossing in from the next or previous chapter, and records
HEAD. Blocks without cached notes go into `work/<run>/chunks/chunk_NN.md` (about 80k chars each).
Note the size it prints: a chapter of 400k chars means about 5 agents.

### 1. Notes
One agent per chunk, in parallel, each given `prompts/notes.md` with `CHUNK`, `OUTFILE`
(`work/<run>/notes_out/chunk_NN.jsonl`), `BOOK`, `CHAPTER`: run
`Workflow({scriptPath: "<repo>/.claude/skills/verse-summary/scripts/notes_workflow.js", args:
[{dir: "<Book>_<ch>", book: "<Book>", chapter: <ch>, chunks: <number of chunks>}]})`. They run `notes-check` themselves; run it again yourself after they finish
(`vs.py notes-check "<Book>" <ch>`): it caches every valid note by quote hash, so a block moved
later, or a quote filed under several verses, is never read twice. Re-launch an agent for any
block still missing.

The notes say, per block: which verses of the book the exposition treats (`expounds` /
`applies`, a gist, a verbatim quote and, when there are 2+ verses, the spans of the text about
each), whose voice it is, whether it should be split, and flags (misattribution, no verse
anchor...). A cached note listing 2+ verses without spans counts as missing: `snapshot` sends it
back to the agents.

### 2. Duplicates
`vs.py dupes "<Book>" <ch>`: pairs each Catena Aurea or url-less block with same-father blocks
that have a url, by content-word overlap with the chapter's KJV words removed (so two works
quoting the same verse don't match). If it finds pairs, one agent with `prompts/dupes.md`
(`PAIRS` = `work/<run>/dupe_pairs.md`, `OUTFILE` = `work/<run>/dupes_out.jsonl`); then
`vs.py dupes-check "<Book>" <ch>` (run it even with no pairs: it records the empty result).

### 3. Proposals: one adversarial reviewer each
`vs.py manifest "<Book>" <ch>` writes `work/<run>/manifest.md`:
- **MOVE**: the verses the block expounds (or, if none, applies) differ from its filename. Gaps
  of up to 2 verses are bridged: a block arguing from 5:2 and 5:4 is one argument on `5_2-4`
  (CLAUDE.md). A larger gap gives copies under each run.
- **COPY**: the block belongs where it is but also expounds other verses: copies go there too
  (CLAUDE.md welcomes the same quote under several verses).
- **SPLIT**: the notes found separate stretches on different verses.
- **DELETE**: a duplicate (exact in one file; one block's text inside another's of the same
  father, in the same file or in a file whose range contains this one's, as an editorial prefix,
  a trailing "..." or a title spelling leaves it; the same block filed again under a containing
  range; or a Catena/url-less excerpt fully contained in
  its primary). One father's overlapping filings where neither range contains the other, or that
  share a long passage (60+ words) without one containing the other, are FLAGs ("duplicate in an
  overlapping filing", "partial duplicate"): trimming them by hand must keep every verse covered
  (the user, 2026-12-19, after six such pairs survived the 1 Samuel run). NEAR-duplicates (75%+ of a
  block's 4-word runs in a longer one of the same father, same or overlapping filing) are FLAGs too,
  never deletes: each names the words only the shorter copy has, which copy can stay, and whether the
  two cite different pages (the user, 2026-12-22, after ten such pairs survived the Romans run, some
  missed, some unread among 577 flags). A delete whose reason
  says "the host's notes don't list ..." needs a `notes-amend` line adding that verse to the host
  (plan's UNCOUNTED can't see it, since the host still counts elsewhere): write it when you apply
  the delete.
- **FLAG**: for the user's eye only (misattributions, blocks about no verse of the book,
  partially duplicate Catena excerpts). Flags get no reviewer, but they must reach the user:
  `vs.py flags "<Book>" <ch>` writes `work/<run>/flags.md` (blocks about no verse of the book and
  other flags that may need a decision in full; catena tags, missing urls and the like only
  counted). Report it in step 6. Its first section, "Perhaps one passage filed twice", is settled
  **after step 4 and before step 5** (from a fresh `snapshot`, `manifest` and `flags`: an approved move
  can take away the copy that was to stay, and a merge changes the hash an approved proposal names;
  later, it makes summaries stale): read both blocks and the source;
  `flags` also writes the pairs, both texts in full, to `work/<run>/dup_review.md`: give them all, notes-only
  ones included, to reviewers with `prompts/dup_review.md` (`PAIRS`, `OUTFILE` = a file of its own per agent, `work/dup_review_<n>.jsonl`),
  about 10 pairs per agent across chapters. Read the whole section, never only its count (all 19 duplicates of the
  Romans run had been flagged). For one passage, merge any wording only one copy has, then delete that copy;
  have a separate agent review the edits; commit. A merged block has a new hash, so it needs new notes. A pair that is
  two passages gets `[-]` in the manifest, then `apply`. `plan` warns while a near pair is undecided. Two translations of one passage share too few words for
  the script: only the notes agents' flags catch them.

A block whose notes name only verses that already hold a copy is a FLAG, not a delete (its other copies are on
other verses, so nothing is filed twice): amend its note if it does treat its filed verse. Packets show every past
ruling on a block, with the reviewer's words, so a new reviewer doesn't undo one unknowingly (Tertullian, Romans 7:17).

Then `vs.py review-packets "<Book>" <ch>` writes one self-contained packet per actionable
proposal (`work/<run>/review/P###.md`: the proposal, the block, its notes, the KJV around the
filed and target ranges, the father's other blocks in the files involved) and `items.json`.
Run the review workflow (the user asked for this orchestration):
`Workflow({scriptPath: "<repo>/.claude/skills/verse-summary/scripts/review_workflow.js", args:
[{dir: "<Book>_<ch>", ids: [...the ids in items.json]}]})`. Per item, an agent with
`prompts/review.md` returns agree / drop / edit (+ action, targets, reason); for an edit, an agent
with `prompts/confirm.md` judges the edited proposal; unconfirmed → dropped. Then
`vs.py tick "<Book>" <ch> <the workflow's output file>` (it reads the output's `result` list for
this chapter): it ticks the manifest (`[x]` / `[-]`), rewrites edited proposals (validating their
targets), and keeps the original signature so the unedited version is never proposed again.

Give the user the manifest's **full absolute path** (as `vs.py manifest` prints it, never a
relative or shortened one) with a digest: applied / dropped / edited counts and the edits.

### 4. Apply and commit the fixes
`vs.py apply "<Book>" <ch>`: applies `[x]` lines (MOVE, COPY, SPLIT, DELETE). It cuts blocks out by text, keeping the other
blocks' bytes, appends to the target (creating it if needed), and re-parses every touched file.
It logs `[x]` and `[-]` in `decisions.jsonl` and writes the touched paths to
`work/<run>/apply_paths.txt`.
- **Never the same passage twice in one file** (the user, 2026-12-19, after two moves into
  `Gregory the Dialogist/Acts 4_19-20` and a split piece into `Irenaeus/Acts 9_20` did it): a
  block whose text (normalized, 120+ chars) is already inside a block of the target file that is
  sourced at least as well (a url; not a Catena Aurea excerpt) and stays there (no other proposal
  of this apply moves, splits or deletes it) is not appended. Otherwise it is appended (no text
  or attribution may be lost) and, if it duplicates a block there, reported as `NEAR-DUPLICATE`:
  re-run `snapshot` and `manifest`, which proposes deleting the redundant one, for its own
  reviewer. `manifest` never proposes deleting a block in favour of a worse-sourced one (that is
  a FLAG), nor one whose host is itself proposed to move, split or be deleted. A move or split
  takes every copy of the block out of its file; a delete removes every copy, except the
  exact-duplicate delete, which keeps one, the best-sourced (it is a separate decision, signed
  `...|extra`). Two reasons to delete the same block in one file are merged into one proposal.
- **A move and a delete both approved on one block** (the user, 2026-12-19, after Acts 23 and 27):
  the delete of a duplicate wins only if its primary is filed on every verse the move (or copy,
  or split) would put the block on; then nothing is lost by deleting. Otherwise the move wins.
  The loser is recorded `superseded` with the reason. Only proposals that run this time count:
  a winner skipped for a dirty folder decides nothing.

After applying it reports `OVERLAP-DUPLICATE` for any touched file whose block is now the same as,
nearly the same as, inside, or contains a same-father block in an overlapping filing (a widened range can make two old blocks
overlap): re-run `snapshot` and `manifest` and review what they propose, before the summaries.

It skips (and reports) any proposal in a father folder with uncommitted changes: another session
may be importing there (fresh-import's rule: never fix files in a folder while a run is going).

Commit only those paths (the ledger is local, not committed):
`git add --pathspec-from-file=<run>/apply_paths.txt && git commit --pathspec-from-file=<run>/apply_paths.txt -m "verse summary <book> <ch>: refile N blocks, delete M duplicates (...)"`.
Read `git diff --cached --stat` first: the index is shared with other sessions.

### 5. Summaries
`vs.py snapshot` again (the notes are cached, so this is free), then `vs.py plan "<Book>" <ch>`.
It first reports `UNCOUNTED` blocks: filed on verses their note names none of (a rejected move,
a copy or split piece onto a verse the notes don't list, an old import), so no summary counts them
where they are filed. They are written with their text and ledger history to
`work/<run>/uncounted.md`: one agent (prompts/notes.md standard) judges each and writes
`work/<run>/amend_out.jsonl` lines `{key, verse, level, gist, quote, spans}` for the filed verses
the block does treat (a verse already in the note only gains spans, unless the line says
`"replace": true`; `"level": "none"` removes a verse a refiled block no longer treats), a
different agent checks them (against the old gist, the new one and the block's text, side by side; a gist says only
what the BLOCK says, never its surroundings in the source), and `vs.py notes-amend "<Book>" <ch>` merges the checked lines into
the cached notes (refusing verses the block isn't filed on) and moves them to `amend_done.jsonl`;
then `plan` again (the user, 2026-12-19, after the 10:22
and 26:9 summaries left out blocks filed on them). A block that treats none of its filed verses
is left to the manifest's move proposal and its reviewer.
It lists the units (verses, or ranges with identical inputs) to write, those current or declined,
verses kept by hysteresis, and Summary files `publish` will delete. It writes one packet per unit
to write (`work/<run>/packets/<unit>.md`: the verse(s), context, each input's note, and its
passage about the verse(s), or whole text, unless the unit has over 80k chars of input).

Write and verify with the summary workflow:
`Workflow({scriptPath: "<repo>/.claude/skills/verse-summary/scripts/summary_workflow.js", args:
[{dir: "<Book>_<ch>", book: "<Book>", chapter: <ch>, batches: [["5_2", "5_3", ...], ...]}]})`,
batches of about 4 units (a unit with 30+ inputs alone or in a pair). Per batch: a writer, a
different verifier, then up to two rounds of fixer + fresh verifier for the units not yet ok. It returns each unit's
final verdict; `vs.py mark-verified` the clean ones (never the others) and fix the rest yourself
or leave them unpublished.
- **Write:** writer agents with `prompts/write.md` (`VERSES`, `PACKETS` =
  `work/<run>/packets`). They run `vs.py check` until it passes. It checks that:
  - every link targets an input of the verse, and the link text names that father;
  - every paragraph has a link;
  - no father outside the inputs is named;
  - every quotation is verbatim in one input or the verse;
  - there is no unanimity wording;
  - the length fits.
- **Verify:** verifier agents with `prompts/verify.md` (a different agent from the writer,
  declines included, `DRAFTS` = `work/<run>/drafts`, `PACKETS`, `BOOK`, `CHAPTER`, `OUTFILE` = `work/<run>/verify_*.jsonl`).
  Each verifier takes the drafts' keys before reading (`vs.py draft-keys`) and ends with `vs.py verdicts`, which adds
  its verdicts to `work/<run>/verdicts.jsonl` (each verifier needs an OUTFILE of its own) and refuses one on a draft that changed meanwhile: don't edit a draft
  while a verifier has it. A fixer revises
  the drafts for each problem and a fresh verifier re-checks them. Then
  `vs.py mark-verified "<Book>" <ch> <unit> ...` for the clean ones: it refuses a draft whose latest recorded
  verdict isn't ok, or that was edited since, by hand too (a word trimmed for length can drop a condition).
  Then read the writers' `work/<run>/gist_problems.jsonl` (may not exist): fix real ones with `notes-amend`
  (`"replace": true`), which prints the old and new gist and the published summaries that may rest on the old one.
  (Tested 2026-12-22 on 24 summaries holding 24 real or planted errors: this prompt and a claim-by-claim ledger both
  caught 22 and missed the same 2, so the simpler one stayed. More verifiers of the same kind add little.)
- **Publish:** `vs.py publish "<Book>" <ch> --model <your model id>`. It writes
  `Summary/<Book unit>.toml` for verified drafts whose draft and inputs are unchanged since
  verification (the text is the summary only: no counts footer, per the user 2026-12-19; the
  count is in `input_count`). It records verified declines, deletes Summary files no
  longer wanted (orphans, or files replaced by a range), and lists every path in
  `work/<run>/publish_paths.txt`.
  Anything unresolved stays unpublished; tell the user.
- Commit those paths the same way: `verse summary <book> <ch>: N summaries`.
- **Revising a current summary** a later review found faults in (same inputs, new text):
  `vs.py plan "<Book>" <ch> --revise <unit> ...` seeds the unit's draft with the published text
  and marks it `revise`. A fixer edits only the faulty sentences (`vs.py check` until OK), a
  different verifier checks the whole draft, then `mark-verified` and `publish` as usual.
- **Re-checking published summaries** (no known fault): `plan --revise` them, then the workflow with
  `verifyOnly: true, run: "<new tag>"` on each args entry: no writer, and only the units a verifier faults are
  edited. `publish` leaves the file alone when the text came through unchanged.

### 6. Report
Tell the user:
- proposals applied, rejected and left;
- the flags digest (`vs.py flags`): its full path, with the blocks about no verse of the book and
  the other flags that may need a decision;
- summaries published;
- verses eligible but not published, and why;
- the verifier's problem count before fixes.

Add a line to `work/RUNS.md` (gitignored) with the chapter, the commits, the token and time
cost, and anything learned. Change this file only for rules the user approved.

## Gotchas
- `git commit --pathspec-from-file` (or `git commit <paths>`) commits the WORKING copy of each
  listed path: a staged removal (`git rm --cached`) of a file that still exists on disk is undone
  if the file is in the list. Commit index-only changes with a plain `git commit`, after reading
  `git diff --cached --stat`.
- The index is shared with other sessions: read `git diff --cached --stat` BEFORE staging. If it
  already lists paths that aren't yours (another session's staged deletion), never use a plain
  `git commit`: commit your own paths with `--pathspec-from-file` and leave theirs staged.
- Never re-serialize TOML: `vs.py apply` cuts and appends text. Never hand-edit a Summary file.
- `snapshot` warns about filenames that aren't KJV verses: report them, don't guess.
- A chapter with a very large verse (John 1:1 has 230 blocks, 640k chars) works the same way:
  the notes are per block, and the packet falls back to notes when inputs exceed 80k chars.
- The notes cache is keyed by quote hash and book. When a block's text changes, it is a new
  block and gets new notes.
