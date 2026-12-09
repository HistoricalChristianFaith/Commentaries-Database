# Old blocks: surveying, identifying, deleting, comparing

Read this in Phase 1 (step 5) when the old blocks are more than this work's url (url-less
excerpts, `#anchor` or other-site urls, titles that don't name the work, blocks of uncertain
origin), and in Phase 5 when `import_checks.py oldranges` lists misses to judge.

**Surveying**
- Old blocks come as this url, `#anchor` variants, newadvent urls (often the same translation),
  Google Books urls, and url-less ACCS excerpts under many title spellings (titled e.g.
  "COMMENTARY ON EZEKIEL 11:34.1-31"), some untitled, some OCR-garbled, some under the work's
  volume title (FC's *Exegetic Homilies* for the Hexaemeron), plus strays by other authors
  misfiled under the father. Survey every title form, and search the url-less text for the
  work's name.
- A work split out of an anthology file into its own Writings-Database file: its old import sits
  under the ANTHOLOGY's url, its titles shared with the anthology's other works. Pick those blocks
  by text (overlap with each `<h2>` section of the anthology) in a scratch script on
  `delete_commentaries.split_blocks`, with its round-trip check: url + title can't separate them.

- Search every father's folder, in both repos, for the work's title and opening words: the same translation can sit under its other attributed author (the Acta Archelai under Hegemonius), with old blocks of its own; removing the copy is the user's call.

- Old excerpts can carry ANOTHER work's url: ACCS excerpts of a sermon collection given the url of a
  different translation of the same sermons, or of a later author who quotes them (Rabanus Maurus).
  Search every block of the father (and other urls) for the work's sermon numbers, in both numberings
  ("SERMON 93.5" Benedictine, "SERMON 68 (118)" NPNF), and for verbatim runs of the source; keep the
  other collection's own text, which a probe of its file finds.

- Before asking to delete, see how old the blocks' text is (`git log -S'<url part>' -- <Father>`, then compare with an earlier commit): what a task line calls an old import may have been rewritten since by the user's own cleanups, which is theirs to weigh.

**Identifying**
- Identify each excerpt by its text, not its title: a rarity-weighted word overlap (windowed for
  long works) against every section of the father's works, then read the low scorers and every
  title/text disagreement. Different translations score low, and unrelated passages 0.3–0.5, so for
  loose paraphrases let the filing book or read-only judges decide. For an abridged edition, judge
  SAME / PARTIAL / ABSENT and keep excerpts of passages the edition lacks; keep excerpts of
  untranslated parts and of other works. Sweep every url-less block for verbatim 8-grams of the
  source too (an old copy of the same translation under "TO JEROME" or "Letters, Letter 164"
  escapes a title rule), and match an excerpt on its distinctive words before deleting it: the
  edition may only summarise the passage (a letter quoting another the selection omits).
- Url-less ACCS excerpts (taken from FC prints) matching a source "of unknown origin" nearly
  verbatim, with its chapter.section numbering, mean the source IS that in-copyright print
  (Chrysostom's Against the Jews was Harkins's FC 68): tell the user before importing.

**Deleting**
- Delete by url, `--title-prefix`, `--titles-file` (exact titles: one may be a prefix of
  another; check no excerpt of another work shares one) or `--file-prefix` (a title shared by two
  works); an untitled block by hand, after checking the file. Bring every stray to the user.
- Make every deletion part of the ONE deletion commit (BASE): `import_checks.py oldranges` reads
  the old import as the blocks deleted in BASE (parsed at `BASE^`), so a block deleted in another
  commit is invisible to it.

**Comparing after the import** (Phase 5)
- `import_checks.py <Work> oldranges <BASE>` compares the old verse RANGES with the new blocks'
  parsed ranges (not filenames). It prints the verses only the old import covered (per old file
  in the book or in a new cross-ref file), the old blocks in other files (old cross-references
  the new import didn't make, or strays deleted with it), and old filenames that aren't KJV
  verses (read those by hand). Paste its output into the review.
- A work imported under several WORKS keys (one per book or file) after ONE deletion commit: each key's
  `oldranges` reads every block deleted in BASE as its old import but compares it with that key's new
  blocks only. The real misses are the files in EVERY key's list (intersect them), less blocks filed by
  hand; or compare each old verse with all the work's new blocks in a scratch script.
- Judge every miss: genuine (a real exposition of that verse the import left out, or a range
  narrowed too far), covered (at a neighbouring verse, under the right number where the old
  file was misnumbered), or passing (a proof-text). With many misses, have read-only subagents
  judge them. Bring the genuine ones to the user, add them from the source (check the end
  punctuation), then restore source order (`import_checks.py <Work> order`; `--fix-order BASE`
  in the importers that have it).
- In a selective work, most misses turn out to be on the agents' left-out lists (chains of
  proof-texts, a verse used as one instance within the exposition of another).
