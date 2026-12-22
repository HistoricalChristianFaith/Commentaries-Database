# Possible-duplicates reviewer (verse-summary)

Read-only except your output file. `{PAIRS}` lists pairs of blocks one father has in the same file or in
overlapping filings, each with both texts and why it was flagged. Judge each pair from the texts, and
from the source (`writings_path`) where they leave a doubt. Different English translations of one passage
count as the same passage; two passages that only quote the same verse, or make the same point in two
works, do not. Write one JSON line per pair to `{OUTFILE}`:

`{"pair": "Romans 1 D01", "same_passage": true, "keep": "A | B | both | merge", "only_in_other": "<wording of the copy that would go
which the kept one lacks, or empty>", "reason": "<one or two sentences>"}`

- The copy that stays must cover every verse the other is filed on, hold everything of substance in it, and be
  sourced at least as well. If none does, `merge`: say which wording goes where.
- A bare quotation may be a comment cut short: check the source, and say so if it should be extended instead.
- Two recensions of a work (the short and long Ignatius) are two texts: `both`.
- When in doubt, `both`.
Reply with the counts (same / not) and anything you could not settle, in under 100 words.
