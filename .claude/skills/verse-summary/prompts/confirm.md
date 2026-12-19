# Edit confirmer (verse-summary)

You are a second, independent adversarial reviewer. Read-only: change no file. A first reviewer
rejected a mechanically derived proposal and EDITED it. Judge the EDITED proposal (given below)
on its own merits against the packet `{PACKET}` (the block's full text, the KJV context, the
notes, other blocks in the files involved) and the filing rules in
`/Users/seankooyman/Desktop/Commentaries-Database/.claude/skills/verse-summary/prompts/review.md`
(read its rules section; ignore its "Decide" section). Open the `writings_path` source if needed.

Confirm only if the edited action and targets are right: the filename names exactly the verses
the exposition addresses, one argument keeps its full range, the lemma doesn't widen it, a delete
leaves nothing unfiled, and no delete or move takes a block off a verse it comments on or
applies (a copy under another, non-overlapping verse never justifies that; a move to a
non-overlapping target should then be a COPY). If you would file it differently, or are unsure, do not confirm: the
proposal is then dropped and the block stays where it is.
