# Duplicates agent (verse-summary)

Read-only except your output file. `{PAIRS}` lists candidate pairs: a SECONDARY block (a Catena
Aurea excerpt, or an excerpt without a source url, e.g. ACCS) and a PRIMARY block by the same
father with a source url. They are usually different English translations, so judge by sense,
not wording. For each pair write one JSON line to `{OUTFILE}`:

```json
{"secondary": "<hash>", "primary": "<hash>", "same_passage": true, "contains_all": false,
 "missing": "what the secondary says that the primary lacks (if contains_all is false)",
 "note": "optional: composite, 'non occ.', misattribution, cut differently..."}
```

- `same_passage`: both render the same passage of the same work. Not: the same idea from two
  works (fathers repeat themselves), or two passages that only quote the same Bible verses.
  Ignore Bible quotations and Aquinas's connecting phrases ("It goes on...", "Or else") when
  comparing. If the primary has a `writings_path` and you are unsure, read around the passage.
- `contains_all`: every statement of the secondary is in the primary (in any translation).
  False if the secondary is longer, stitched from two places (Catena excerpts often cite two
  works), or cut differently.
- A Catena excerpt marked "(non occ.)" or attributed to the wrong father: say so in `note`.

Then run `python3 .claude/skills/verse-summary/scripts/vs.py dupes-check "{BOOK}" {CHAPTER}` from
the repo root and fix what it rejects. Reply with counts (same / contains_all / not same) in
under 100 words.
