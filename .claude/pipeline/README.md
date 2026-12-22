# Pipeline tools

Standalone headless tools over the commentaries, meant to be chained later. Each launches its own `claude -p` agents
on the owner's plan. The rules they follow are the project's `CLAUDE.md`.

## check_filing.py: is every commentary filed under the right verses?

    python3 .claude/pipeline/check_filing.py "Colossians" 4 --dry-run     # verses, blocks, job count; launches nothing
    python3 .claude/pipeline/check_filing.py "Colossians" 4 --no-apply    # read and review, change nothing
    python3 .claude/pipeline/check_filing.py "Colossians" 4               # the whole thing (resumes from the above)
    python3 .claude/pipeline/check_filing.py "Colossians" all --jobs 8

1. **Read.** One agent per verse reads every commentary whose range starts at that verse and proposes a fix for each
   that is misfiled: refile (move or add filings), split, or remove. A verse with over 300,000 characters is shared out.
2. **Review.** Once every verse is read, each proposal gets a fresh adversarial reviewer, who approves, edits or denies.
   An edit goes to another fresh reviewer, with the history. After 4 reviews without an answer, it is left for the owner.
3. **Apply.** The script (no agent) applies the approved ones and makes one commit per chapter. It never pushes.

The agents can only read, search and list files. GK Chesterton, CS Lewis and JRR Tolkien are left alone.

It applies nothing if a job failed, the git index has staged changes, or a father folder it would touch has uncommitted
changes (another session). Fix that and run the same command: finished work is kept, unless its packet, prompt or model
changed. A finished chapter is not read again unless blocks came in since; to force it, delete its folder in `runs/`.

A removal is applied only if the father has the same passage under another filing; otherwise it is listed for the owner.

Exit codes: 0 done; 1 something failed or was not applied; 2 usage or refusal (e.g. `ANTHROPIC_API_KEY` is set);
3 plan usage limit (run it again after the reset); 130 interrupted.

Written here, none of it tracked:
- `runs/<Book>_<ch>/report.md` (for a person), `result.json` (for an orchestrator), `read_*.json` and `review_*.json`
  (each job's answer), `jobs.jsonl` (tokens, cost, time per call), `journal.json` (only during an apply; a rerun uses it to
  settle an apply that was cut off)
- `decisions.jsonl`: every outcome; reviewers of a later run see the past rulings on their block

## common.py

What the next tools will need too: KJV lookup and verse ranges, block reading/cutting/appending, the `claude -p` runner.

## Tests

    python3 .claude/pipeline/tests/test_check_filing.py            # all, in parallel
    python3 .claude/pipeline/tests/test_check_filing.py split      # those with "split" in the name

They use throwaway repos and a fake `claude`.
