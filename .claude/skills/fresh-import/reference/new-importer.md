# A new importer: other fathers, other layouts

Read this in Phase 0 when no existing importer fits the work: another father with no importer,
or a source layout none of the importers' `load_work` handles. (Another work of a father who
already has an importer, in a layout it handles, is just a new `WORKS` entry: see
`reference/works-keys.md`. An importer built for one work often names it in its prompt (the
work's outline, the other works to leave alone): read the new entry's whole `--dry-run` prompt
and move such wording into `WORKS` keys.) For a selective work read `reference/selective.md` as well.

## Other fathers

`process_jerome_commentary.py` hard-codes `FATHER = "Jerome"` and assumes the `<h2>` layout in
SKILL.md §1. For another father or work, copy the closest existing importer (*Models by layout*
below) to `scripts/process_<father>[_<work>]_commentary.py`, change `FATHER`, the units/logs
folder prefix, the prompt wording, `WORKS` and the docstring (its `Layout:` line describes the
source you copied from: write your own), and keep the two-prompt flow and `--check`. The
audit and `import_checks.py` load every `process_*_commentary.py` and use the one whose `WORKS`
has the work key, so a key must not be in two importers (Ambrosiaster's are `AmbGal` etc.,
because Jerome's importer has `Galatians`). Number keys with two digits when a work has ten or more (`HilTrin01`): the range argument
(`HilTrin01-HilTrin12`) is expanded over the keys sorted as strings. Keep the copy's paths relative to the skill folder,
so it works on any checkout. Adding a work to an existing importer (a `"kind"` can pick
work-specific prompt wording): compare an earlier work's parsed bodies and `--dry-run` prompt
before and after any change to shared code.

**source_url:** `source_url_for()` must reproduce the old blocks' url exactly. A work in a
subfolder keeps `%2F` between segments (Jerome's `source_url_for`, and the Jovinian copy's, give `%252F`); a father
folder with spaces is double-encoded too (`Cyril%2520of%2520Alexandria`, as
`process_cyril_commentary.py` does). Compare the result with the old blocks' url before deleting.

**`load_work`:** a different source layout is handled in the copy's `load_work`, which returns
one section per lemma or unit: `heading` (its verse label or unit name, an audit hint), `html`
(the raw text the agent sees, labels and notes included as hints) and `body` (the text that is
imported and checked). Then pieces, prompts, `--check`, the audit and `import_checks.py` all
work unchanged. Optional section fields the audit also reads: `book_name` (the part's book in a
work filed under several books; `own_chapters` narrows its own files to some chapters),
`selective` with `chapter` 0 (a selective part: no coverage or START, its blocks count as
cross-references), `cont` (a homily's later unit: no START), `book_no` (the own chapter, with WORKS
`own_chapter`), `guess_book`/`seq` (`own_books`), `hint_lemma`/`lemma_cvs` (an edition's verse text
and its KJV verses: START, PLACEMENT? and LEMMA VERSES UNFILED come from them), `parent` (the
chapter a paragraph belongs to, for `continuity`).

### Prompt 2 and the per-piece checks

Only some importers run the per-piece checks and the targeted prompt 2 (`piece_review.py`,
SKILL.md §2): `grep -l check_piece scripts/process_*_commentary.py` lists them (Jerome's and its descendants, mostly
verse-by-verse works); copy one of those when you can. Every other importer still sends
the old generic prompt 2, "Double check, was this fully imported properly?": no check records in
its logs, no BASE needed before the pilot, and no abort on HARD problems; review its batches with
the audit and the log digest (SKILL.md §5). To adopt `piece_review.py` in a copy:
`import piece_review` (it needs module-level `FATHER`, `PROJECT_DIR` and a work key the audit
finds); copy `check_piece()`, the new `process_unit`, `log_record(**extra)`, and the `--base` /
`--legacy-prompt2` / `--dry-run` parts of `main()` from Jerome's importer. Selective and homily
works need a different wording for the targeted review's cross-reference step ("verse of another
book" doesn't fit): pass it through `build_prompt2`. A new audit problem code must also be added
to `PROBLEM_CLASSES` in `piece_review.py` (an unknown code counts as SOFT, so it never aborts a
run). Audit hooks for it: `$AUDIT_SCOPE_JSON` (the audit dumps its scope there) and
`$FRESH_IMPORT_SPLIT_CHARS` (the importer's `--split-chars`, so piece names match).

**Prompt hygiene** (copy it from Jerome's prompt 1, TOOLS paragraph): the piece agents read the
piece with the Read tool (`cat` output is cut off at 25-30k chars), write with Write/Edit or a
QUOTED heredoc (`<<'EOF'`; an unquoted one expands `$` and backticks), and leave `SKILL.md` and
`RUNS.md` alone.

## Models by layout

One row per layout FAMILY, naming the importers to copy (`process_…_commentary.py` in `scripts/`,
gitignored; `RUNS.md`, if this checkout has one, tells each run's story). The variants within a
family are not listed here: importers' docstrings have a `Layout:` line, `<what the source looks
like> -> <the keys and hooks that handle it>`, some ending in `[family: <a related layout; where
they differ, the text before the arrow holds>; compare <a related importer>]`. Search those for
your source's features (several words; `speaker` alone misses the dialogues labelled "A."/"C.")
before choosing:

    grep '^Layout: ' .claude/skills/fresh-import/scripts/process_*.py | grep -iE '<margin|letter|…>'

An importer without the line (`grep -L '^Layout: '`) can still have a layout of its own: read its
docstring. Read the chosen importer (its docstring, its `WORKS` entries' comments and
`load_work`) before copying it.

**Verse-by-verse commentaries, imported in full**

| Layout | Importers to copy |
|---|---|
| Verse sections under `<h2>`, Hebrew lemma then `LXX:` (or one lemma) | `jerome` (the original), `cyril_alexandria_prophets` |
| Bold verse labels inside chapters | `berengaudus` |
| Verse labels at paragraph starts (`7:36-50. <i>…</i>`, `Ver. 1. "…"`, `[1:3a]`, superscript digits) | `cyril`, `ambrosiaster`; ANF/NPNF "Ver. N.": `dionysius_alexandria_ecclesiastes`, `john_chrysostom_galatians`; half-verses: `john_chrysostom_job`; superscripts: `theodoret_cyrus_isaiah` |
| One page and url holding commentaries on several books | `theodoret_cyrus_jeremiah`, `theodoret_cyrus_twelve` (a key per book, `block_is_mine`) |
| Bare verse numbers mid-sentence | `theodoret` (`label_sections`) |
| Numbered propositions, no verse labels | `augustine_romans` (`intro_lemmas`) |
| No verse labels: numbered paragraphs, each one's verse GUESSED as an audit hint | `ambrose_luke` (`guessed`, `nonverse`); NPNF: `augustine_sermon_mount`; a hand-made hint table: `ephrem_syrian_genesis` |
| A compiler's roman chapters with the editors' Vulgate "(Verse 3.)" labels | `ambrose_song` |
| One file, a `<h2>` per Tome or Discourse, no labels | `theodoret_daniel` (`own_books`); every lemma an italic paragraph: `andreas_caesarea` |
| The editor's numbered, titled `<h2>` sections, one file per book | `origen_alexandria_matthew`, `origen_alexandria_john` |
| Lectures: the edition's verse lines, then a numbered exposition | `thomas_aquinas_jeremiah` (aquinas.cc's Isaiah and Romans share it) |

**Psalms**

| Layout | Importers to copy |
|---|---|
| One file per psalm | `augustine_psalms` |
| Several psalms, or all 150, in ONE file | `ambrose_psalms` (`own_chapter`); a key per psalm: `john_chrysostom_psalms`; Septuagint verse labels: `theodoret_cyrus_psalms` |
| ONE psalm in sermons, each a fixed run of verses | `ambrose_ps118` |
| Homilies on the psalms, one file per homily | `jerome_psalms`, `basil_psalms`; the `<h1>` naming the LXX psalm: `origen_alexandria_psalms` |

**Homilies and treatises imported in full, or in parts**

| Layout | Importers to copy |
|---|---|
| Homily series, one file per sermon, no lemmas | `augustine` (Tractates, `homily`), `basil_hexaemeron` |
| NPNF homily series on a book, one file per homily, a lemma line, a closing exhortation | `john_chrysostom_john` (the exhortation selective, `MORAL_FROM`); no labels: `john_chrysostom_acts`; section numbers: `john_chrysostom_matthew`; an Argument: `john_chrysostom_hebrews`, `john_chrysostom_ephesians`; an appendix: `augustine_hippo_first_john_homilies` |
| One file per homily, lemmas in CAPITALS, numbered sections | `origen` |
| Homily series in ONE file | `ambrose_hexameron`; a key per homily: `john_chrysostom_genesis`; selective: `john_chrysostom_repentance`, `john_chrysostom_incomprehensible` |
| A treatise expounding a passage in order, titled per chapter | `ambrose_hexameron` (`"kind": "chapters"`, `books`, `para_dot`) |
| A treatise whose parts need different treatment | `ambrose_hexameron` (`parts`; split a part spanning two books into one per book, or a piece crosses the book heading) |
| One headingless homily, in full | `pseudo_basil` (also a folder other than the Writings-Database's) |
| One homily or treatise, part full and part selective | `eusebius_cappadocia` (the opening selective), `severian_gabala_creation` (the exhortation), `clement_alexandria` (an introduction as one block, the exhortation selective), `origen_alexandria_prayer` (`full` chapters) |
| A sermon collection, one Pearse file each, some full and some selective | `asterius` |

**Selective works**

| Layout | Importers to copy |
|---|---|
| Chapters under `<h2>` | `cassian` (the original); NPNF: `augustine_spirit_letter`, `augustine_city_of_god` (a file per Book), `athanasius_alexandria_flight` (`N. <i>Title.</i>`), `gregory_nyssa_eunomius` (`§N.`); Pearse: `optatus_milevis_donatists`; FOTC: `ambrose_milan_incarnation` |
| ANF `<h2>Chapter IV.—Title.</h2>` chapters | `theophilus_antioch`, `epistle_barnabas`; a file per Book: `clement_alexandria_instructor`, `origen_alexandria_celsus`, `tertullian_marcion`; numbered paragraphs: `origen_alexandria_principiis`; editors' end notes: `lactantius_institutes` |
| One file per book, NPNF section numbers | `augustine_trinity`, `salvian`; numbers skipped or repeated: `ambrose_milan_spirit`; no headings: `hilary_poitiers_trinity`; chapters with a synopsis: `ambrose_milan_faith`; chapters starting inside a section: `athanasius_arians` |
| A polemic quoting the opponent, or a work quoting other authors, at length | `jerome_jovinian`; the opponent's chapter first: `augustine_faustus`; his paragraphs flagged: `cyril_alexandria_five_tomes`; quoted documents marked NOT to import: `athanasius_alexandria_decretis`, `eusebius_caesarea_preparation` |
| A dialogue or debate | speakers labelled: `jerome_pelagians`, `cyril_alexandria_christ_one`; a closing florilegium: `theodoret_cyrus_eranistes`; the opponent's speeches flagged foreign: `augustine_hippo_fortunatus`, `archelaus_carrhae`; rubrics only: `timothy`; discourses as `<h2>`: `methodius_olympus`; notes in a separate file: `macarius` |
| Pearse books: bold section numbers, or roman chapters with a transcriber's marks | `eusebius_theophania`; `didascalia` |
| A chronicle with only the print's page marks | `agapius` (titled by page) |
| Bold chapter headings and a printed apparatus to drop | `eusebius` |
| Questions and answers | `basil` |
| A question of the Summa | add it to `QUESTIONS` in `thomas_aquinas_summa_questions` (never an Objection alone) |
| One treatise, no headings, chapters opening "N. " | `hippolytus`; a Pearse page with run-in chapters: `irenaeus_demonstration` |
| One treatise with bold or bracketed inline numbers | bold: `pseudo_jerome`; `[VII.1]`: `methodius_olympus` (`MethCibis`) |
| One NPNF/ANF homily or short treatise, `<h1>` only, "N. " sections, footnotes | another of Augustine's or Cyprian's: a key in `augustine_hippo_treatises` or `cyprian_treatises`; else `ephrem_syrian_our_lord`; roman numerals: `clement_alexandria_prophetic`; several alike: `john_chrysostom_statues` |
| One headingless homily, titled plainly | `chrysostom`, `severian`; long and raw, cut at fixed paragraphs: `philoxenus_mabbug_discourses`; section numbers only: `ambrose_hexameron` (`single`) |
| A commentary's own Preface | `gregory_dialogist_moralia` (WHOLE under the book's 1_1, rule 5) |
| A bilingual file, only the English kept | `bonaventure_hexaemeron` |
| Homilies in ONE file, long chapters cut into parts, or numbers restarting per homily | `theodore_mopsuestia_sacraments`, `ambrose_milan_sacraments`; `macarius_egypt` |
| Hymns | NPNF cycles, stanzas with refrains or unnumbered paragraphs: `ephrem_syrian_hymns`; McCollum's numbered stanzas: `ephrem` |
| Lectures or sermons, one file each, section numbers | `cyril_jerusalem`, `augustine_lessons` (parallel chains), `augustine_sermons_muldowney` (FOTC) |
| Letters, one file per letter | `athanasius`; many short ones packed: `basil_letters`; a chosen subset: `cyprian_letters`; question sections: `leo_letters` |
| Letters, many in ONE file | `ambrose_letters`; an `<h2>` each: `gregory_dialogist_register` (per Book), `augustine_hippo_letters`; italic headings: `theodoret_cyrus_letters`; an `<h3>` each: `isidore_pelusium` |
| A corpus of treatises and letters, one Pearse file each, headings as plain paragraphs | `pseudo_dionysius_areopagite` |
| An anthology with compilers' remarks between the extracts | `origen_alexandria_philocalia`, `methodius_olympus_resurrection` |
| Several works in one file sharing one url | `aphrahat` (`block_is_mine`) |
| A glossary with no verses, a curated selection | `jerome_names` (`locate_block`) |
| A few short fragments preserved by later authors | no importer, `WORKS` entry or pilot: *Fragments* below |

**Rules that go with some of these**
- **Fragments** (councils, catenae, chronicles; one file or several): you place them by hand in a
  `scripts/hand_<father>_fragments.py` table cutting each block verbatim by opening and closing
  words (`--write`, `--check`, prints what it leaves out); copy `hand_peter_alexandria_fragments.py`.
  Tag each block `append_to_author_name` " (as quoted by X, AD N)"; file a fragment given in two
  translations once, from the fuller text.
- **A work, or one letter, condemned by a council:** ask the user, then tag every block of it by
  `append_to_author_name` (`theodoret_cyrus_counter_statements`; some letters only: `CONDEMNED` in
  `theodoret_cyrus_letters`).
- **Someone else's words in the source** (an opponent, a correspondent, a council, another
  author): keep them out of the body, or flag their sections so `chapter_title` refuses a block of
  them alone, and say in the prompt that such a block is never filed. Quoted inline in the
  father's own paragraphs, they stay in the body, wrapped in tags in the pieces, and `--check`
  refuses a block mostly inside them (`athanasius_alexandria_dionysius`).
- **Biblical episodes retold as examples** (an ethical treatise): a prompt paragraph saying when
  an example counts: the father judges the act, explains it or reads it as a figure
  (`ambrose_milan_duties`).
- **A homily series whose closing exhortations are selective** needs a fixed opening sentence for
  each: have read-only agents find them in Phase 1 (`john_chrysostom_john`, `MORAL_FROM`).
- **A scholastic article:** a whole article may go under its one passage, never an Objection
  alone (the user's choice). Agents skip a reply to an objection that quotes the verse without
  naming it unless the prompt tells them to file it.
- **Guessed headings:** prompt 2's LEMMA and OUTSIDE HEADING legends must say they are guesses.
- **One homily by ANOTHER father in the file** needs a thin second importer (the audit takes one
  `FATHER` each; its STRAY lines for the other folder are expected):
  `severian_gabala_repentance`.
- **Parallel chains of one key** need a units folder and log stamp per process
  (`augustine_lessons`; SKILL.md §2, *Gotchas*).

## Making the body match what the agents write

- Editorial matter (translator's introductions, provenance notes, rubrics, colophons, page marks,
  margin references, the editors' apparatus) goes in `strip` or in `load_work`'s paragraph drops;
  make each rule refuse to run if it matches nothing, and list every source paragraph absent from
  the bodies to confirm nothing else was lost. The translator's bracketed supplements stay.
- A removed mark leaves a space the agents rightly don't copy (after an opening quote or a
  paragraph start, before closing punctuation, a dash or " )", after a hyphen), or glues words
  (`Christ.<sup>39</sup>And`). Replace each removed mark with a placeholder and settle the spacing
  (`make_body`/`_settle` in `process_eusebius_commentary.py`; `MARK_BEFORE_PAREN_RE`,
  `MARK_AFTER_OPEN_QUOTE_RE`, `GLUED_REF_RE` in later importers). Strip unlinked `<sup>` marks
  case-insensitively; mend broken markup (`<sup> </sup>`, an unclosed `<i>`) with `FIXUPS` or in
  the source. An empty `<sup> </sup>` between two words stands for a space, even across italics
  (`mixed</i><sup> </sup><i>in`).
- Italics printed with inner spaces (`says Paul, <i> that I … myself </i>. And`) leave a space
  before the punctuation once the tags are stripped, which the agents rightly don't copy: move the
  spaces outside the tags in `load_work`, for the pieces and the body alike (Ambrose's
  `italic_spaces`), and refuse if a space before punctuation is left. Likewise a transcription that
  sets a space before each note marker (`say <sup>1</sup>?`), or between a marker and the next
  punctuation (`created"<sup>10</sup> ),`): drop the space with the marker (also when it sits inside the italics: `admonition </i><sup>…</sup>,`), or the body reads "say ?"; a marker with no space after it then glues two words, so check both sides. The body is often still html-escaped at that point: a marker before `&quot;` needs the same rule as one before `"`.
- Editorial matter the agent should see (chapter titles and summaries, rubrics, speaker labels, an
  edition's verse text, the edition's own numbers) is cut from the body and shown in an `<h2>`/`<h3>`
  or a `<sup>` hint marked NOT to import, or every block crossing it fails the check. Chapter
  summaries and titles especially (leaving them in the body, excluded only by the notes, as for
  Theodore's synopses, works but relies on the agents): Irregular ones (split italic runs,
  no italics, a last word outside the italics, running into italic text) each need handling: list
  the chapters whose opening doesn't fit the pattern, and make `load_work` refuse a chapter with no
  summary.
- Make `load_work` refuse every departure from the layout it expects: section and paragraph
  numbers running 1..n (with an explicit list of the print's own skips and repeats), the counts of
  rubrics, labels, lemmas and note markers, each `strip`/drop rule matching (survey label forms
  case-insensitively, abbreviations included: "Chap. viii. ver. 12.", "Ch. xvi. ver. 1.", and
  refuse a paragraph still opening with one). A misprint, a lost
  heading or a chapter starting inside a section then surfaces before the pilot, not at `--check`.
  Section and paragraph numbers are dropped from the body; the agent sees them only as a heading
  or hint label. Bare numbers
  mid-sentence: cut only at a number continuing the chapter's sequence (prev < v <= prev+5) and
  standing after a sentence or clause end, after surveying each chapter for misprints and numbers
  glued to the word before.
- Pearse transcriptions put spaces before punctuation, inside quotes and around dashes ("of God ;",
  "eyes ' as", "Galilee, --a", "above,— do"), which agents close up: let `_norm` close them up too, and normalise the source as one joined
  text, or a quote mark at a section boundary fails the verbatim check.
- Check NFC handling in the copy's `_norm` (`reference/source-proofreading.md`, *Greek*).

## Pieces

- Pack consecutive units greedily up to the cap (an even split leaves stray tiny pieces); a unit
  over the cap stands alone (very large chapters have imported fine). Use a cap of ~25k where most
  of the text is imported into several files. Truncate very long editors' notes in the hints.
- Where one exposition (a long quotation, a page-crossing argument) may run across units, cut
  pieces only at fixed joints (a `CUT_BEFORE` / `keep_together` list) and check the candidate
  spans against the piece list before the pilot. Carry such a cut on the sections themselves: `import_checks.py`
  and the audit call `make_units` without the work, so a WORKS-only cut moves their piece names.
- An `<h2>` of ours that the piece shows the agent (a day, a part) makes `import_checks.py pieces`
  report the pieces as not reassembling: strip it to verify.
- Give a copy `--only` / `--start-after` / `--through` piece selection if it lacks it (the
  Athanasius Discourses importer has it), so pilot pieces can be run alone.

## BASE

- No old blocks, and `--check` on every key of a multi-key work: SKILL.md Phase 2 and Phase 5.
- An importer that finds BASE by commit message can find an earlier work's deletion commit with
  the same words (two Psalms works): pass `--base`.

## The audit with a new layout

- The audit's lemma detector knows Jerome's layouts (a Hebrew lemma then an LXX one, introduced
  by "LXX:" or by a phrase, in parentheses, with inline alternatives, or with a half-verse first
  paragraph), a formula before the lemma (`intro_lemmas`, `lemma_formula`) and bold lemma
  paragraphs (`bold_lemmas`). For a new layout, confirm that it finds every lemma before trusting
  LEMMA CUT, and extend it if needed; then make sure the earlier works' results don't change,
  except for improvements.
- The audit's selective mode uses the importer's `locate_block(work, c, q, source, offs)` when it
  has one (to find a block's text where plain search would give a false MULTI-MATCH), and
  `WORKS[…]["small_block"]` as the "small block" threshold (default 250).
- Psalm works (homilies on the psalms, one file per psalm): cross-psalm parallels count as the
  book's own files, so check coverage and duplicates per psalm by its OWN files, and that no
  OUTSIDE HEADING block lies inside the homily's own psalm. One importer key covering several
  psalms needs WORKS `own_chapter`, or every cross-psalm parallel is a HARD OVERLAP that aborts
  the run.
- Source order: many per-father copies (grep `fix-order`; not Jerome's, whose runs use
  `import_checks.py order`) have `--order` / `--fix-order BASE` (only
  this work's appended blocks move; old blocks stay first). The per-book order check can't see a
  file shared by several BOOKS of one work: check (book, chapter) order across the work's urls.
