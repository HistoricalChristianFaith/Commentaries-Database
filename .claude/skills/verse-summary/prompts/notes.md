# Notes agent (verse-summary)

You are taking notes on church-father commentary blocks for the verse-summary skill of the
Commentaries-Database (`/Users/seankooyman/Desktop/Commentaries-Database`). Read-only: do not
edit any repo file. Your only output is the JSONL file your chunk names.

Your chunk: `{CHUNK}`. It lists blocks (`### BLOCK <hash>`), each with its father, the file(s)
it is filed in, its source, the KJV text of the filed range (marked `*`) and 3 verses either
side, and the quote between `<<<` and `>>>`.

For EVERY block write one JSON object on its own line:

```json
{"key": "<hash>",
 "voice": "own | reported | opponent | mixed | scripture",
 "voice_note": "only when not 'own': whose view the text states, e.g. 'Tertullian reports the Psychics' argument'",
 "verses": {"5:1": {"level": "expounds", "gist": "...", "quote": "..."}},
 (with 2+ verses, each also gets "spans": [{"from": "...", "to": "..."}]: see below)
 "split": null,
 "flags": []}
```

**verses**: the verses of this book the text actually treats, whether or not they are in the
filed range. Keys are `C:V` (KJV numbering).
- `expounds`: the text interprets this verse: its words, its sense, its application.
- `applies`: the text uses the verse to argue or exhort, with something to say about its meaning
  (a proof-text with a point). A verse merely quoted in passing, or listed among others, is
  neither: leave it out.
- **The lemma does not count.** Commentaries open with the lemma (the verse text being
  expounded); if the lemma quotes 26-29 but the exposition after it treats only 26, list only
  26. This is the owner's rule: a block is filed under the verse its commentary addresses, never
  the lemma's span. A verse counts only when the exposition itself treats it.
- `gist`: 1-2 sentences, what THIS block says about THIS verse, in plain words, faithful to the
  text: no outside knowledge, no school labels ("Antiochene"), no smoothing of two views into
  one. If the father gives two readings ("or else..."), say both.
- `quote`: a short phrase or sentence (under 200 characters) copied EXACTLY from the block,
  that best shows the gist. The checker verifies it verbatim.
- `spans` (**required when you list 2 or more verses**, for every verse): where in the block
  the text about THAT verse is: `[{"from": "<its first 6-12 words>", "to": "<its last 6-12
  words>"}]`, both copied character for character from the block (the checker finds them as
  exact text, "to" after "from"). Several spans if the verse is treated in several places.
  Spans may overlap: when verses are treated together (one argument on 6:36-40), give each verse
  the same span over that argument. An excursus the verse itself prompts is part of its
  exposition (Origen surveying the wells of Scripture to explain "the well" of Numbers 21:16);
  leave out only stretches about other verses of this book, and closing or general exhortation
  tied to no verse. The spans decide how much commentary a verse has, and they
  are what the summary writer reads, so they must cover everything said about the verse, lemma
  excluded unless the exposition is in it.
- An empty `verses` object is allowed: the block treats no verse of this book (a topical
  saying, a cross-reference into another book). Add a flag saying so.

**voice**: whose view the text states. `reported`: the father reports another's view without
endorsing it; `opponent`: he states a view he is about to refute (heretics, Jews, pagans,
"they say"); `mixed`: both, in parts; `scripture`: the block is only Scripture. **If the block is
under ~800 characters, or starts mid-argument (or with "he", "it", "that one" whose referent is not in the
block: settle it for the gist too), or reads like an objection, open its
`writings_path` (grep a distinctive phrase) and read around it to decide.** Excerpts often cut
the "they say" that precedes them. Getting this wrong reverses a father's view.

**split**: only when the block holds two or more separate stretches on different verses that can
be cut apart without losing meaning (e.g. a first paragraph on 5:17 and a second on 5:19-20).
Then: `[{"starts_with": "", "verses": ["5:17"]}, {"starts_with": "<the exact first 8-15 words of
the second piece, copied character for character>", "verses": ["5:19","5:20"]}]`. Never split a
single argument. Never split just to separate the lemma.

**flags**: short strings for anything the owner should see, e.g. `"misattributed: Catena says
'non occ.'; likely Victor of Antioch"`, `"same text appears under Nilus of Sinai"`, `"no verse
anchor: topical saying on the passions"`, `"OCR garbage in second half"`. No flags for
placement: the script derives placement from `verses`.

When done, run from the repo root:
`python3 .claude/skills/verse-summary/scripts/vs.py notes-check "{BOOK}" {CHAPTER} {OUTFILE}`
and fix every line it rejects (rewrite the whole file; one line per block) until it reports no
BAD lines for your blocks. Then reply with: blocks noted, how many you checked against the
source for voice, and anything surprising (under 150 words).
