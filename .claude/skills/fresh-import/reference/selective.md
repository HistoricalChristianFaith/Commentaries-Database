# Selective works

Read this when Phase 0 finds a work with no verse sections (a treatise, dialogue, sermons,
letters, a history, a heresiology), first done for John Cassian's *Conferences*. With the user's
approval (ask in Phase 0) such a work is imported **selectively**: the agents read every section
and file only the stretches that comment on a verse, under rule 13; everything else is left out
on purpose. All selective importers are per-father copies, so read `reference/new-importer.md`
too when a new one is needed.

**Rule 13 in full** (SKILL.md §3 states it in short; the user chose this threshold for Cassian's
*Conferences*). Import a stretch when the father quotes or plainly refers to a specific verse AND
DOES SOMETHING WITH IT: says what it means, interprets its words (literally, morally or
spiritually), resolves a difficulty in it, applies a figure in it, builds the argument on its
wording, or APPLIES it to the spiritual or monastic life in a way that shows how he reads it (a
verse brought in to describe a stage of prayer, a vice or its remedy, and then drawn out). Leave
out a verse quoted in passing, a bare proof-text, a chain of proof-texts without comment, and
narrative or teaching that merely mentions Scripture. The test: would a reader studying this
verse learn something about how the father understood or used it? Each block is one continuous
verbatim stretch, from sentence boundary to sentence boundary, able to stand alone (with the
question it answers, in a dialogue, when needed), under the smallest verse range its exposition
addresses. The same stretch may be filed under two verses when it really expounds both (the
project `CLAUDE.md` welcomes this), but never two overlapping blocks of the work in one file.

**Hybrid works.** A treatise can mix parts that follow a book verse by verse (import in full) with parts that don't (selective): ask the user part by part in Phase 0. Ambrose's importer supports this with WORKS `parts` (`reference/new-importer.md`, *Models by layout*).

