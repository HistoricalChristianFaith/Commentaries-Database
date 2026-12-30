# Preparing and proofreading the source

Read this in Phase 1 when the source isn't a clean, already-proofread file: an OCR'd text, a
fresh translation not yet checked against its original, footnotes or Greek to verify, an
unconverted page, or a work split over several Writings-Database files. Fix source errors in the
Writings-Database and commit them there without asking (SKILL.md rule 14: what that covers, what
stays the user's, the commit style). What needs the user's OK is marked below: merging files,
converting a full HTML document, a `collate-fathers` run, translating a missing passage.

**Before proofreading**
- **A work split over many files:** merge it (user's OK) into one standard-format file first
  (renumber the footnotes 1..k, check the visible text is the inputs joined), so the import has
  one url and one `WORKS` entry.
- **A full HTML document among fragments** (CCEL's marked-up edition: `<p class=…>` chapters, a
  note `<div>` after each paragraph): convert it (user's OK) to the fragment format, then
  word-diff body and notes against the old version. CCEL's footnote references there are the
  editor's and can still be misprinted.
- **An unconverted Pearse page:** the Writings-Database's `standardization/pearse_transform.py
  --file … --dry-run` says why it failed closed.
  - `fn-imbalance`, a note cited twice: convert with `transform_pearse()` directly and give the
    repeated ref `id="rN-2"`. Two runs of notes sharing numbers: renumber refs and defs 1..k in
    order first.
  - A `chapterno` section number at a paragraph start makes the whole paragraph its `<h2>`:
    split it back to `<h2>N.</h2>` and the text.
  - Word-diff the result against the raw page before committing, then tidy: Pearse's footer
    credit folded into the last note, an empty `<sup> </sup>` beside a marker (the word space it
    held), a line-break space before a marker that precedes punctuation.
- **Missing text:** a file of a many-file work can lack its last section or stop mid-sentence.
  Compare every file's section count and closing words with another copy of the print
  (newadvent's numbering, CCEL's text), and look for an author's prologue that no file holds.

**What to compare it with**
- **A file from the old CCEL "fathers2" mirror** (ANF/NPNF; hyphens for dashes, beta-code Greek,
  no "collate against print" commit in its `git log`): run the Writings-Database's
  `collate-fathers` skill on it first (user's OK; one lead agent per file of a multi-file work).
  Its lessons are in that skill's `VOLUMES.md`, *General*.
  - Pilot no part whose file a lead is still rewriting (its blocks go NOT VERBATIM and must be
    re-synced by hand). Afterwards re-check every fixed cut string (`moral_from`) and note
    quotation: the leads turn ASCII Greek and hyphen-dashes into Greek and em dashes.
  - A text of a few pages needs no run: word-diff it against the volume's ThML and scan OCRs
    already cached in the WDB's `standardization/collate/_cache/<vol>/`, rebuilding broken notes
    from the ThML.
  - A collection of many short files, or a file half raw OCR without notes, is quicker rebuilt
    whole from CCEL's ThML by a script (`build_leo_letters_from_ccel.py`), then word-diffed
    against several archive.org scans, reviewing differences where three or more agree (the OCR
    reads a note mark as a trailing "s").
    List scan-only runs of EVERY length: the longest, whole paragraphs that CCEL lacks too, are the
    easiest to filter out as footnotes. An agent reading page images can lose them
    after a few dozen crops: give each ~20, compared and noted down one at a time.
- **An OCR'd source with an authoritative transcription** (CCEL's NPNF pages): word-diff against
  it (tokenise both, `difflib`, map each difference back to an html offset so a fix keeps the
  markup). Strip CCEL's `<span class="pb">` first; reject its page-break word splits and own
  typos. Review every difference, stage the fixes in the scratchpad, re-diff, then write and
  commit. Then diff ours against both djvu OCRs of the print alone: where they agree against
  ours, CCEL shares the error. A fathers2 file can also have lost a whole closing section.
- **Another edition of the same translation** (Project Gutenberg's; the scan OCR of an earlier
  single-column edition) finds the errors CCEL shares, and whole lines lost from both, which a
  vote on neighbouring words can't see: word-diff against it and let the print's OCRs vote on
  each difference.
- **A Pearse translation released on archive.org** often has his own Word file in the item
  (`https://archive.org/metadata/<id>` lists it): convert it with `textutil -convert txt` and
  word-diff against that, the authoritative copy.
- **No transcription:** diff against archive.org scans of the print (drop running headers and
  hyphenated line ends; long scan-only runs are footnotes), then again against the CLEANER scan
  alone, since a noisy scan shares the source's misreads.
- **No other copy at all:** two read-only subagents proofread half the text each (exact unique
  snippet, correction, confidence); check each finding in context. When the original is online
  (First1KGreek has many Greek texts), give each its stretch of it: only that shows an uploader's
  interpolations and misread words that still make sense.
- **Only scans exist** (a page to be built from them): OCR the page images with two more engines (macOS
  Vision reads best), vote word by word, and find note marks from what the OCRs show between two words;
  then readers check every page against its image. The print's own Scripture index tests the import's coverage.
- **Votes:** count OCRs that share an origin as one (two scans of one printing; a later printing
  that shares fathers2's misreads), and read each doubtful reading on the page image: ThML has
  its own slips. Where every scan agrees with the source, it is the printer's own misprint:
  rule 14 says when to correct it (check CCEL, other editions or the original first).
- **"Checked against the print"** is no guarantee: diff such a transcription against the djvu
  text anyway.
- **Two-column OCR** interleaves its lines and hides slips from a linear diff: look up each word,
  and the punctuation after it, by its neighbouring words in the OCR instead.

**When the differences are mostly editorial** (fix only certain slips, keep the rest)
- A Pearse transcription may be MODERNISED (You for Thou, "near to" for "nigh unto", a footnote's
  "Lit." reading moved into the text): his edits stay. Fix OCR-like misreads, words doubled by
  his substitutions and orphan note marks.
- A Gutenberg-derived text can be a LATER revision of the print (the Summa's: American spellings,
  reworked references): keep its readings, even where it corrects the print, and fix only
  nonsense where both scans agree ("form God"). Don't drop digit-only differences as noise:
  convert the print's roman references to arabic and compare them.

**Sweeps for what a word diff can't see**
- Common misreads: shall/shalt, hut, arc, "1" for "I"; "THE WORD or GOD" (small-caps OF: grep
  capitals around a lower-case "or"); words not in `/usr/share/dict/words` ("helieveth").
- Italics, which the scans misread the same way: swap b/h and C/G in each word and see which form
  the text's own vocabulary prefers ("hare", "Gross" are real words, so no dictionary finds them).
- Page-break splits and specks: "con gratulated", "W hat", "a .field", "let ,the", margin line
  numbers ("of 5 these"). Search for single capitals and bare digits mid-sentence.
- Punctuation: a period or comma between lower-case words ("which is. absolute"), a missing space
  after it ("name,but"), a space between a note mark and the punctuation after it (`</sup> )`).
  Dashes typed as hyphens need a character-level alignment against CCEL. Quotes on the wrong side
  of their space (CCEL shares them): the odd ones of a paragraph open, the even ones close, so list
  every mark whose neighbours disagree. Read the agents' "kept as printed" lists after each run.
- Glued words: those CCEL shares ("ofthe") are words of ours that no scan's vocabulary holds;
  those CCEL splits vanish from a diff that skips hunks equal once spaces are removed, so list
  such hunks on their own.
- A note mark read as punctuation (Pearse: `reign" to`, `the cross, And`, `Lord .passed`): read
  the scans at a stray quote, a comma before a capital, a period before a lower-case word. The
  print's line-start quote marks can also survive inside a quotation (`against the "Lord, of`).
- Text run twice after a nested note mark (Pearse: `<i>X</i> <i>X</i>`, a whole verse): search
  for adjacent repeated word runs.
- Fractions run into their number (fathers2: "3651/4" for 365¼): grep `[0-9][1-9]/[248]`.
- References to a chapter beyond the book's length ("Eccles. xx. 7" for Ecclus.): every scan and
  CCEL can share the misprint.
- A lost paragraph break: it can show up only at `--check`, CCEL can share it, and checks that
  collapse whitespace can't see it. For a short text, compare the paragraphing with the page images.

**Translations**
- **A fresh translation:** compare it with its original section by section (note markers, length
  ratio, notes' references), then two read-only subagents proofread half each against the
  original for substantive errors. A machine translation can drop whole passages silently: a
  chunk whose length ratio falls well below the rest hides one (have it translated, user's OK).
- **One without paragraphs or marked lemmas:** align it with the original sentence by sentence
  (length, then a dictionary learned from the text) to get the paragraphs, lemmas and omissions,
  and give the proofreaders interleaved sheets.
- **A passage the translator left in Latin** (some ANF chapters): translate it (user's OK) from
  the Greek, not from the Latin version, and have a second reader check it against the Greek.

**Footnotes**
- Check that markers and notes pair 1..n, and that each note's reference matches the words
  before its marker (score at shift 0 and ±1..6, per file and per run of ten markers). A one-note
  swap doesn't move the score, so compare with an authoritative copy too; CCEL swaps notes as
  well, so read the text before a marker before moving its note.
- The low scorers are often the editor's misprinted references: correct one whose intended verse
  the quoted wording makes certain, and name in the WORKS notes any that is less than certain (a
  loose or deliberate reference).
- fathers2 NPNF files inline the reference notes as "[Ps. 45:10]": compare their positions, counts
  AND texts with CCEL's ThML notes. A whole letter's can sit one note late, runs can be missing,
  and matching counts can hide notes that belong elsewhere. Realign or rebuild them from the
  ThML, keeping the text unchanged.
- Text can cross into the notes at a page break: look for stray text at the end of notes, for
  paragraphs ending without punctuation, and for a note run into the body after a bare
  `<sup>b</sup>` (list every `<sup>` that isn't a linked marker).
- Notes rebuilt from the ThML bring in CCEL's own departures from the print (a changed or dropped word,
  a wrong page number, lost commas): vote them against the scans too, like the body.
- Repeated note references carry their own ids (`id="r18-2"`): make sure the marker regex catches
  them, and compare the body with the visible text using a LOOSER regex than the importer's (the
  reassembly check uses the importer's own and can't see this).

**Greek**
- CCEL's NPNF ThML can type the Greek of notes in a legacy font (`‡π™λαβεν` for ἀπέλαβεν: ‡ ἀ, ™ έ,
  € ά, ž ἔ, › ἑ, ˆ ἄ, ƒ ἁ, š ὲ, ‚ ᾶ, ‹ ᾳ, Ž ᾷ, œ ἕ beside Greek): map it when rebuilding notes,
  checked against any beta code.
- Check `unicodedata.is_normalized` on the UNESCAPED text: Pearse pages hold Greek as numeric
  entities (`&#x1F73;`), which pass on the raw html, and agents retype oxia forms (U+1F73) as
  tonos (U+03AD). An importer whose `_norm` NFC-normalizes both sides (those that `import
  unicodedata`; grep `scripts/`) doesn't mind. Jerome's commentary importer and the older copies
  report NOT VERBATIM: normalize the source (rule 14) or teach that `_norm` to.
