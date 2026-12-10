# Preparing and proofreading the source

Read this in Phase 1 when the source isn't a clean, already-proofread file: an OCR'd text, a
fresh translation not yet checked against its original, footnotes or Greek to verify, an
unconverted page, or a work split over several Writings-Database files. Fix source errors in the
Writings-Database and commit them there without asking (SKILL.md rule 14: what that covers, what
stays the user's, the commit style); a merge of files and a `collate-fathers` run still need the
user's OK.

**Before proofreading**
- A work split over many Writings-Database files: with the user's OK, merge it into one
  standard-format file first (renumber the footnotes 1..k, check the visible text is the inputs
  joined), so the import has one url and one `WORKS` entry.
- A full HTML document among fragments (a page restored from CCEL's marked-up edition, `<p class=…>` chapters, a note `<div>` after each paragraph): with the user's OK, convert it to the fragment format first and word-diff body and notes against the old version; CCEL's footnote references there are editor's and can still be misprinted.
- An unconverted Pearse page: the Writings-Database's `standardization/pearse_transform.py --file …
  --dry-run` says why it failed closed. A note cited twice fails it as `fn-imbalance`: convert
  with `transform_pearse()` directly, give the repeated ref `id="rN-2"`, and
  word-diff the result against the raw page before committing it. Then tidy what the converter leaves: Pearse's footer credit folded into the last note, empty `<sup> </sup>` beside markers (the word space they held), and a line-break space before a marker that precedes punctuation. A page whose two runs of notes share numbers (refs and defs alike) fails it the same way: renumber both 1..k in order first. A `chapterno` section number at a paragraph start makes the whole paragraph its `<h2>`: split it back to `<h2>N.</h2>` and the text.

**Against an authoritative copy**
- A file from the old CCEL "fathers2" mirror (ANF/NPNF; hyphens for dashes, beta-code Greek, its
  `git log` shows no "collate against print" commit): run the Writings-Database's `collate-fathers`
  skill on it first (one lead agent per file for a multi-file work), with the user's OK. Its own
  lessons (prep's quirks, the backtick pre-filter, errors shared with CCEL, an NFC check after the
  build) are in that skill's `VOLUMES.md`, *General*. A short one (a few pages) needs no run: word-diff it against the volume's ThML and scan OCRs
  already cached in the WDB's `standardization/collate/_cache/<vol>/`, rebuilding broken notes from the ThML. Pilot no part whose file a lead is still rewriting: its blocks
  go NOT VERBATIM and must be re-synced by hand; and re-check every fixed cut string (`moral_from`) and note quotation after it, since the leads turn ASCII Greek and hyphen-dashes into Greek and em dashes. A collection of many short files (Leo's
  165 letters) is quicker rebuilt whole from CCEL's ThML by a script kept in `scripts/`
  (`build_leo_letters_from_ccel.py`), then word-diffed against several archive.org scans,
  reviewing differences where three or more agree (the OCR reads a note mark as a trailing "s").
  So is one file whose fathers2 text is half raw OCR without notes (Augustine's Letters). Count
  OCRs that share an origin as one vote (two scans' OCRs of one printing; a later printing that
  shares fathers2's misreads), and read each doubtful reading on the page image: ThML has its own slips.
- An OCR'd source with an authoritative transcription (CCEL's NPNF pages): word-diff against it
  (tokenise both, `difflib`, map each difference back to an html offset so a fix keeps the file's
  markup). Strip CCEL's `<span class="pb">` first and reject CCEL's page-break word splits and own
  typos. Review every difference, stage the fixes in the scratchpad, re-diff, then write and
  commit them (rule 14). Then word-diff ours against both djvu OCRs of the print alone: where the two agree against
  ours, CCEL shares the error ("let the point out" for "let me"), and a fathers2 file can have lost a whole closing section.
- An independent transcription of another edition of the same translation (Project Gutenberg's; archive.org mirrors it) finds
  the errors CCEL shares: word-diff against it and let the print's OCRs vote on each difference. The scan OCR of an earlier single-column edition works
  as well, and finds whole lines lost from ours and CCEL's alike, which a vote on neighbouring words can't see.
- With no transcription, diff against archive.org scans of the print (drop running headers and
  hyphenated line ends; long scan-only runs are footnotes), then a second pass against the CLEANER
  scan alone, since a noisy scan shares the source's misreads. Where every scan agrees with the
  source, it is the printer's own misprint: correct it when it is obvious and the intended word
  is certain (as for Ambrose's Letters; check how CCEL, other editions or the original read it),
  and keep it as printed if there is any doubt. A pattern sweep
  (shall/shalt, hut, arc, "1" for "I") finds what the diff misses, as does a sweep of the italics
  for b/h and C/G swaps the text's own vocabulary prefers ("hare", "Gross"): the scans' OCR
  misreads italics the same way, so the diff can't see them. Check the bodies' words against
  `/usr/share/dict/words` too: it finds slips both scans share ("helieveth", the print's "depised").
- A Pearse translation released on archive.org often has his own Word file in the item (`https://archive.org/metadata/<id>` lists it): convert it with `textutil -convert txt` and word-diff against that, the authoritative copy.
- A Pearse transcription may be MODERNISED ("I have also removed Thou and Thee": You for Thou, "near to" for "nigh unto", "is right for" for "behoves", a footnote's "Lit." reading moved into the text): the scan diff is then mostly his edits, which stay; filter them out and fix only slips (OCR-like misreads, doubled words his substitutions made, orphan note marks).
- A Gutenberg-derived e-text can be a LATER revision of the print you diff it against (the Summa's: American spellings, "Objection" for "Obj.", reworked references, revised wording): a diff then shows mostly editorial differences. Fix only the slips whose intended word is certain (nonsense in ours where both scans agree: "For it" for "if", "form God", a dropped "be"), and keep the revision's own readings, including where it corrects the print. Don't drop digit-only differences as noise: convert the print's roman references to arabic and compare them, or misnumbered references ("Jn. 4:14" for the print's "Jo. v. 14") pass unseen.
- Sweep the inline references for a chapter beyond the book's length ("Eccles. xx. 7" for Ecclus.): misprints every scan and CCEL share escape the diff.
- With neither, two read-only subagents proofread half the text each (exact unique snippet,
  correction, confidence); check each finding in context. When the original is online
  (First1KGreek on GitHub has many Greek texts), give each agent its stretch of it: only that shows an
  uploader's interpolations and misread words that still make sense.
- A word diff can't see stray punctuation between words ("which is. absolute", "race of, men",
  "name,but"): sweep for a period or comma between lower-case words, a missing space after
  punctuation and a space between a note mark and the punctuation after it (`</sup> )`), and read the agents' "kept as printed" lists after each run. Glued words that CCEL shares
  ("notthe", "ofthe") show up as words of ours that no scan's vocabulary holds; those CCEL splits ("andsome") vanish from a diff that skips hunks equal once spaces are removed: list such hunks on their own.
- In fathers2 NPNF files the Scripture-reference footnotes are inlined as "[Ps. 45:10]": check their
  positions against CCEL's ThML notes (the words before each reference vs the note there), since a whole letter's
  references can sit one note late, and whole runs of notes can be missing (compare the counts) or belong elsewhere
  (matching counts can hide the Preface's notes prepended to Homily 1's: compare the texts); realign or rebuild
  them from the ThML note positions, keeping the text unchanged.
- A word diff can't see punctuation: dashes typed as single hyphens and quotes on the wrong side of
  their space need a character-level alignment against CCEL, and a lost paragraph break shows up
  only at `--check` (CCEL can share it, and a check that collapses whitespace can't see it: for a
  short text, compare the paragraphing with the page images). fathers2 also runs fractions into their numbers ("3651/4" for 365¼): grep
  `[0-9][1-9]/[248]`.
- A passage the translator left in Latin (ANF prints some chapters so): with the user's OK, translate it from the Greek, not from the Latin version, and have
  a second reader check it against the Greek.
- A fresh translation: compare it with its Latin section by section (note markers, length ratio,
  notes' references), then two read-only subagents proofread half each against the Latin for
  substantive errors. One without paragraphs or marked lemmas: align it with the original sentence by sentence
  (length, then a dictionary learned from the text) to get the paragraphs, lemmas and omissions, and
  give the proofreaders interleaved sheets. A machine translation can drop whole passages silently: a
  chunk whose English/original length ratio falls well below the rest hides one (have them translated, with the user's OK).
- A transcription said to be checked against the print can still hold page-break splits ("con gratulated", "W hat"), stray scan specks ("a .field", "let ,the") and margin line numbers ("of 5 these"): diff it against the archive.org djvu text anyway, and search for single capitals and bare digits mid-sentence. Two-column OCR interleaves its lines and hides slips from a linear diff: look up each word, and the punctuation after it, by its neighbouring words in the OCR instead.
- A work spread over many files can lose a file's last section or stop mid-sentence (six of the
  Catechetical Lectures' files lacked their final section): compare every file's section count
  and closing words with another copy of the print (newadvent's numbering, CCEL's text) in Phase 1; check
  too for an author's prologue to the series that no file holds (the 1 John Homilies' was in none).
- A transcription can move a paragraph's last words into a footnote at a page break: look for
  stray text at the end of notes and for paragraphs ending without punctuation. The reverse too:
  a note's text run into the body after a bare `<sup>b</sup>`: list every `<sup>` that isn't a linked marker.
- A Pearse page can print a run twice right after a nested note mark (`<i>X</i> <i>X</i>`, a whole
  verse repeated): search every file for adjacent repeated word runs; the scan diff shows them
  only as source-only runs.
- A Pearse OCR can read a note mark as punctuation (`reign" to`, `the cross, And`, `Lord .passed`): read the scans where
  our text has a stray quote, a comma before a capital or a period before a lower-case word. It also keeps the print's line-start quote marks inside a quotation (`against the "Lord, of whom`): look for a quote mark before a mid-sentence word.
- An OCR'd small-caps phrase loses its "OF" to "or" ("THE WORD or GOD"): grep capitals around a
  lower-case "or".

**Footnotes**
- Check that markers and notes pair 1..n, and that each note's reference matches the words
  before its marker (score at shift 0 and ±1..6, per file and per run of ten markers; a one-note
  swap doesn't move the score, so compare with an authoritative copy as well). CCEL swaps notes
  too: read the text before a marker before moving its note. The low scorers are often the
  editor's misprinted references: correct one whose intended verse is certain (the wording
  quoted settles it), and name in the notes any that is less than certain (a loose or
  deliberate reference, as Hippolytus's "Rev. xi. 3" pointing to the 1260 days).
- Repeated note references carry their own ids (`id="r18-2"`): make sure the marker regex catches
  them, and compare the body with the visible text using a LOOSER regex than the importer's (the
  reassembly check uses the importer's own and can't see this).

**Greek**
- CCEL's NPNF ThML can type the Greek of notes in a legacy font (`‡π™λαβεν` for ἀπέλαβεν: ‡ ἀ, ™ έ, € ά, ž ἔ,
  › ἑ, ˆ ἄ, ƒ ἁ, š ὲ, ‚ ᾶ, ‹ ᾳ, Ž ᾷ, œ ἕ beside Greek); map it when rebuilding notes, checked against any beta code.
- Check `unicodedata.is_normalized` on the UNESCAPED text: Pearse pages hold Greek as numeric entities (`&#x1F73;`), which pass on the raw html. Oxia forms (U+1F73) get retyped as tonos (U+03AD) by the
  agents. The verbatim checks (`--check`, the audit, `piece_review.py`) compare through the
  importer's `_norm`: in the copies that `import unicodedata` (grep `scripts/`) it NFC-normalizes
  both sides; in Jerome's commentary importer and the older copies it does not,
  so a non-NFC source there shows up as NOT VERBATIM wherever an agent retypes the Greek:
  normalize the source (rule 14) or teach that importer's `_norm` to.
