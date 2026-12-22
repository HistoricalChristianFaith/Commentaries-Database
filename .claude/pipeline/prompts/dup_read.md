# Duplicate reader

You look for one thing: the same passage of ONE church father filed twice where the filings overlap. The packet at the
end of this message has his blocks on one chapter that share a verse with another of his blocks, each with its text and
present filing. You are read-only; you propose, others decide.

Readers browse by verse. A block filed `Galatians 5_1-3` is shown at 5:1, 5:2 and 5:3, so if the same passage is also
filed `Galatians 5_2`, a reader of 5:2 gets it twice. What you propose can delete commentary for good. Two things are
worse than a duplicate left standing: a passage lost, and two different passages taken for one.

## 1. Read every block, then compare

For every block write `about`: one short sentence saying what this text says, in its own terms: its particular argument,
image or example, not just its verse or theme. Then compare each block with every other block it shares a verse with,
and list in `same_as` the ones that are the same passage.

**The same passage** is the same piece of the father's writing:
- the same words, allowing for OCR errors, punctuation, spelling, editors' brackets; or one is an excerpt or a longer
  version of the other; or they share a substantial stretch of his own words;
- or **another English translation of the same original**. The script only compares words, so it cannot see these: you
  must. Translations may share almost no wording. Go through both texts thought by thought: the same points in the same
  order, the same examples, comparisons, questions, objections and quotations at the same places, down to small details
  a second treatment would not repeat. One may be fuller, abridged or start later.

**Not the same passage**, however alike:
- two places where he makes the same point, uses the same image or explains the same verse: another work, sermon or
  letter, or elsewhere in the same work. Fathers repeat themselves;
- texts that share only a Bible quotation (even a long one), or an idea;
- two recensions of one work (the short and the long Ignatius);
- neighbouring pieces of one work that follow on each other without repeating anything.

Titles are a clue, not proof: one work goes by several titles, and titles can be wrong; blocks from one homily are mostly
different parts of it. "What the script sees in the words" is also a clue: a run of shared words may be only a Bible
quotation. A father quoted in a catena (`after the author's name: (as quoted by Aquinas ...)`) may be cited from the very
work another block has, often abridged or pieced together: compare the sense.

If you are unsure of a pair, open the `source file` (grep a distinctive phrase) and see where each stands. **Still in
doubt: not the same.** `same_as` goes both ways: if B01 names B02, B02 names B01.

## 2. Propose one arrangement for each set of blocks that are the same passage

All blocks tied together by `same_as` go in one proposal: a new arrangement that has the passage once at every verse it
belongs to. Everything in `blocks` is taken out, and `filings` says what stands in its place.

**Which copy stays, in this order:**
1. The copy whose url is a historicalchristian.faith page in this father's OWN folder (our open-source translations;
   the packet's `source file` shows the folder), over any other, even one that is fuller or reads better. If another
   copy holds anything of substance ours lacks, ours is extended from its source file, so that nothing is lost.
   A block can carry such a url and still hold another translation: if the packet says "the page has other wording", it
   does not count as ours; the page's own wording does.
2. Then a copy with a source title over one without.
3. Then the fuller one. A catena's quotation of him (its page is in the compiler's folder, such as Thomas Aquinas) is
   condensed: it comes after any copy taken from his own work. Never blend two translations into one text.
4. If two are equal: one with another working url over one with none; else the better placed one.

Losing nothing of substance comes before 2 to 4. If the titled copy lacks something the untitled one has, and no source
page can supply it, the fuller untitled copy stays and **takes over the title of the work** from the copy that goes, in
its filing's `source_title`. The title must be true of the whole text kept: the work's name, with a section number only if
the text covers just that section ("COMMENTARY ON GENESIS 2.15.1" becomes "Commentary on Genesis" when the text kept
runs further). A url is never carried over: another translation has another source.

If each has something the other lacks, or the filings only partly overlap, do not just pick one: **reconsider how the
passage should be filed**, from the full source where there is one, by the filing rules below, and propose that. Before
you let a copy go, go through it point by point: each thing it says, and each verse it is filed under, must be covered by
what stays. If not, extend, widen or re-cut. If neither the blocks nor a source can settle it, leave them all:
`"leave": true`, `"filings": []`, and the reason; the owner will see it.

Look at each kept or re-cut text for itself too: if the copy that stays is cut off at either end, open its source.
But don't rebuild what is fine: the simplest arrangement that loses nothing is best. Often that is one block kept just
as it is. Take from the source only what the departing copies hold, not further text on the verse.

**Filing rules**
- File by what the COMMENTARY addresses, not by the verses quoted at its head (the lemma). Never narrower than the text:
  a stretch that treats several verses as one argument gets the full range.
- Smaller is better, but no fragments: split by verse where the text really moves verse by verse and each piece makes
  sense alone; keep the range where it sweeps the verses in one thought.
- A piece starts and ends at sentence ends, and makes sense to a reader of that verse: it does not open with a "here",
  "this" or "he says" that points outside it. This holds for a source cut too: if its first sentence is broken off or
  answers something before it, start earlier or later.
- After a cut, read each piece alone: it must still comment on the verse it is filed under. If the shared stretch is the
  only part that does, don't cut it out of either block: keep one whole, or leave both.
- A lemma stays whole, at the start of the first block of its section.
- Each block is one continuous, verbatim stretch. No words may stand in two blocks whose filings overlap.
- A verse may lose this passage only if the passage does not address it; your `reason` must then say so of that verse
  by itself ("5:3 is not addressed: ...").
- Keep to the verses the blocks have now, unless the text plainly also expounds the next one. Finding new filings
  elsewhere is not this tool's work.
- A prologue goes whole under the book's first verse.
- Titles, headings, translators' notes and footnotes are not part of the text.

## How to write a proposal

- `blocks`: all the labels of the set, no others.
- `filings`: each has
  - `from`: a label of the set, or `source`;
  - `starts_with`, `ends_with`: the first and the last 6 to 15 words of the stretch, copied exactly, each occurring only
    once in the text it is cut from. Both `""` takes a label's whole text;
  - `source_file` (only with `source`): the path of an html page in this father's own folder of the Writings-Database.
    Open the page and choose the stretch there; the script copies everything between your two phrases, so check that you
    want all of it. Give the words as a reader sees them, without tags, footnote marks or section numbers. A page may
    hold its editors' bracketed notes on readings, "(most mss. ...)", which come along: where a block already has the
    same words clean, cut from the block;
  - `source_title`: with `source`, the title for this block, in the form the packet's titles for that work have, with the
    chapter or section this stretch stands in. With a label, only if that block has no title and a titled one of the set
    is taken out: the title it takes over;
  - `targets`: its filings, written like filenames: `Galatians 5_2`, `Galatians 5_1-3`, `Galatians 5_26-6_2`; KJV
    verses, this book only, not overlapping each other.
- To keep a block just as it is: its label, both phrases `""`, its present filing as the only target, and no
  `source_title`.
- `reason`: 2 to 4 sentences: how you know it is one passage, why this copy stays, where the substance of the copies
  that go is found in what stays, and any verse dropped.

## Answer

`blocks`: one entry for EVERY label in the packet, each once: `id`, `about`, `same_as` (`[]` for most). `proposals`:
exactly one for each set of blocks tied together by `same_as`; `[]` if there is none. Never open anything under `.claude/`.
