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
- An unconverted Pearse page: the Writings-Database's `standardization/pearse_transform.py --file …
  --dry-run` says why it failed closed. A note cited twice fails it as `fn-imbalance`: convert
  with `transform_pearse()` directly, give the repeated ref `id="rN-2"`, and
  word-diff the result against the raw page before committing it.

**Against an authoritative copy**
- A file from the old CCEL "fathers2" mirror (ANF/NPNF; hyphens for dashes, beta-code Greek, its
  `git log` shows no "collate against print" commit): run the Writings-Database's `collate-fathers`
  skill on it first (one lead agent per file for a multi-file work), with the user's OK.
  prep refuses a file whose first version's header lacks `fathers2/<VOL>/` (the 2024 "augustine part 1"
  import of NPNF1-1, though its links show `npnf1-01-NN.htm`): call `prep.main()` from a scratch script
  with `detect_vol` patched, with `--vol` and `--scan`, and set the leaf ranges by hand. After the build,
  check `unicodedata.is_normalized('NFC', …)`: notes rebuilt from ThML can carry oxia Greek.
- A fathers2 file with backtick opening quotes (`` `word ``): most of analyze's hunks are only that (CCEL drops the
  opening quote). Drop those from the packets before launching adjudicators and settle them with one hand fix per
  file (backtick → '); check the leftover text-only hunks first. It cut one work's review items by ~80%.
- collate-fathers diffs against CCEL, so it can't see errors CCEL shares with ours ("it has" for "it is", a
  dropped "a", a stray period, a heading's note mark moved to its end); its reviewers catch some near their
  sampled items. After building, word-diff the text against BOTH djvu OCRs of the print: a reading the two
  agree on against ours is a shared error to check in the page image.
- An OCR'd source with an authoritative transcription (CCEL's NPNF pages): word-diff against it
  (tokenise both, `difflib`, map each difference back to an html offset so a fix keeps the file's
  markup). Strip CCEL's `<span class="pb">` first and reject CCEL's page-break word splits and own
  typos. Review every difference, stage the fixes in the scratchpad, re-diff, then write and
  commit them (rule 14).
- With no transcription, diff against archive.org scans of the print (drop running headers and
  hyphenated line ends; long scan-only runs are footnotes), then a second pass against the CLEANER
  scan alone, since a noisy scan shares the source's misreads. Where every scan agrees with the
  source, it is the printer's own misprint: correct it when it is obvious and the intended word
  is certain (as for Ambrose's Letters; check how CCEL, other editions or the original read it),
  and keep it as printed if there is any doubt. A pattern sweep
  (shall/shalt, hut, arc, "1" for "I") finds what the diff misses.
- A Pearse translation released on archive.org often has his own Word file in the item (`https://archive.org/metadata/<id>` lists it): convert it with `textutil -convert txt` and word-diff against that, the authoritative copy.
- A Pearse transcription may be MODERNISED ("I have also removed Thou and Thee": You for Thou, "near to" for "nigh unto", "is right for" for "behoves", a footnote's "Lit." reading moved into the text): the scan diff is then mostly his edits, which stay; filter them out and fix only slips (OCR-like misreads, doubled words his substitutions made, orphan note marks).
- A Gutenberg-derived e-text can be a LATER revision of the print you diff it against (the Summa's: American spellings, "Objection" for "Obj.", reworked references, revised wording): a diff then shows mostly editorial differences. Fix only the slips whose intended word is certain (nonsense in ours where both scans agree: "For it" for "if", "form God", a dropped "be"), and keep the revision's own readings, including where it corrects the print.
- With neither, two read-only subagents proofread half the text each (exact unique snippet,
  correction, confidence); check each finding in context.
- A word diff can't see stray punctuation between words ("which is. absolute", "race of, men",
  "name,but"): sweep for a period or comma between lower-case words and a missing space after
  punctuation, and read the agents' "kept as printed" lists after each run.
- In fathers2 NPNF files the Scripture-reference footnotes are inlined as "[Ps. 45:10]": check their
  positions against CCEL's ThML notes (the words before each reference vs the note there), since a whole letter's
  references can sit one note late; realign from the ThML note positions, keeping the text unchanged.
- A word diff can't see punctuation: dashes typed as single hyphens and quotes on the wrong side of
  their space need a character-level alignment against CCEL, and a lost paragraph break shows up
  only at `--check`.
- A fresh translation: compare it with its Latin section by section (note markers, length ratio,
  notes' references), then two read-only subagents proofread half each against the Latin for
  substantive errors.
- A transcription said to be checked against the print can still hold page-break splits ("con gratulated", "W hat"), stray scan specks ("a .field", "let ,the") and margin line numbers ("of 5 these"): diff it against the archive.org djvu text anyway, and search for single capitals and bare digits mid-sentence.
- A work spread over many files can lose a file's last section or stop mid-sentence (six of the
  Catechetical Lectures' files lacked their final section): compare every file's section count
  and closing words with another copy of the print (newadvent's numbering, CCEL's text) in Phase 1.
- A transcription can move a paragraph's last words into a footnote at a page break: look for
  stray text at the end of notes and for paragraphs ending without punctuation.
- A Pearse page can print a run twice right after a nested note mark (`<i>X</i> <i>X</i>`, a whole
  verse repeated): search every file for adjacent repeated word runs; the scan diff shows them
  only as source-only runs.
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
- Check `unicodedata.is_normalized`. Oxia forms (U+1F73) get retyped as tonos (U+03AD) by the
  agents. The verbatim checks (`--check`, the audit, `piece_review.py`) compare through the
  importer's `_norm`: in the newer copies (those that `import unicodedata`: Ambrose's Hexameron,
  Aphrahat, Athanasius, Augustine's Grace/Harmony/Psalms, Basil's Rules/Hexaemeron/Letters/Spirit,
  Damascene, Eusebius's History, Gregory, Isaac, Jerome's *Hebrew Names*, Leo, Novatian, Salvian)
  it NFC-normalizes both sides; in Jerome's commentary importer and the older copies it does not,
  so a non-NFC source there shows up as NOT VERBATIM wherever an agent retypes the Greek:
  normalize the source (rule 14) or teach that importer's `_norm` to.