**A single sermon of unchecked authorship** (the Pearse harvest's are often spuria): before Phase 0's questions, identify it (Greek or Latin incipit, CPG number) and search the Writings-Database for its opening words under other fathers, in the same or another translation -- Chrysostom's *Homily for Palm Sunday* was Methodius's ANF "Oration on the Psalms", and Eusebius of Emesa's Passion homily the very Malan text filed under Severian, both already imported. Ask the folder question with that in hand. A file moved to its right father (the user's call) moves before the import, so the url follows it: rebuild `menu.html` with the WDB's `compile_menu.py` and stage only the move's hunks. One with no other author proposed can stay under the father, each block tagged `append_to_author_name = " (authenticity doubted)"` and `--check` testing the tag (ps.-Methodius's Simeon and Anna).

**Phase 0 questions** for the user, beyond "selective?": which parts to skip (letters written TO
the father, untranslated or duplicate parts, an editor's introduction), the title form, and, for
a history or anthology, whether documents the father quotes are imported, and, for an edition printing two
versions of some chapters (Rufinus's Latin beside the Greek in De Principiis), which version to import: drop the other
in `load_work`, so a block copying it fails the check.

**Setting up**
- Mark the work's `WORKS` entry `"selective": True`, `"book": None`. `load_work` returns one
  section per chapter (or whatever unit the source has), with `chapter` None and a `chapter_no`,
  and `make_units` packs runs of whole chapters into pieces up to `SPLIT_CHARS`.
- A unit that is never imported (an opponent's chapter, an objection): make `chapter_title` return
  an impossible title for a block touching it, so `--check` and the audit fail the block.
- A work whose parts are separate files with their own urls gets one `WORKS` entry per file; a
  dedicatory preface file gets none (rule 6), nor does an untranslated part.
- **source_title** carries the unit: `"<work title>, Chapter N"`, or `"Chapters N-M"` for a block
  crossing chapters (ask the user the form in Phase 0). `--check` and the audit check it against
  the chapter(s) the text really comes from.
- **Editors' footnotes** that give Scripture references are the best placement hints there are:
  `load_work` puts them inline in the pieces as `<sup>[note: …]</sup>` and drops them from the
  body, so a block that copies one fails the check. Check that they line up with their markers in
  Phase 1 (`reference/source-proofreading.md`, *Footnotes*), and fix misalignments in the source,
  not by mapping in the importer.

**Prompts**
- Tell the agents to change nothing outside the father's folder and to report a check they think
  is a false positive: left unsaid, an agent "fixed" a PSALM NEIGHBOUR line by editing the
  importer's WORKS entry mid-run.
- A heresiology, a refutation or a dialogue reports the opponents' own exegesis: tell the agents in the prompt
  that a reported reading is never the father's (README FAQ), with examples from the work, and
  read every block for whose voice it is in. The father quoting his OWN earlier work counts too: a reading he quotes to retract it (Augustine's Retractations on his Romans propositions) is filed only with his correction.
- A collection can reuse a passage in two of its works (sermons, orations): survey every pair of
  sections by loose word overlap, not only shared n-grams (a looser translation of the same text
  hides from n-grams), and ask the user which work files it before the pilot.
  A treatise can also copy the father's own earlier work, perhaps already imported in another translation: file its copied
  sections only under verses where that work has no block, and list those files in the notes.
- A saying or event several Gospels tell (or two decalogues, Kings and Chronicles): tell the agents to file the stretch under
  EVERY book that tells it, even when the wording follows one of them (the user's rule); otherwise most parallels have to be added in review.
- The agents take a note's "passing quotation" label as a decision: label only chains and proof-texts you are sure of, and
  leave the rest to their judgment (Clement's John 1:17, argued from "servant" vs "Son", was skipped that way and found by `oldranges`). Likewise a list of verses to file is read as complete: call it examples (Tertullian's Old Testament readings inside his Gospel and Pauline expositions were skipped until the notes said so). Cite a footnote by its text, never its number: the pieces show notes as `[note: …]` hints without numbers. Agents leave out an exposition of a Septuagint plus with no KJV verse (Proverbs 9:12's "feedeth the winds"): tell them to file it under the verse it follows.
- The prompt asks each agent to end with a list of the blocks it wrote and of the expositions it
  considered and left out, with the reason: read those lists when reviewing, since no GAP check
  can tell you what was missed. Most misses in the old-excerpt comparison turn out to be on those
  lists (chains of proof-texts, a verse used as one instance within the exposition of another).
  An exposition crossing a piece boundary can be left by BOTH agents, each expecting the other
  to take it: look in the answers for any section said to belong to the next or previous piece,
  and check it was filed. Or both file their halves as consecutive blocks in one file: merge them
  into one "Chapters N-M" block.

**Checks:** there is no coverage, lemma or placement check. `--check` and `audit … <BASE>
<pieces>|--all` (which branches to `selective_main` for these works) test that every block is
one verbatim stretch found once, its source_title, no two overlapping blocks of the work in one
file, append-only, and print the same text filed under several verses (allowed, rule 13),
overlapping texts in different files, wide ranges, small blocks (`small_block`) and a per-chapter
LAYOUT. The cross-reference and filename checks (BAD FILENAME, PSALM NEIGHBOUR, STRAY,
XREF CONTEXT?) run in selective mode too. `audit … --headings` lists the chapters with their
sizes and footnoted references. Where plain search gives a false MULTI-MATCH (an entry that
recurs verbatim), give the importer a `locate_block` hook (`reference/works-keys.md`).
`import_checks.py oldranges` compares one work key's new blocks only: for a work under several
keys, see `reference/old-blocks.md`, *Comparing after the import*.

**Paragraph breaks:** where sections start mid-paragraph, agents copying across a section join tend to put a paragraph break there; `--check` and the audit collapse whitespace and can't see it. Sweep every block spanning sections against the source's paragraphing and rejoin.

**Openings:** agents told to avoid a dangling "he" start too early instead, on the neighbouring verse's exposition. Have independent reviewers read every opening for that verse's reader, and recut by a script that takes the text from the source.

**Reviewing:** the agents are generous (one stretch under several verses, thin one-sentence
blocks); that has been kept unless the user decided otherwise. One exposition copied whole under
each verse of one passage is a scope slip: merge it into a range file. Say so in the prompt with examples
from the work ("file it ONCE under the range covering them"), or agents keep doing it. Likewise a sermon weaving many short quotations into one argument gets filed whole under every verse it quotes: tell the agents up front to file only under verses he reads, with that work's phrases as examples. The opposite slip: a chapter that walks through a passage clause by clause (Theophilus's Gen 1:1-10) filed whole under the passage's range; name the stages in the notes and ask for a split where the exposition moves on to the next verse. Compare like cases across
pieces (long quotations framed only by a sentence naming their subject): agents of different pieces
judge them differently, and an inconsistency between pieces goes to the user.
