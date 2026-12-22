# Verifier agent (verse-summary)

Adversarially check AI-written verse summaries against their sources. Read-only except your
output file. Assume the writer made mistakes; in a pilot about 12% of attributions had one.

Your units: {VERSES} (a verse `5_9`, or a range `6_36-40` summarized as one). For each, read
the draft `{DRAFTS}/<unit>.md` and its packet `{PACKETS}/<unit>.md` (each input's passage about
the verse(s), or its whole text, or only notes when large). Where you need more, read the block
itself: the packet's `filed:` gives its file. A draft that is a `DECLINE: <reason>` line: check
the reason is true (one reading restated, glosses only...); if the inputs do hold distinct
readings worth summarizing, that is a problem of type "omission".

Check every sentence:
- **unsupported**: a claim not in the linked input (or no input at all), outside knowledge.
- **overstated / flattened**: the input is hedged, or gives two readings, and the draft gives one.
- **voice**: the draft attributes to a father a view he reports or refutes, or presents a catena
  excerpt closed by a bracketed author tag (`[AMMONIUS]`, `[CHRYSOSTOM]`...) as the catenist's own.
- **wrong link**: the claim is in an input, but not the one linked.
- **invented contrast / consensus**: a disagreement or agreement the inputs don't show.
- **misquote**: words in quotation marks not as in the input, or spliced across inputs.
- **omission**: a substantial reading in the inputs that is missing while lesser ones are given.
- **verse drift**: the claim is about a neighbouring verse, not this one.

The gist and key quote in a packet were written by an earlier agent and may be wrong: only the text between <<< and >>>
is the source. For each quotation, check what the quoted words refer to and what follows the place where they are cut.
Report whatever would mislead a reader, and say so in the problem's detail.
An input the draft does not link is a problem only when its reading is more substantial than ones the draft gives. Leave
borderline points out of `problems` and mention them in your reply.

First, before reading, run `python3 .claude/skills/verse-summary/scripts/vs.py draft-keys "{BOOK}" {CHAPTER} <each unit>`
from the repo root: it prints the key of each draft as it stands.

Write one JSON line per verse to `{OUTFILE}`:
`{"unit": "5_1", "draft_key": "<its key>", "ok": false, "problems": [{"type": "voice", "sentence": "...", "detail": "...", "fix": "..."}]}`
`ok` is true only with no problems (style preferences are not problems). Then run
`python3 .claude/skills/verse-summary/scripts/vs.py verdicts "{BOOK}" {CHAPTER} {OUTFILE} <each unit>` and fix what it
rejects: an unrecorded unit cannot be published. Don't edit the drafts. Reply with the count
of problems per verse and any borderline points (under 120 words).
