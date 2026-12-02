# A new importer: other fathers, other layouts

Read this in Phase 0 when no existing importer fits the work: another father with no importer,
or a source layout none of the importers' `load_work` handles. (Another work of a father who
already has an importer, in a layout it handles, is just a new `WORKS` entry: see
`reference/works-keys.md`.) For a selective work read `reference/selective.md` as well.

## Other fathers

`process_jerome_commentary.py` hard-codes `FATHER = "Jerome"` and assumes the `<h2>` layout in
SKILL.md §1. For another father or work, copy the closest existing importer (*Models by layout*
below) to `scripts/process_<father>[_<work>]_commentary.py`, change `FATHER`, the units/logs
folder prefix, the prompt wording and `WORKS`, and keep the two-prompt flow and `--check`. The
audit and `import_checks.py` load every `process_*_commentary.py` and use the one whose `WORKS`
has the work key, so a key must not be in two importers (Ambrosiaster's are `AmbGal` etc.,
because Jerome's importer has `Galatians`). Keep the copy's paths relative to the skill folder,
so it works on any checkout. Another work of a father who already has an importer usually goes
into that importer as a new `WORKS` entry (a `"kind"` can pick work-specific prompt wording);
compare an earlier work's parsed bodies and `--dry-run` prompt before and after any change to
shared code.

**source_url:** `source_url_for()` must reproduce the old blocks' url exactly. A work in a
subfolder keeps `%2F` between segments (Jerome's `source_url_for` would give `%252F`); a father
folder with spaces is double-encoded too (`Cyril%2520of%2520Alexandria`, as
`process_cyril_commentary.py` does). Compare the result with the old blocks' url before deleting.

**`load_work`:** a different source layout is handled in the copy's `load_work`, which returns
one section per lemma or unit: `heading` (its verse label or unit name, an audit hint), `html`
(the raw text the agent sees, labels and notes included as hints) and `body` (the text that is
imported and checked). Then pieces, prompts, `--check`, the audit and `import_checks.py` all
work unchanged.

### Prompt 2 and the per-piece checks

Only `process_jerome_commentary.py` and its copies `process_ambrose_luke_commentary.py` and
`process_ambrose_psalms_commentary.py` run the per-piece checks and the targeted prompt 2 (`piece_review.py`, SKILL.md §2): copy one of those
when you can. Every other importer still sends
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

All in `scripts/`; `RUNS.md` has an account of each run, if this checkout has one (SKILL.md,
*Run history*).

| Layout | Importer to copy (keys) |
|---|---|
| Verse sections under `<h2>`, Hebrew lemma then `LXX:` | `process_jerome_commentary.py` |
| Bold verse labels inside chapters; text before the first label is a preface | `process_berengaudus_commentary.py` |
| Verse labels at paragraph starts, `7:36-50. <i>…</i>` / `(1 Cor. 1:1) <i>…</i>` | `process_cyril_commentary.py`; `process_ambrosiaster_commentary.py` (`Amb1Cor` … `AmbPhil`: a new epistle is just a `WORKS` entry) |
| Bare verse numbers mid-sentence | `process_theodoret_commentary.py` (`label_sections`) |
| Numbered propositions with no verse labels (verse guessed as a hint) | `process_augustine_romans_commentary.py` (`intro_lemmas`) |
| Homily series, one file per sermon, no lemmas | `process_augustine_commentary.py` (Tractates, `"homily": True`), `process_jerome_psalms_commentary.py`, `process_basil_psalms_commentary.py` (Douay verse offsets in the notes), `process_basil_hexaemeron_commentary.py` |
| Homilies one file per sermon (each its own url and WORKS key), lemmas printed in CAPITALS (small caps), numbered sections spanning several paragraphs, endnotes as footnotes | `process_origen_commentary.py` (keys `OrSongHom1`, `OrSongHom2`; a copy of Ambrose's Psalms importer, per-piece checks included): one section per paragraph, guesses from the CAPITALS runs starting at WORKS `first_verse`, the incipit rubric moved into the `<h2>`, a skipped `<h2>` (a translator's prologue) via WORKS `nonverse` {title: label}; notes parsed line by line (one line may carry several ids). |
| No verse labels at all: numbered paragraphs (the edition's section numbers) under `<h2>` books, imported in full | `process_ambrose_luke_commentary.py` (key `AmbLuke`; a copy of Jerome's, per-piece checks included): one section per paragraph, the number moved into an `<h3>` the agent sees; each section's heading is a GUESSED verse (`1:5 ¶B1.14`: a monotone word-overlap path through the book, `guess_verses`), an audit hint never shown to the agent (WORKS `guessed`); every section `cont` under `homily`, so blocks run across paragraphs and only each book's first needs a START; skipped prefaces/closing notes are WORKS `nonverse`. Pieces pack paragraphs of one book, cutting before an italic lemma. |
| Several psalms explained in ONE file, `<h2>On Psalm 35 (36)</h2>` (Latin, then KJV), numbered paragraphs per psalm, no verse labels | `process_ambrose_psalms_commentary.py` (key `AmbTwelvePs`; a copy of Ambrose's Luke importer): guesses per psalm over that KJV psalm only, START per psalm, footnotes shown as hints after their paragraph, WORKS `own_chapter` so other-psalm blocks count as cross-references. |
| ONE psalm explained in sermons, `<h2>Prologue</h2>` + `<h2>Sermon N: Letter</h2>` (each sermon a fixed run of verses), numbered paragraphs, no verse labels | `process_ambrose_ps118_commentary.py` (key `AmbPs118`; a copy of Ambrose's Psalms importer): guesses per sermon over ITS verses only (8N-7..8N), the Prologue fixed at v.1 and packed with Sermon 1's first piece, START per sermon, `own_chapter`; the prompt forbids filing a stretch also under another verse of the same psalm. Its deletion commit's message matches an earlier Psalms work's (BASE is found by "remove old <father> on Psalms import"): pass `--base`. |
| Verse-by-verse commentary under roman `<h2>Chapter I</h2>` (a compiler's chapters, not quite the KJV's), every paragraph numbered ("50bis." allowed), the editors' Vulgate-numbered labels "(Verse 3.)" at paragraph starts or after a quotation, a `<h2>Prologue</h2>` | `process_ambrose_song_commentary.py` (key `AmbSong`; a copy of Ambrose's Psalms importer): labels cut from the body (refuses unless all `LABEL_COUNT` are found) and shown in the paragraph's `<h3>` as hints; guesses over the whole book, anchored on the opening labels (`label_kjv` maps Vulgate to KJV, `LABEL_BONUS`); Prologue one non-verse section packed with Chapter I's first piece; START per chapter. |
| Homily series in ONE file, `<h3>` chapters, one section per chapter (`cont` for a homily's later chapters) | `process_ambrose_hexameron_commentary.py` |
| Treatise expounding a passage in order, `<h2>Chapter N</h2>`, imported in full, titled per chapter ("…, Chapter N" / "Chapters N-M", checked by `--check` and the audit via WORKS `chapter_titles`) | `process_ambrose_hexameron_commentary.py` (`"kind": "chapters"`, key `AmbParadise`; with `<h2>Book One</h2>` books and chapters numbered per book, titled "…, Book N, Chapter M": `"books": True`, key `AmbCain`; each work's prompt wording in `CHAPTERS_WORDING`, Savage's translation and notes the defaults in `SAVAGE_WORDING`; roman `<h2>Chapter IV</h2>` with section numbers "1. " opening every paragraph and no notes: `"para_dot": True`, key `AmbJoseph`) |
| Treatise whose parts need different treatment: some parts imported selectively (rule 13), others in full under DIFFERENT books | `process_ambrose_hexameron_commentary.py` (key `AmbJacob`, a books + `para_dot` chapters work): WORKS `parts` lists runs of `(book, chapter)` with a `mode` ("selective"/"full"), the part's Scripture `book`, its `wording` and `notes` (WORKS `notes` is their concatenation, for `import_checks.py notes`); a `passages` value may name its book ("2 Maccabees 6:18-31"). Pieces never cross a part (`homily` = the part); a selective part gets the selective prompt (`SELECTIVE_TEMPLATE`, the part's `wording` a key of `SELECTIVE_WORDING`), has no own book and is skipped by `--check`'s probes and the audit's coverage and START; each full part's blocks count as own only in its book's files (section `book_name`); a part's `own_chapters` narrows that to some chapters (a Psalms part: another psalm's file is a cross-reference). All-full works use it too (key `AmbJobDavid`: Job, Psalms 73, Psalms 42-43; `_load_books` also takes `<h2>Book One. Subtitle</h2>` with `<h3>Chapter I</h3>`). Split a part that spans two books into one part per book, or a piece crosses the book heading. `parts` also works without books (key `AmbApologyDavid`: a selective part, then a Psalm part in full with `own_chapters`). |
| One short sermon with no headings at all (only section numbers "1. "), imported selectively, every block titled plainly with the work's title | `process_ambrose_hexameron_commentary.py` (key `AmbCreed`): WORKS `single` (one pseudo-chapter from the first "1. " on, no heading shown to the agent; `_single_prompt` rewrites the selective template's chapter and other-pieces sentences) with `para_dot` and no `chapter_titles` (`chapter_title` then returns the plain title for `--check` and the audit); a wording with its own `translation` needs no `csel`. With no old blocks there is no deletion commit: BASE is the HEAD before the import. |
| A dialogue in ONE file with no headings at all, only `<br><br>` paragraphs and scribe's rubrics marking its two days, selective, titled by day | `process_timothy_commentary.py` (key `TimApology`; a copy of Novatian's): one section per paragraph (`chapter_no` its running number), the rubrics matched exactly and dropped (refusing if one is missing), pieces packed within one day with an `<h2>` naming the day shown to the agent only; `chapter_title` maps paragraph numbers to the day ("…, First Day"). `import_checks.py pieces` reports the written pieces as not reassembling because of that `<h2>`: strip it to verify. |
| One short homily in ONE file, no headings, unnumbered `<br><br>` paragraphs after an italic translator's note, imported IN FULL under one book, filed in a folder other than the Writings-Database's top folder | `process_pseudo_basil_commentary.py` (key `PsBasParadise`; a copy of Basil's Hexaemeron importer, `FATHER = "Pseudo-Basil"`): one section and one piece; `load_work` moves the translator's note into the preamble and refuses unless it finds it and the expected paragraph count and note markers; long notes cut to 300 chars in the hints. |
| One headingless homily in ONE file whose opening part is off the passage: that part selective (rule 13), the rest in full under one book | `process_eusebius_cappadocia_commentary.py` (key `EusCapCanaanite`; a copy of Pseudo-Basil's): `load_work` splits the paragraphs into two sections, the selective one with `selective` True, `book_name` None, `chapter` 0 (the audit skips its coverage and START and counts its blocks as cross-references), the full one with `book_name` and a passage heading; no `<h2>` in the piece, the prompt naming each part by its first and last words, so the pieces reassemble exactly; `run_check` probes only the full section. |
| One headingless homily in ONE file (unnumbered `<br><br>` paragraphs after an italic translator's note), wholly selective, titled plainly | `process_chrysostom_commentary.py` (key `ChrysPalmSunday`; a copy of Isidore's with a one-section `load_work`, `chapter_title` returning the plain title): one section (`chapter_no` 1) and one piece `Homily.html`; `load_work` drops the `<h1>`'s note and refuses unless it finds the note, the paragraph count and no other markup. Add further Chrysostom works as WORKS entries with their own `load_work` branch. `process_severian_commentary.py` (key `SevPassion`) is the same design; its prompt adds a GOSPEL PARALLELS paragraph for a homily drawing on all four Gospels (file under the Gospel whose wording or distinctive detail is used; every parallel only when nothing points to one). `process_abu_majdalus_commentary.py` (key `MajdalusCreed`) is the same layout at 69k: one section per paragraph, each checked against fixed opening words, packed greedily to 25k pieces (`Part001_Para01-10.html`), the prompt listing each piece's paragraphs; for a commentary on the Creed its prompt files an article's "taken from [verse]" opening under that verse only when the exposition draws on the verse's words or image. |
| Selective, roman `<h2>CHAPTER IV</h2>` chapters each opening with an italic summary line, the body full of a transcriber's marks: page numbers `[[12]]` and `(p. 10)`, section numbers `[ii. 1]`, verse `<sup>3</sup>`, bracketed Scripture references `[Mt 5.44]` | `process_didascalia_commentary.py` (key `Didascalia`; a copy of Novatian's): the summary cut into the `<h2>`; every mark dropped by `_settle` (a run of marks and its spaces becomes one space, or nothing before closing punctuation), the references shown as `<sup>[ref: …]</sup>` hints; the translator's own bracketed words listed in `KEEP_BRACKETS` (load_work refuses if one is missing or a mark is left). |
| Hymns in ONE file, `<h2>Hymn N</h2>` + an italic melody rubric, numbered stanzas (one per source line: "N<br>", lines split by `<br>`, an italic "Response:" refrain), selective, titled per stanza | `process_ephrem_commentary.py` (key `EphremHaer2324`; a copy of Isidore's): one section per stanza (numbers checked 1..n per hymn against WORKS `hymns`), body = the lines one per line without the number; one piece per hymn; `chapter_title` gives "…, Hymn 24, Stanza 6" / "Stanzas 3-4"; the prompt makes WHOLE stanzas the unit and keeps the lines and refrain. |
| A chronicle with no chapters, only the print's page marks in the running text (`|17`, `|217 (1)`), a few topical `<h3>` titles and endnotes, selective, titled by page | `process_agapius_commentary.py` (keys `AgapUH1`, `AgapUH2`; a copy of Eusebius's History importer): one section per printed PAGE (text before the first mark is the page before it), the mark shown to the agent as `<sup>[p. N]</sup>` and dropped from the body with the note markers (`_settle`); `load_work` refuses a mark sequence that doesn't run +1 except the WORKS-listed jumps (`PAGE_JUMPS`) and corrects misprinted marks (`PAGE_FIXES`); titles "…, p. 25" / "pp. 25-26". Page marks fall mid-sentence, so pieces are cut only before a page that starts a paragraph, and never inside WORKS `keep_together` page runs (expositions crossing pages, found by a pre-run survey): check every candidate span against the piece list before the pilot. |
| A sermon collection, one Pearse file per sermon (each its own url and WORKS key), the editors' KJV passage or note between two copies of the title `<h2>`s, some sermons imported in full under one book, the rest selectively, titled plainly | `process_asterius_commentary.py` (keys `AstSermon1` … `AstSermon5`; Eusebius-in-Cappadocia's full section merged with Chrysostom's selective one): one section and one piece (`Sermon.html`) per sermon, WORKS `selective` per key; `load_work` cuts the preamble after the 4th `<h2>`, drops Pearse's "[Footnotes renumbered …]" line, unwraps markers inside a stray outer `<SUP>` (`WRAPPED_REF_RE`) and turns a marker glued to the next word into a space; the prompt is assembled from shared intro/tail parts and a FULL or SELECTIVE body. |
| Verse-by-verse commentary in ONE file, `<h2>Tome I (Daniel 1)</h2>` (one tome per chapter, the last spanning several), NO verse labels or section numbers, italic lemmas at paragraph starts and inside paragraphs, the Greek additions under another book | `process_theodoret_daniel_commentary.py` (key `TheoDan`; a copy of Ambrose's Luke importer, per-piece checks included): one section per paragraph, an `<h3>` label of ours ("Tome III, paragraph 12") shown to the agent; guesses per tome over that tome's verses in the Greek order (Daniel 3:1-23, Prayer of Azariah 1:1-68, Daniel 3:24-30; Bel 1-2 as `Daniel 14`), WORKS `own_books` + `guess_book`/`seq` (`works-keys.md`); START per tome; `load_work` refuses unless the paragraph counts per tome match. |
| Verse-by-verse commentary in ONE file, `<h2>Discourse 1 (Apocalypse 1:1–2:7)</h2>` + `<h3>Chapter N</h3>` whose first paragraph is the author's chapter title, NO verse labels, every lemma a WHOLE italic paragraph followed by plain comment paragraphs | `process_andreas_caesarea_commentary.py` (key `AndApoc`; a copy of Theodoret's Daniel importer): one section per LEMMA (the lemma paragraph and its comment up to the next lemma or chapter), not per paragraph, its heading a GUESSED verse range (`1:5-6 ¶D1.6`, F1 of stems over the discourse's KJV range, the windows chosen together by a DP so their starts never move backwards), so the Jerome lemma checks (LEMMA, LEMMA CUT, PLACEMENT?, LEMMA VERSES UNFILED) apply with WORKS `guessed`; the agent sees an `<h4>Discourse 1, lemma 6</h4>` label instead of the guess, and prompt 2's LEMMA/OUTSIDE legends explain the `¶D1.6` tag; chapter titles cut into the `<h3>`; translator's "[Editor's note: …]" labels cut by WORKS `strip` (each must match once); lemma counts per discourse checked; pieces pack whole discourses up to the cap. |
| One file per psalm, long psalms cut into pieces | `process_augustine_psalms_commentary.py` |
| Selective, chapters under `<h2>` (with or without summary lines) | `process_ambrose_hexameron_commentary.py` for an Ambrose treatise (key `AmbDeath`: `"kind": "chapters"`, `"selective": True`, `"book": None`, its prompt wording in `SELECTIVE_WORDING[work["wording"]]`, where optional `translation` and `dashes` override the defaults "a fresh translation from the Latin of Schenkl" and spaced em dashes (key `AmbNaboth`: McGuire 1927, unspaced dashes); roman `<h2>Chapter I.</h2>` with a period is fine); `process_cassian_commentary.py` (the original), `process_damascene_commentary.py`, `process_novatian_commentary.py`, `process_basil_spirit_commentary.py`, `process_augustine_grace_commentary.py`, `process_isaac_commentary.py` |
| Selective, one file per book, chapters/sections numbered at paragraph starts | `process_salvian_commentary.py`, `process_augustine_harmony_commentary.py`, `process_eusebius_history_commentary.py`, `process_augustine_trinity_commentary.py` (15 books, Arabic `Chapter N.—` with a `Preface` as chapter 0; section numbers may start at 2 or read "N.—"/"N.<sup>"); `process_jerome_jovinian_commentary.py` (keys `Jovin1`, `Jovin2`; a polemic quoting the opponent at length: an ABOUT paragraph per book naming the chapters that are his, not the father's; no `<h2>`s, chapter 1 found by its opening words (WORKS `first`) because the editor's introduction has its own "3. " list; `run_in` for a chapter number printed inside a paragraph) |
| Selective, one file per book (Pearse pages), one paragraph per bold section number `<b>12.</b>` (no chapters), italic rubric paragraphs before some sections, colophon and "[Selected footnotes…]" lines, unlinked note marks for the notes Pearse omitted | `process_eusebius_theophania_commentary.py` (keys `Theo1` … `Theo5`; a copy of Eusebius's History importer): one section per number (WORKS `rubrics` count checked; a rubric is cut from the body and shown in the next section's `<h2>`; an unnumbered paragraph joins the section before; `NUMBERING_OK` for printed gaps); `_marks` unwraps nested marks (`<SUP><sup><a…></a></sup><I> </I></SUP>`), turns linked marks into hints and other superscripts into settled gaps (refusing one holding a letter); titles "…, Book 4, Section 12" / "Sections 12-13". |
| Selective sermon collection in ONE file, `<h2>HOMILY IV</h2><i>title</i>`, section numbers "N. " that restart per homily and stand at paragraph starts or mid-paragraph (even mid-sentence, after a comma or dash), titled per homily and section | `process_macarius_egypt_commentary.py` (key `MacHom`; a copy of the Theophania importer): `_sections_of` finds each homily's numbers 1..n in order (`NUMBERING_OK` for printed gaps) and refuses one not after a sentence/clause end; `chapter_no` = 100 * homily + section, `chapter_title` gives "…, Homily 5, Section 12" and an impossible title across homilies; the homily title shown in its first section's `<h2>`; whole homilies packed, big ones cut evenly (`_balanced`); `_norm` closes spaces around dashes left by a dropped mid-sentence number. |
| Selective, one file per book, NPNF sections at paragraph starts with no `<h2>`s, each book opening with an OPPONENT's quoted chapter ("Faustus said:" … "Augustin replied:") that is never imported, titled per section | `process_augustine_faustus_commentary.py` (keys `Faustus1` … `Faustus33`; a copy of the Harmony importer): one section per section number (shown as `<h2>Section N</h2>`, the opponent's marked "FAUSTUS SPEAKING"), `load_work` refusing unless the opponent's sections are one run at the start; `chapter_title` returns an impossible title for a block touching one, so `--check` and the audit fail it. |
| Selective, bold chapter headings and a printed apparatus to drop | `process_eusebius_commentary.py` |
| Questions and answers | `process_basil_commentary.py` |
| Catechetical lectures, one file per lecture (each its own url and WORKS key), Arabic section numbers at paragraph starts, the read lesson before §1, conversion-debris `<blockquote>` tags, topic `<h2>`s between sections, selective, titled per section | `process_cyril_jerusalem_commentary.py` (keys `CyrJerCat00` = Procatechesis … `CyrJerCat23`; a copy of Gregory Nazianzen's): `<blockquote>` tags dropped, §1 found as the first "1. " paragraph (everything before it is heading matter), a topic `<h2>` after §1 refused unless it stands between two sections and shown as the next section's `<h3>`; `lecture_name` gives the titles ("Catechetical Lecture 19 (Mystagogical Lecture 1), Section 3"); `_norm` closes a transcription's space before punctuation, a closing quote and a run-on dash. |
| Letters, one file per letter | `process_athanasius_commentary.py`; many short letters packed into pieces: `process_basil_letters_commentary.py`; several letters in ONE file under one url (cut at bold "LETTER XIX." headings, a block's letter told by url + title prefix, a second translation for some letters): `process_ambrose_letters_commentary.py`; sermons packed likewise: `process_leo_commentary.py`; orations with section numerals at paragraph starts: `process_gregory_nazianzus_commentary.py`; one file per letter in several translations (NPNF, machine, others) with the CCEL fathers2 mirror's inline "[Ps. 45:10]" references shown as `[ref: …]` hints and dropped from the body, address lines as WORKS `head_paras`, `<h3>` divisions for question-letters: `process_jerome_letters_commentary.py` |
| A dialogue in ONE file, `<h2>BOOK N</h2>` books of "CHAPTER XII. Objection ..." / "Answer ..." paragraphs, objections and answers interleaved (two objections may share an answer), the translator's bracketed summaries in the father's voice imported, footnotes in a separate raw Pearse file, selective, titled per book and chapter | `process_macarius_commentary.py` (key `MacApocriticus`; a copy of Faustus's with Theophania's `_settle`/`_norm`): one section per chapter with a running `chapter_no`, the speaker checked against fixed answer/objection lists; headings, speaker labels and editorial paragraphs cut into `<h3>`s marked NOT TO IMPORT (each found exactly once); `chapter_title` impossible for a block touching an objection; pieces pack whole objection+answer groups. |
| An anthology of letters in ONE file (one url), `<h2>` groups and one `<h3>` per letter (numbered, or unnumbered with only an address), selective, titled per letter | `process_isidore_pelusium_commentary.py` (key `IsiPelLetters`; a copy of Timothy's): one section per letter, its `<h2>`/`<h3>` kept in the html the agent sees (so the pieces reassemble) but not in the body; `chapter_title` maps letters to "…, Letter N" or "…, To X" from fixed `NUMBERS`/`ROBERTS` lists that `load_work` checks the headings against; the prompt lists each letter's title. |
| One short treatise in ONE file, a translator's `<h2>Introduction</h2>` and `<h2>Appendix 1</h2>` around one titled `<h2>` whose chapters open with bold numbers `<b>3.</b>`, endnote markers `<sup><a href="#fnN">`, selective, titled per chapter, filed in a `Pseudo-<X>` folder | `process_pseudo_jerome_commentary.py` (key `PsJerLetter149`; a copy of the Didascalia importer, `FATHER = "Pseudo-Jerome"`, the url keeping the Writings-Database path): `load_work` keeps only the text between the title `<h2>` and the Appendix, splits on the bold numbers (dropped from the body, shown as `<h2>Chapter N</h2>`), and shows each note as a `[note: …]` hint cut to `NOTE_CHARS`, refusing unless the markers run consecutively and all pair with a note. |
| One treatise in ONE file with no headings, each chapter one `<br/><br/>` paragraph opening "N. ", `#fnN` footnotes (one on the `<h1>`), selective, titled per chapter | `process_hippolytus_commentary.py` (key `HipAntichrist`; a copy of pseudo-Jerome's): one section per paragraph, the number cut into an `<h2>` the agent sees, refusing a paragraph without the next number; pieces cut at fixed chapter joints (`CUT_BEFORE`) so a long quotation the agents may file as one block never crosses a piece. |
| One treatise in ONE file, the edition's chapter and section numbers inline in square brackets ("[VII.1]", "[2.]", chapters starting mid-paragraph), the manuscript's red rubrics as own paragraphs flagged by a note "In red in the manuscript.", `#fnN` footnotes, selective, titled per chapter | `process_methodius_olympus_commentary.py` (key `MethCibis`; a copy of Hippolytus's): one section per chapter, its number shown as an inline `<h2>` (so a block can run across a mid-paragraph chapter start), section numbers as `<sup>[section N]</sup>` hints, rubrics cut into `<h3>` hints marked NOT to import and checked against a fixed `RUBRICS` list; `load_work` refuses a chapter or section number out of sequence. |
| Several works in one file sharing one url | `process_aphrahat_commentary.py` (`block_is_mine`) |
| A glossary with no verses (names per book), imported as a CURATED selection: the session finds the candidates, the prompt shows them per piece as hints, one entry per block | `process_jerome_names_commentary.py` (`HebNames`; `locate_block` matches a block inside the list its title names, since entries recur verbatim across lists) |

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
  the source.
- Italics printed with inner spaces (`says Paul, <i> that I … myself </i>. And`) leave a space
  before the punctuation once the tags are stripped, which the agents rightly don't copy: move the
  spaces outside the tags in `load_work`, for the pieces and the body alike (Ambrose's
  `italic_spaces`), and refuse if a space before punctuation is left.
- Chapter summaries and the editor's chapter titles are cut from the body and shown in the `<h2>`
  the agent sees, or every block crossing them fails the check. Irregular ones (split italic runs,
  no italics, a last word outside the italics, running into italic text) each need handling: list
  the chapters whose opening doesn't fit the pattern, and make `load_work` refuse a chapter with no
  summary.
- Section and paragraph numbers are dropped from body and pieces; `load_work` requires them to run
  1..n (with an explicit list of exceptions), so a misprint or a lost heading surfaces. Bare numbers
  mid-sentence: cut only at a number continuing the chapter's sequence (prev < v <= prev+5), after
  surveying each chapter for misprints and numbers glued to the word before.
- Pearse transcriptions put spaces before punctuation, inside quotes and around dashes ("of God ;",
  "eyes ' as", "Galilee, --a", "above,— do"), which agents close up: let `_norm` close them up too, and normalise the source as one joined
  text, or a quote mark at a section boundary fails the verbatim check.
- Check NFC handling in the copy's `_norm` (`reference/source-proofreading.md`, *Greek*).

## Pieces

- Pack consecutive units greedily up to the cap (an even split leaves stray tiny pieces); a unit
  over the cap stands alone (very large chapters have imported fine). Use a cap of ~25k where most
  of the text is imported into several files. Truncate very long editors' notes in the hints.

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
