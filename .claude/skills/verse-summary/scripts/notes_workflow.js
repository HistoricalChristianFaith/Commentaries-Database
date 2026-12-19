export const meta = {
  name: 'verse-summary-notes',
  description: 'One notes agent per chunk (what each block treats, per verse, with spans; voice; flags)',
  whenToUse: 'verse-summary step 1, after vs.py snapshot; args: [{dir: "Acts_1", book: "Acts", chapter: 1, chunks: 5}]',
  phases: [{ title: 'Notes', detail: 'one agent per chunk; each runs notes-check on its own output' }],
}

// Run: Workflow({scriptPath: '<repo>/.claude/skills/verse-summary/scripts/notes_workflow.js', args: [...]})
// Then run `vs.py notes-check "<Book>" <ch>` yourself and re-run any chunk with blocks still missing.
const BASE = '/Users/seankooyman/Desktop/Commentaries-Database/.claude/skills/verse-summary'
const pad = n => String(n).padStart(2, '0')
const items = args.flatMap(c => Array.from({ length: c.chunks }, (_, i) => ({ ...c, k: pad(i + 1) })))
log(`${items.length} chunks`)

const results = await parallel(items.map(it => () => agent(
  `Read ${BASE}/prompts/notes.md and follow it exactly, with these values:\n` +
  `CHUNK = ${BASE}/work/${it.dir}/chunks/chunk_${it.k}.md\n` +
  `OUTFILE = ${BASE}/work/${it.dir}/notes_out/chunk_${it.k}.jsonl\n` +
  `BOOK = ${it.book}\nCHAPTER = ${it.chapter}\n` +
  `Run commands from /Users/seankooyman/Desktop/Commentaries-Database. Do not edit any file other than OUTFILE. ` +
  `When running notes-check, pass your OUTFILE explicitly. Reply in under 120 words: blocks noted, rejected lines left, ` +
  `voice checks done, anything surprising.`,
  { label: `notes ${it.dir} chunk ${it.k}`, phase: 'Notes' })
  .then(r => ({ dir: it.dir, chunk: it.k, report: r }))))
return results.filter(Boolean)
