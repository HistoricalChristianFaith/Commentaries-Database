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

Write one JSON line per verse to `{OUTFILE}`:
`{"unit": "5_1", "ok": false, "problems": [{"type": "voice", "sentence": "...", "detail": "...", "fix": "..."}]}`
`ok` is true only with no problems (style preferences are not problems). Reply with the count
of problems per verse (under 80 words).
