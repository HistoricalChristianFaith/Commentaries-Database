# WORKS keys

Read this when writing or changing a `WORKS` entry (Phase 1, step 1) and the work needs more
than the four basic keys. Every importer has its own `WORKS` dict; the audit and
`import_checks.py` load every `process_*_commentary.py` and use the one whose `WORKS` holds the
work key, so a key must not be in two importers. "Reader" says which script acts on the key;
a key set in an importer that its reader doesn't consult does nothing.

| Key | Reader | What it does |
|---|---|---|
| `html` | every importer | The source file, relative to the Writings-Database root (`"Jerome/Commentary on Haggai.html"`). |
| `book` | Jerome's and the verse-commentary copies; audit, `import_checks.py`, `piece_review.py` | The KJV book (a name from `book_names.json`). `None` for a selective work. Jerome's importer also finds BASE by it ("remove old <father> on <book> import"). |
| `source_title` | every importer, audit | The title every block carries (a selective work's blocks add the unit: see `reference/selective.md`). |
| `notes` | every importer; `import_checks.py notes` | Prose injected into every piece's prompt (Phase 1, step 6). |
| `strip` | the importers that read it (grep `"strip"` in `scripts/`) | Regexes `load_work` removes from the sections (not the preamble): editorial marks the user wants left out (Migne brackets, edition section numbers, an edition's note). The pieces, `--check`, the audit and `import_checks.py` then all see the same text. Make each rule refuse to run if it matches nothing, and say in the notes that the full source html still has them. |
| `stale_files` | `--check` of the importers that read it (grep `scripts/`) | Old-translation files that must be gone after the run. |
| `pack_chars` | Jerome | Packs whole chapters greedily into pieces up to this size (`Part001_Ch01-03.html`) instead of one piece per chapter: for many short chapters. |
| `attach_next` | Jerome; audit; `piece_review.py` | Headings of lemma-only sections whose exposition is in the next section: each goes into that section's piece, so one agent sees both. Tell the agents in the notes to join the two in one block. The audit still lists `LEMMA [<next heading>]` among its problems; `piece_review.py` reclassifies it as INFO "(expected: joined to the lemma-only section before it)" when a block from the lemma-only section runs past the next lemma. Prefer this to merging blocks by hand after a piece boundary. |
| `lemma_formula` | audit, `import_checks.py boundaries` | A regex for a lead-in before the italic lemma ("Then there follows <i>…</i>"), so the lemma check accepts it. |
| `chapter_re`, `lemma_paragraphs` | Jerome (`chapter_re`); audit and `import_checks.py` (`lemma_paragraphs`) | Chapter-headed works (Matthew, Jeremiah): the `<h2>` headings are chapters and each paragraph opens with its own lemma. Rules 3 and 4 then apply per paragraph, and `audit --headings` lists every paragraph's guessed verse ("LOW" = weak match). A chapter is one section, so it is never cut: a long chapter makes one big piece (fine). The guesses are weak where a lemma quotes a long passage, so expect OUTSIDE HEADING flags there. |
| `bold_lemmas` | audit, `import_checks.py` | The lemma is the whole first paragraph, a bold one (Berengaudus). |
| `intro_lemmas` | audit, `import_checks.py` | A formula before the italic lemma ("When he says:"), and no verse headings (Augustine's Propositions on Romans). |
| `label_sections` | audit | Sections are the translator's bare verse numbers in the running text; a block may run on over one into the next verse (Theodoret). |
| `homily` | audit; Ambrose's Hexameron importer | One section per sermon, no lemma: the audit skips the lemma and placement checks and checks a START per sermon (a `cont` section, a homily's later chapter, needs none). |
| `guessed` | audit (`--headings`), `import_checks.py` (`continuity`, `boundaries`) | No verse labels anywhere: the sections' headings are `load_work`'s guesses (`C:V ¶<place>`, with a `score`); `--headings` lists them with weak ones marked, `continuity` reports backward steps, `boundaries` lists only lemma-only paragraphs and piece openings (Ambrose on Luke). |
| `nonverse` | Ambrose's Luke importer | `{(book, section): label}`: paragraphs the user decided to skip (a closing note): non-verse sections, so the audit reports them SKIPPED instead of a HARD GAP. |
| `own_chapter` | audit | One work explaining several psalms (chapters) of one book: a block is the book's own only in the files of the chapter its text comes from (the section's `book_no`); a block under another psalm is a cross-reference (xref checks, no OVERLAP with the own placement). Ambrose's Twelve Psalms. |
| `own_books` | audit, the importer's `--check` | A work whose own text is filed under more than one book (Theodoret's Daniel: Theodotion's Daniel 3:24-90 under `Prayer of Azariah 1_N`): a block in any of the listed books is the work's own (coverage, OVERLAP), not a cross-reference. A guessed section in another of those books carries `guess_book` (its OUTSIDE HEADING is compared only in that book's files) and `seq`, its place in the work's own verse order (`continuity` orders by it, since `C:V` alone can't). |
| `far_own` | audit | A block filed more than `FAR_VERSES` verses from its section's heading normally counts as a cross-reference (no OVERLAP with the own placement, xref checks, no coverage); with `far_own` it stays the book's own. For notes at a chapter's end on verses far back in it (Aquinas's collations on Jeremiah). With `"unless_copied"` only a far block whose text has no copy near the passage counts as the book's own: for homilies that go back over distant chapters (Chrysostom on Genesis), or a Septuagint order that moves verses (Jeremiah 23:7-8 after 23:40). |
| `psalm_neighbour_ok` | audit | Files whose PSALM NEIGHBOUR line was checked by wording and is a false positive: printed as "checked, kept", not a problem (so it doesn't abort a run). |
| `keep_whole` | Ambrose's Psalms importer | `{psalm: N}`: no piece cut before §N+1 of that psalm (Psalm 1's prologue §1-12 stays in one piece). |
| `parts` | Ambrose's Hexameron importer; audit, `--check` | A treatise whose parts need different treatment: runs of `(book, chapter)` each with a `mode` ("selective"/"full"), the part's Scripture `book`, its `wording` and `notes` (WORKS `notes` is their concatenation, for `import_checks.py notes`), optional `own_chapters`; a `passages` value may name its book. Pieces never cross a part; a selective part is skipped by `--check`'s probes and the audit's coverage and START. |
| `selective` | audit | The audit branches to `selective_main` (`reference/selective.md`). Set by every selective importer. |
| `small_block` | audit (selective mode) | The "small block" threshold (default 250). |
| `chapter_titles`, `books` | Ambrose's Hexameron importer; audit (`chapter_titles`) | Titles per chapter, "…, Chapter N" / "Chapters N-M", checked by `--check` and the audit; with `books`, "…, Book N, Chapter M" for chapters numbered per book. |
| `kind` | the importers that read it (grep `scripts/`) | Picks work-specific parsing or prompt wording inside one importer (e.g. `"chapters"` with `CHAPTERS_WORDING`). |
| others | their importer only | `label`, `latin_psalm`, `number`, `passage(s)`, `work_ref`, `drop_paras`, `cut_from`, `head`, `gaps`, `one_chapter`, `intro_label`, `skip`, `exclude`, `epilogue`, `rubrics`, `candidates`, `split_chars`, `wording`, `para_dot`, `para_chapter`, `unnumbered`, `drop`, `italic_spaces`, `single`, `first_verse`, `skip_sections`, `untitled_intro`, `section_runs`, `intro_last`, `full_last`, `hymns`, `head_paras`, `keep_together`, `repeats`: read that importer's docstring, `load_work` and its existing entries. |

Module-level hooks, not keys: `locate_block(work, c, q, source, offs)` (the audit's selective
mode and `--check` use it to find a block's text where plain search would give a false
MULTI-MATCH; Jerome's *On Hebrew Names*) and `block_is_mine(work, c)` (several works in one file
sharing one url; Aphrahat, Chrysostom on Genesis; read by both audit modes; `import_checks.py oldranges` uses it too).
