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
folder prefix, the prompt wording and `WORKS`, and keep the two-prompt flow and `--check`. The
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

All in `scripts/` (gitignored; `RUNS.md`, if this checkout has one, tells each run's story). A
row names the layout and the importer to copy; read that importer (its docstring, its `WORKS`
entries' comments and `load_work`) before copying it.

**Verse-by-verse commentaries, imported in full**

| Layout | Importer to copy (keys) |
|---|---|
| Verse sections under `<h2>`, Hebrew lemma then `LXX:` | `process_jerome_commentary.py` (the original); one lemma, a paragraph of its own, and one file per book of the Bible: `process_cyril_alexandria_prophets_commentary.py` (`CyrHos` … `CyrMal`) |
| Bold verse labels inside chapters; text before the first label is a preface | `process_berengaudus_commentary.py` |
| Verse labels at paragraph starts (`7:36-50. <i>…</i>`, `(1 Cor. 1:1) <i>…</i>`) | `process_cyril_commentary.py`; `process_ambrosiaster_commentary.py` (`Amb1Cor` … `AmbPhil`); ANF/NPNF `Ver. 1. "…"` labels, one paragraph per lemma verse, with the per-piece checks: `process_dionysius_alexandria_ecclesiastes_commentary.py` (`DionEccl`; the lemma wrapped in `<i>` for the audit, `a`/`b` headings for two lemmas on one verse); NPNF `Ver. 4. "…"` labels whose comment runs on in the lemma's paragraph (the lemma = the first quoted span), several lemmas per verse lettered a/b/c, each chapter opening on a `Verse 1-3.` heading line: `process_john_chrysostom_galatians_commentary.py` (`ChrysGal`); an edition's bracketed half-verse labels inside lemma paragraphs broken by "he says" (`[1:3a] <i>…</i> he says, <i>…</i> [1:3b] …`), with lead-ins and uncommented lemmas: `process_john_chrysostom_job_commentary.py` (`ChrysJob`; lemmas wrapped in `<span class="lemma">` so `lemma_formula` finds their end); `1:2. <i>…</i>` labels with more inside the lemma (`(1:4) <i>…</i>`), and passages the translator marks as another author's, cut in `load_work`: `process_theodoret_cyrus_song_commentary.py` (`TheoSong`); one page and url holding commentaries on several books, one key per book told apart by `block_is_mine`, bare verse numbers (`4, 5. <i>…</i>`) and unlabelled chapter openings: `process_theodoret_cyrus_jeremiah_commentary.py` (`TheoJer`, `TheoBar`, `TheoLam`), or `process_theodoret_cyrus_twelve_commentary.py` (`TheoHos` … `TheoMal`; `<h2>Book` / `<h3>Book N` headings, chapters whose numbers run ahead of the KJV, bare quotations joined to the next paragraph's comment, `JOIN_NEXT`); the edition's verse numbers as superscript digits anywhere in a paragraph (`⁵ <i>…; ⁶ …</i>`, `7³`, `[Eng. 9:8]`), shown to the agents as KJV marks `⟦7:3⟧` and cut from the text, each mark then checked against its block's filename (`label_flags`, `--labels`): `process_theodoret_cyrus_isaiah_commentary.py` (`TheoIsa`) |
| Bare verse numbers mid-sentence | `process_theodoret_commentary.py` (`label_sections`) |
| Numbered propositions, no verse labels | `process_augustine_romans_commentary.py` (`intro_lemmas`) |
| No verse labels: the edition's numbered paragraphs under `<h2>` books, each paragraph's verse GUESSED as an audit hint | `process_ambrose_luke_commentary.py` (`AmbLuke`; `guessed`, `nonverse`); NPNF, one file per book with roman `<h2>` chapters, the Gospel in double quotes (no italics), Scripture-reference notes: `process_augustine_sermon_mount_commentary.py` (`AugMount1`, `AugMount2`; guesses from quoted runs and the notes' references; `close_note` for a book's closing sentence); ONE file, `<h2>Section I: Genesis 1:1-2:3</h2>` ranges over `[n]` paragraphs, a running retelling quoted in italics: `process_ephrem_syrian_genesis_commentary.py` (`EphGen`, `EphExod`; WORKS keys `verses`, a hand-made hint table the agents never see, `pieces`, `rubrics`, `note_count`; parallel chains) |
| A compiler's roman `<h2>Chapter I</h2>`, numbered paragraphs, the editors' Vulgate "(Verse 3.)" labels, a Prologue | `process_ambrose_song_commentary.py` (`AmbSong`; labels cut from the body, mapped to the KJV as hints) |
| ONE file, `<h2>Tome I (Daniel 1)</h2>` per chapter, no labels, the Greek additions under other books | `process_theodoret_daniel_commentary.py` (`TheoDan`; `own_books`) |
| ONE file, `<h2>Discourse N (range)</h2>` + `<h3>` chapters, every lemma a whole italic paragraph | `process_andreas_caesarea_commentary.py` (`AndApoc`; one section per lemma, guessed ranges; prompt 2's LEMMA/OUTSIDE legends must say the headings are guesses) |
| One file per book, the editor's numbered `<h2>N. Title.</h2>` sections, some opening with a quoted lemma and its note | `process_origen_alexandria_matthew_commentary.py` (`OrMatt10` … `OrMatt14`; verses guessed from the notes); no lemma notes to guess from, a hand-made verse table, sections to skip: `process_origen_alexandria_john_commentary.py` (`OrJohn1` … `OrJohn10`; `skip`) |
| Lectures: chapter and lecture `<h2>`s, the edition's verse lines (Vulgate division) before each lecture's numbered exposition, chapter-end "Collations" | `process_thomas_aquinas_jeremiah_commentary.py` (`AqJer`; the verse text shown NOT to import; `far_own`; aquinas.cc's other commentaries, Isaiah and Romans, share the layout); the Magi Books Commentary on John's PROLOGUE.html (a modern Introduction dropped, paragraph numbers "1 " cut): `process_thomas_aquinas_john_commentary.py` (`AqJohnPrologue`) |

**Psalms**

| Layout | Importer to copy (keys) |
|---|---|
| One file per psalm, long psalms cut into pieces | `process_augustine_psalms_commentary.py` |
| Several psalms in ONE file, `<h2>On Psalm 35 (36)</h2>`, numbered paragraphs | `process_ambrose_psalms_commentary.py` (`AmbTwelvePs`; `own_chapter`); no paragraph numbers, one key per psalm sharing the url (titled per psalm, `block_is_mine`), each section carrying `book_name` and `own_chapters` (a joined psalm's KJV numbers), pieces never cut after an all-italic lemma paragraph: `process_john_chrysostom_psalms_commentary.py` (`ChrysPs004` … `ChrysPs150`); all 150 psalms on one page, every paragraph labelled in the Septuagint's verses and half-verses (`(2a–3b) <i>…</i> — `), converted to KJV headings (`kjv_of`), one key, the parts of one verse joined in one section: `process_theodoret_cyrus_psalms_commentary.py` (`TheoPs`) |
| ONE psalm in sermons (`<h2>Sermon N: Letter</h2>`, each a fixed run of verses) | `process_ambrose_ps118_commentary.py` (`AmbPs118`; guesses per sermon) |
| Homilies on the psalms, one file per homily, no lemmas | `process_jerome_psalms_commentary.py`, `process_basil_psalms_commentary.py` (Douay verse offsets in the notes) |
| One file per homily, the `<h1>` naming the LXX psalm, scribe's rubrics, "N. " sections | `process_origen_alexandria_psalms_commentary.py` (`OrPsHom01` … `OrPsHom29`; an LXX→KJV table checked against each `<h1>`) |

**Homilies and treatises imported in full, or in parts**

| Layout | Importer to copy (keys) |
|---|---|
| Homily series, one file per sermon, no lemmas | `process_augustine_commentary.py` (Tractates, `homily`), `process_jerome_psalms_commentary.py`, `process_basil_psalms_commentary.py`, `process_basil_hexaemeron_commentary.py` |
| Homily series, one NPNF file per homily: an italic lemma line, "[N.]" sections, "Ver. N." labels opening paragraphs, each homily ending in a moral exhortation | `process_john_chrysostom_john_commentary.py` (`ChrysJohn01` … `ChrysJohn88`; the exhortation selective from a fixed opening sentence, `MORAL_FROM`, found by read-only agents in Phase 1; per-piece checks; parallel chains); the same with the author's Argument under its own key, filed whole as the book's first block, and short "C. xiii. 1, 2." labels: `process_john_chrysostom_hebrews_commentary.py` (`ChrysHebArg`, `ChrysHeb01` … `ChrysHeb34`; a parenthesised "(Ver. 6)" opening a paragraph is text, said in its prompt); no "[N.]" sections or labels and a "(Recapitulation)" second pass filed as later blocks in the same files: `process_john_chrysostom_acts_commentary.py` (`ChrysActs01` … `ChrysActs55`; passage hint from the next homily's lemma); no "[N.]" sections but "Ver. N." labels, a printed "Moral." label that is often misplaced (cut from the body) and an Argument: `process_john_chrysostom_ephesians_commentary.py` (`ChrysEphArg`, `ChrysEph01` … `ChrysEph24`; `_leads_on` keeps a quoted verse and its comment in one piece); NPNF "N. " section numbers at paragraph starts (cut from the body; the print's own skips and doubles in `SECTION_RUNS`), lemmas running over several all-italic paragraphs, Homily 1 (the series' introduction) one piece filed whole (`WHOLE_PIECE`): `process_john_chrysostom_matthew_commentary.py` (`ChrysMatt01` … `ChrysMatt90`); no verse labels, an italic reference line then the quoted lemma, and an editor's appendix of extracts from other works filed under their own titles: `process_augustine_hippo_first_john_homilies_commentary.py` (`AugIJn01` … `AugIJn10`; `appendix`, `chapter_titles`) |
| One file per homily, lemmas in CAPITALS, numbered sections | `process_origen_commentary.py` (`OrSongHom1`, `OrSongHom2`) |
| Homily series in ONE file, `<h3>` chapters | `process_ambrose_hexameron_commentary.py`; `<h2>Homily N</h2>` with a lemma line, no labels, notes or references, one key per homily sharing the url (told apart by title, `block_is_mine`): `process_john_chrysostom_genesis_commentary.py` (`ChrysGen01` … `ChrysGen67`; per-homily cut, passage and survey notes in a JSON file, our own "¶N" labels so the notes can point at paragraphs); selective, a piece per `<h2>` homily with subtitle and "Homily N." lines cut, notes per homily, one homily by ANOTHER father filed in his folder through a thin second importer (the audit takes one `FATHER` each; its STRAY lines for the other folder are expected): `process_john_chrysostom_repentance_commentary.py` (`ChrysRepent`; `SevRepent` in `process_severian_gabala_repentance_commentary.py`); the same with bare `<h2>Homily N</h2>` headings and a title paragraph, one homily of doubted authorship tagged by `append_to_author_name` (`DOUBTED`), `--fix-order` for parallel homilies: `process_john_chrysostom_incomprehensible_commentary.py` (`ChrysIncomp`) |
| A treatise expounding a passage in order, `<h2>Chapter N</h2>` (or books of chapters), titled per chapter | `process_ambrose_hexameron_commentary.py` (`"kind": "chapters"`: `AmbParadise`; `books`: `AmbCain`; `para_dot`: `AmbJoseph`) |
| A treatise whose parts need different treatment: selective parts, full parts under different books | `process_ambrose_hexameron_commentary.py` (WORKS `parts`: `AmbJacob`, `AmbJobDavid`, `AmbApologyDavid`; split a part spanning two books into one per book, or a piece crosses the book heading) |
| One short homily, no headings, after a translator's note, filed in a folder other than the Writings-Database's | `process_pseudo_basil_commentary.py` (`PsBasParadise`, `FATHER = "Pseudo-Basil"`) |
| One headingless homily whose opening is off the passage: that part selective, the rest in full | `process_eusebius_cappadocia_commentary.py` (`EusCapCanaanite`); the reverse, a Pearse homily with "N.&nbsp;" sections, the exposition in full and the closing exhortation selective: `process_severian_gabala_creation_commentary.py` (`SevCreation1`) |
| One homily with roman chapter numbers at paragraph starts: an introduction (one block), a passage expounded in order (full), an exhortation (selective) | `process_clement_alexandria_commentary.py` (`ClemRichMan`); a treatise with `<h2>` chapters, only some of them a passage's exposition: `process_origen_alexandria_prayer_commentary.py` (`OrPrayer`; `full`) |
| A sermon collection, one Pearse file per sermon, some sermons full and some selective | `process_asterius_commentary.py` (`AstSermon1` … `AstSermon5`) |

**Selective works**

| Layout | Importer to copy (keys) |
|---|---|
| Chapters under `<h2>`, with or without summary lines | `process_cassian_commentary.py` (the original), `process_damascene_commentary.py`, `process_novatian_commentary.py`, `process_basil_spirit_commentary.py`, `process_augustine_grace_commentary.py`, `process_isaac_commentary.py`; NPNF1-05 `<h2>Chapter N [R.]—Title</h2>` after a Retractations extract, pieces cut at joints: `process_augustine_spirit_letter_commentary.py` (`AugSpiritLetter`); the same with one file per Book, run in parallel by Book: `process_augustine_city_of_god_commentary.py` (`CityGod11` … `CityGod22`); NPNF, one file per Part, a dedicatory letter shown as a stub, the print's inline admonition numbers cut from the body and shown as hints: `process_gregory_dialogist_pastoral_commentary.py` (`GregPast1` … `GregPast4`); with section numbers and a Preface in Book 1: `process_augustine_christian_doctrine_commentary.py` (`AugDoctrine1` … `AugDoctrine4`); NPNF `<h2>N. <i>Title.</i></h2>` sections (other Athanasius treatises share it): `process_athanasius_alexandria_flight_commentary.py` (`AthFlight`); the same with another author's words quoted inline in the father's paragraphs (kept in the body, wrapped in tags in the pieces, `--check` refusing a block mostly inside them; `QUOTED` by opening and closing words): `process_athanasius_alexandria_dionysius_commentary.py` (`AthDionysius`); the same as `<h2>§N. <i>Summary</i></h2>` chapters whose NPNF sub-section numbers run on inside the paragraphs (cut from the body, shown as `[§N.k]` hints, `SUBNUM_EXCEPTIONS`) and a joint `§§4, 5.` heading: `process_athanasius_alexandria_incarnation_commentary.py` (`AthIncarnation`; `CUT_BEFORE`; the WDB file was a raw fathers2 Word page, converted and collated first); the same as `<h2>§N. <i>Summary</i></h2>`, one file per Book, Books run in parallel chains: `process_gregory_nyssa_eunomius_commentary.py` (`NysEun01` … `NysEun12`); Pearse's roman `<h2>X.&nbsp;Title</h2>` chapters, one file per Book, notes opening with the print's page-local number, a chapter the print skips (`missing`), an appendix heading and spurious sections cut in `load_work`: `process_optatus_milevis_donatists_commentary.py` (`OptDon1` … `OptDon7`); ANF `<h2>Chapter IV.—Title.</h2>` chapters of numbered "N. " paragraphs (one section each), one file per Book, two versions of some chapters (one dropped): `process_origen_alexandria_principiis_commentary.py` (`OrPrinPref`, `OrPrin1`-`OrPrin4`); an Ambrose treatise: `process_ambrose_hexameron_commentary.py` (`AmbDeath`, `AmbNaboth`); FOTC 44's `<h2>Chapter N</h2>` with "(N)" sections running through the work and linked notes, pieces cut at fixed chapters (`CUT_BEFORE`): `process_ambrose_milan_incarnation_commentary.py` (`AmbIncarnation`) |
| One file per book, NPNF section numbers at paragraph starts (chapters as `<h2>` or numbered) | `process_salvian_commentary.py`, `process_augustine_harmony_commentary.py`, `process_eusebius_history_commentary.py`, `process_augustine_trinity_commentary.py`; a print that skips and repeats numbers: `process_ambrose_milan_spirit_commentary.py` (`AmbSpirit1`-`AmbSpirit3`; `section_runs`); a prayer weaving Scripture into every sentence: `process_augustine_confessions_commentary.py` (`AugConf01`-`AugConf13`; a `kind` per group of books picks the prompt's examples); section numbers only, no headings at all (Hilary's twelve Books): `process_hilary_poitiers_trinity_commentary.py` (`HilTrin01`-`HilTrin12`); the same with a sub-title `<h2>` and numbers the print sets twice (`repeats`): `process_ambrose_milan_satyrus_commentary.py` (`AmbSatyrus1`, `AmbSatyrus2`); bare `<h2>Chapter N.</h2>`, one section per paragraph (numbers cut, shown as hints) so that a council's sententiae, printed as paragraphs of their own, are flagged foreign (`FOREIGN_RE`) and `chapter_title` refuses a block of them alone, titled by chapter: `process_augustine_hippo_baptism_commentary.py` (`AugBapt1`-`AugBapt7`); a sermon series, one file per sermon, with topical `<h4>` headings between the numbered paragraphs (shown to the agent, cut from the body), run in parallel chains: `process_john_chrysostom_baptismal_commentary.py` (`ChrysBapt01`-`ChrysBapt12`) |
| One file per book, roman `<h2>Chapter IV.</h2>` + the editor's italic synopsis paragraph (shown as a hint, not imported), NPNF section numbers | `process_ambrose_milan_faith_commentary.py` (`AmbFaith1`-`AmbFaith5`); an ethical treatise whose Scripture is mostly biblical episodes retold as examples (a prompt paragraph saying when an example counts: Ambrose judges the act, explains it or reads it as a figure): `process_ambrose_milan_duties_commentary.py` (`AmbDuties1`-`AmbDuties3`) |
| Several files (one per Discourse), section numbers, `<h2>` chapters + summaries between sections, chapters starting inside a section | `process_athanasius_arians_commentary.py` (`AthAr1` … `AthAr4`; `--only`, `--start-after`, `--through`); one file whose quoted documents by other authors are shown as NOT TO IMPORT blockquotes (`QUOTED`) and their authors' expositions filed by hand: `process_athanasius_alexandria_decretis_commentary.py` (`AthDecretis`) |
| A polemic quoting the opponent at length, one file per book | `process_jerome_jovinian_commentary.py` (`Jovin1`, `Jovin2`); one file with an `<h2>` and the editor's introduction before chapter 1: `process_jerome_helvidius_commentary.py` (`Helvidius`); each book opening with the opponent's chapter, never imported: `process_augustine_faustus_commentary.py` (`Faustus1` … `Faustus33`); Pearse's LFC pages with `&sect;N.` at paragraph starts after an unnumbered opening, the opponent quoted in paragraphs of his own (a hint flags them), titled by Tome and §: `process_cyril_alexandria_five_tomes_commentary.py` (`CyrTomes1` … `CyrTomes5`); a dialogue whose speeches open with "A."/"C." (labels kept), sections a print skips (`missing`) or sub-numbers ("14a.", `sub_labels`), an editor's summary ending a book cut at `end`: `process_jerome_pelagians_commentary.py` (`Pelag1`, `Pelag3`) |
| One file per book (Pearse), bold section numbers `<b>12.</b>`, italic rubrics | `process_eusebius_theophania_commentary.py` (`Theo1` … `Theo5`) |
| Roman `<h2>CHAPTER IV</h2>` + italic summary, a transcriber's page, section and verse marks and bracketed references | `process_didascalia_commentary.py` (`Didascalia`) |
| A chronicle with only the print's page marks (`|17`) in the text, titled by page | `process_agapius_commentary.py` (`AgapUH1`, `AgapUH2`) |
| Bold chapter headings and a printed apparatus to drop | `process_eusebius_commentary.py` |
| One file per book (Pearse), bare `CHAPTER IX` paragraphs after a CONTENTS list, long quotations from other authors | `process_eusebius_caesarea_preparation_commentary.py` (`PE07`, `PE11`, `PE12`; the Preparation's other Books share it). Quoted authors are shown shortened, marked NOT to import, and `--check` fails a block touching one |
| Questions and answers | `process_basil_commentary.py` |
| A scholastic treatise, one file per question, `<h2>Whether…?</h2>` articles with Objection/Reply labels | `process_thomas_aquinas_commentary.py` (`AqSixDays65` … `AqSixDays74`; a whole article may go under its one passage, never an Objection alone (the user's choice); agents skip a reply to an objection that quotes the verse without naming it unless the prompt tells them to file it, as the Old Law copy's does); another treatise of the Summa (folder, keys and prompt are hard-coded): `process_thomas_aquinas_old_law_commentary.py` (`STIaIIae098` … `STIaIIae105`); the Gospel narratives of the Third Part, run in parallel chains by question range: `process_thomas_aquinas_life_of_christ_commentary.py` (`STIII027` … `STIII059`); any other question, from any Part: add it to `QUESTIONS` in `process_thomas_aquinas_summa_questions_commentary.py` (`ST1q003` … `STSq097`; `INTRO` for a question whose introduction expounds verses) |
| One treatise, no headings, each chapter one paragraph opening "N. " | `process_hippolytus_commentary.py` (`HipAntichrist`); a Pearse page in this layout with a chapter starting mid-paragraph (`RUN_IN`), notes numbered out of order (markers checked as a set) and the print's marks for omitted notes (`<SUP>4</SUP>`, empty `<SUP> </SUP>`) as gaps: `process_irenaeus_demonstration_commentary.py` (`IrenDemonstration`) |
| One short treatise between a translator's Introduction and Appendix, bold chapter numbers, filed in a `Pseudo-<X>` folder | `process_pseudo_jerome_commentary.py` (`PsJerLetter149`) |
| One book of an ANF apology, `<h2>Chapter IV.—Title.</h2>` | `process_theophilus_antioch_commentary.py` (`TheoAutolycus2`); the same ending in the American editor's "General Notes" (Elucidations), cut in `load_work` (`TAIL_RE`): `process_lactantius_institutes_commentary.py` (`LactInst4`); a whole ANF letter in this layout: `process_epistle_barnabas_commentary.py` (`Barnabas`); an ANF homily filed in a `Pseudo-<X>` folder shared with other works, a note marker on a heading and an editor's line in the text shown as hints (`EDITOR_LINE_RE`): `process_pseudo_clement_second_epistle_commentary.py` (`PsClem2Cor`); a byline `<h2>` and an address to the emperors before Chapter I, kept in the preamble (`PREAMBLE_RE`): `process_athenagoras_athens_plea_commentary.py` (`AthenPlea`); a dialogue of 142 chapters in a folder shared with the father's other works (pieces cut at joints, `CUT_BEFORE`): `process_justin_martyr_dialogue_commentary.py` (`JustinDialogue`); a treatise with one file per Book: `process_clement_alexandria_instructor_commentary.py` (`ClemInstr1` … `ClemInstr3`); with the editors' italic subheadings inside chapters: `process_clement_alexandria_stromata_commentary.py` (`ClemStrom1` … `ClemStrom7`); untitled `<h2>Chapter I.</h2>` in one file and key per Book, a Preface with printed section numbers as chapter 0, Books run as parallel chains: `process_origen_alexandria_celsus_commentary.py` (`OrCels1` … `OrCels8`); titled `<h2>Chapter I.—Summary</h2>` per Book, the summary shown as a NOT-text heading, a note on the `<h1>` shown in the preamble, two chains of one Book (`$UNITS_SUFFIX`): `process_tertullian_marcion_commentary.py` (`TertMarc1` … `TertMarc5`) |
| A corpus of treatises and letters, one Pearse file and url each, headings as plain paragraphs ("CAPUT IV.", "Section II.", "LETTER IX. To …", parts "II. Mysterion of …"), the chapter summaries and dedications cut from the body and shown as headings, the translator's own end matter dropped (`tail`, `tail_from`, `drop`) | `process_pseudo_dionysius_areopagite_commentary.py` (`PsDionCH` … `PsDionLet`; one section per printed section, titled per chapter or letter) |
| An anthology of one father's works in ONE file, `<h2>CHAP. N.—Title. From the Commentary on …</h2>`, numbered sections, the compilers' connecting remarks ("Then, after topics of a different kind, Origen proceeds:—") between excerpts | `process_origen_alexandria_philocalia_commentary.py` (`OrPhilocalia`; remarks kept in the body as sections with an impossible title so no block crosses one, `SKIP_CHAPTERS`/`SKIP_SECTIONS` for parts imported from their own works shown as stubs, `SOURCES` gives each section's work for the title, `CUT_BEFORE` at remarks) |
| One treatise, chapter and section numbers inline in brackets ("[VII.1]"), red rubrics | `process_methodius_olympus_commentary.py` (`MethCibis`) |
| A dialogue merged from part files, discourses as `<h2>`, chapters as `<h3>` | `process_methodius_olympus_commentary.py` (`MethBanquet`, `"kind": "banquet"`) |
| A dialogue with no headings, scribe's rubrics marking its days | `process_timothy_commentary.py` (`TimApology`); an ANF debate narrative, "N. " chapters at paragraph starts, its letters and the opponents' speeches split off as NOT TO IMPORT sections (`foreign`) and a closing `<h2>` Fragment from a later author tagged `append_to_author_name`: `process_archelaus_carrhae_commentary.py` (`ArchDisputation`); A./B. speeches with unlabelled continuation paragraphs, pieces cut at changes of subject (`piece_starts`): `process_cyril_alexandria_christ_one_commentary.py` (`CyrChristOne`); NPNF italic `<i>Orth.</i>—` labels, one file per Dialogue, each ending in a florilegium of other Fathers that is shown as ONE stub per run and left out of the body, so a copied extract fails `--check` (`flor_from`, `flor_keep`, `flor_also`): `process_theodoret_cyrus_eranistes_commentary.py` (`TheoEran1`-`TheoEran3`); a notary's record of a two-day debate, one file and key per Day, the father's numbered speeches ("N. Augustin said:") alternating with the opponent's unnumbered replies, one section per speech, the opponent's and the reporter's flagged as foreign so `chapter_title` refuses a block of them alone: `process_augustine_hippo_fortunatus_commentary.py` (`AugFort1`, `AugFort2`) |
| A dialogue of objections and answers in books, footnotes in a separate file | `process_macarius_commentary.py` (`MacApocriticus`) |
| One short sermon, no headings, only section numbers, titled plainly | `process_ambrose_hexameron_commentary.py` (`AmbCreed`, WORKS `single`) |
| One headingless homily after a translator's note, titled plainly | `process_chrysostom_commentary.py` (`ChrysPalmSunday`); `process_severian_commentary.py` (`SevPassion`); a commentary on the Creed: `process_abu_majdalus_commentary.py` (`MajdalusCreed`); a long raw Pearse discourse (no headings, `[p. N]` page marks stripped from the body), cut into pieces at fixed paragraphs (`piece_starts`): `process_philoxenus_mabbug_discourses_commentary.py` (`PhilDisc13`) |
| One NPNF homily, `<h1>` only, section numbers "N. " at paragraph starts, footnotes, titled per section | `process_ephrem_syrian_our_lord_commentary.py` (`EphremOurLord`); several one-file treatises of one father in one importer, a key and its notes added per treatise: `process_augustine_hippo_treatises_commentary.py` (`AugContinence`) or `process_cyprian_treatises_commentary.py` (`CypUnity`); a creed and its comment in NPNF2-04's Athanasius layout: `process_athanasius_alexandria_statement_commentary.py` (`AthStatement`); an ANF letter in this layout with a note marker on its `<h1>` (kept in the preamble): `process_origen_alexandria_gregory_commentary.py` (`OrGregory`); with an unnumbered greeting as section 1 and the correspondent's objections quoted (a prompt paragraph: never a block of his words alone): `process_origen_alexandria_africanus_commentary.py` (`OrAfricanus`); with the print's `<h2>` sub-title kept in the preamble: `process_john_chrysostom_errors_brethren_commentary.py` (`ChrysErrorsBrethren`); a commentary's own Preface (LF), filed WHOLE under the book's 1_1 (rule 5) plus selective cross-references (a plain title for the whole, "Section N" for excerpts), the print's margin references inlined in brackets shown as hints and dropped, Benedictine chapter marks dropped: `process_gregory_dialogist_moralia_commentary.py` (`GregMorPref`); with roman "LI. " numerals and the print's `<h2>` heading carrying notes 1-2 (`first_body_note`): `process_clement_alexandria_prophetic_commentary.py` (`ClemEclogae`); with an italic summary kept and the editor's "Introduction." blockquote dropped, pieces cut at a fixed section (`cut_before`): `process_john_chrysostom_lowliness_commentary.py` (`ChrysLowliness`); with the italic summary and no introduction: `process_john_chrysostom_marcionists_commentary.py` (`ChrysMarcionists`); an NPNF creed commentary with the editor's introduction and the creed's Latin/English lines dropped, an unnumbered dedication labelled "[1.]" for the agent only, pieces cut at the creed's articles: `process_tyrannius_rufinus_creed_commentary.py` (`RufCreed`); several such homilies, one file and url each, with the WDB's `<h2>` title line and an unnumbered first section (`first_unnumbered`): `process_john_chrysostom_demons_commentary.py` (`ChrysDemons1` … `ChrysDemons3`); twenty-one, with the print's skipped section numbers (`numbers`) and a fixed cut: `process_john_chrysostom_statues_commentary.py` (`ChrysStat01` … `ChrysStat21`); a six-Book dialogue (print's speaker labels kept, a prompt paragraph never filing the interlocutor's words alone), pieces cut at fixed sections: `process_john_chrysostom_priesthood_commentary.py` (`ChrysPriest1` … `ChrysPriest6`); an ANF homily with roman chapter numerals at paragraph starts and note 1 on the `<h2>` title line (shown in the preamble), a spurious work tagged by `append_to_author_name`: `process_methodius_olympus_simeon_commentary.py` (`MethSimeon`); ANF extracts printed in `<h2>` Parts and Sections with chapter numbers restarting per unit (a later author's précis among them), titled "…, Part 3, Section 2, Chapter N", the compiler's own remark a section with an impossible title: `process_methodius_olympus_resurrection_commentary.py` (`MethResurrection`; `chapter_no` a running index, unit and number on the sections); an NPNF1-03 treatise with a Retractations extract before section 1, pieces cut at joints (`CUT_BEFORE`): `process_augustine_holy_virginity_commentary.py` (`AugVirginity`); numbered paragraphs under a translator's `<h3>`-`<h5>` outline, with margin references and a scribe's colophon shown only as hints: `process_melito_sardis_passover_commentary.py` (`MelitoPassover`); a fresh translation's bold `<b>[§N]</b>` labels, Scripture in italics with no quotation marks, pieces cut at changes of subject (`CUT_BEFORE`): `process_origen_alexandria_martyrdom_commentary.py` (`OrMartyrdom`); a collection of LOF letters and sermons, one file and url each, bold title lines, `N.&nbsp;` sections, Pearse's transcriber line and the print's unlinked note marks cut: `process_pacian_barcelona_commentary.py` (`PacLet1` … `PacBaptism`); a Pearse treatise standardized to bare `<h2>I.</h2>` sections, the editor's `<h2>Outline</h2>` dropped, titled "…, Section N": `process_basil_caesarea_young_men_commentary.py` (`BasYoungMen`); a BILINGUAL file, each numbered English paragraph followed by its Latin one of the same number, only the English kept (`load_work` refuses unless EN N / LA N alternate), topic `<h2>`s shown as hints: `process_bonaventure_hexaemeron_commentary.py` (`BonHex20`) |
| Homilies in ONE file, bare `<h2>Chapter I.</h2>` of 30-60k with synopses and rubrics | `process_theodore_mopsuestia_sacraments_commentary.py` (`TheoMopsSacraments`; chapters cut into parts; a second work in the series with chapter subtitles, notes on the preamble and colophon and its own prompt paragraphs in WORKS `prompt`: `TheoMopsCreed`); sermons as `<h2>Book I</h2>` with `<h3>` chapters and section numbers restarting per Book: `process_ambrose_milan_sacraments_commentary.py` (`AmbSacraments`; one piece per Book) |
| Hymns, numbered stanzas, titled per stanza | `process_ephrem_commentary.py` (`EphremHaer2324`) |
| Catechetical lectures, one file per lecture, section numbers, topic `<h2>`s | `process_cyril_jerusalem_commentary.py` (`CyrJerCat00` … `CyrJerCat23`) |
| Sermons, one file per sermon, NPNF section numbers | `process_augustine_lessons_commentary.py` (`AugLesson01` … `AugLesson97`; a per-process units folder and log stamp, so chains over disjoint pieces can run in parallel; most importers share one units folder per key); FOTC "(N)" sections, Douay references, a folder shared with another translation of other sermons: `process_augustine_sermons_muldowney_commentary.py` (`AugSerm184` … `AugSerm265`) |
| Sermons in ONE file, `<h2>HOMILY IV</h2>`, section numbers restarting per homily, even mid-sentence | `process_macarius_egypt_commentary.py` (`MacHom`); one short treatise in `<h2>` parts of numbered arguments, a piece per part, titled "<work>, <part>, N": `process_theodoret_cyrus_demonstrations_commentary.py` (`TheoSyllog`; its prompt 2 carries `run_check`'s problems and a review list, needs no BASE, and a problem left aborts); one treatise of labelled paragraphs (`<i>Against I.</i>—`), a work condemned by a council, each block tagged by `append_to_author_name` (ask the user): `process_theodoret_cyrus_counter_statements_commentary.py` (`TheoCounter`) |
| Letters, one file per letter | `process_athanasius_commentary.py`; an NPNF2-14 letter printed under a council (one section per unnumbered paragraph, a plain title, notes optional, prompt wording per key via `about`/`existing`): `process_cyril_alexandria_nestorius_commentary.py` (`CyrNest2`, `CyrNest3`, `CyrLet39`); many short letters packed into pieces: `process_basil_letters_commentary.py` (an ANF copy with title and "Argument.—" `<h2>`s as heading matter and only a chosen subset of the folder's letters, `INCLUDE`: `process_cyprian_letters_commentary.py`, `CypLet01` …); several letters in ONE file: `process_ambrose_letters_commentary.py`; one file per Book of a register, an `<h2>` per letter (letters TO the father shown as stubs, a block crossing letters refused by `chapter_title`), Books in parallel chains: `process_gregory_dialogist_register_commentary.py` (`GregReg01` … `GregReg14`); sermons packed likewise: `process_leo_commentary.py`; letters with an address line and the editor's italic summary as heading matter, and question sections ("Question N") besides chapters: `process_leo_letters_commentary.py` (`LeoLet001` …); ONE NPNF file, an `<h2>` per letter, one section per NPNF section number (titled "Letter N, Section S"), letters by others and the editor's summaries as stubs, long letters cut at sections, parallel chains (`UNITS_SUFFIX`): `process_augustine_hippo_letters_commentary.py` (`AugLetters`; the file rebuilt from CCEL's ThML first); ONE file with italic heading paragraphs (`<i>XLIV. To …</i>`) and no section numbers: one section per paragraph, titled "Letter N", long letters cut at named paragraphs (`CUT_BEFORE`), joint and excluded letters, some letters labelled as condemned by a council (`CONDEMNED`): `process_theodoret_cyrus_letters_commentary.py` (`TheoLetters`); orations: `process_gregory_nazianzus_commentary.py`; a homily series with Roman chapter lines and "(N)" sections at paragraph starts, pieces cut at fixed chapters (`cut_before`), a recovered fragment with its own file and url ordered inside its homily: `process_john_chrysostom_jews_commentary.py` (`ChrysJews1` … `ChrysJews8`, `ChrysJews2M`); several translations, with fathers2 inline references: `process_jerome_letters_commentary.py` |
| An anthology of letters in ONE file, an `<h3>` per letter | `process_isidore_pelusium_commentary.py` (`IsiPelLetters`) |
| Several works in one file sharing one url | `process_aphrahat_commentary.py` (`block_is_mine`) |
| A glossary with no verses, a curated selection | `process_jerome_names_commentary.py` (`HebNames`; `locate_block`) |
| A few short fragments preserved by later authors (councils, catenae, chronicles), one file or several | no importer, no `WORKS` entry or pilot: you place them by hand in a `scripts/hand_<father>_fragments.py` table cutting each block verbatim by opening and closing words (`--write`, `--check`, prints what it leaves out); copy `hand_peter_alexandria_fragments.py`. Tag each block `append_to_author_name` " (as quoted by X, AD N)"; file a fragment given in two translations once, from the fuller text |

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
