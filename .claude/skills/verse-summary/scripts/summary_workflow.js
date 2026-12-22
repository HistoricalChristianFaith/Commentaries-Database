export const meta = {
  name: 'verse-summary-write-verify',
  description: 'Write verse summaries in batches; a separate verifier checks each batch; fix and re-verify up to two rounds',
  whenToUse: 'verse-summary step 5, after vs.py plan; args: [{dir: "Galatians_5", book: "Galatians", chapter: 5, batches: [["5_2", "5_3"], ...]}]',
  phases: [
    { title: 'Write', detail: 'one writer per batch of units' },
    { title: 'Verify', detail: 'a different agent checks every claim' },
    { title: 'Fix', detail: 'fixer + fresh verifier, up to two rounds' },
  ],
}

// Run: Workflow({scriptPath: '<repo>/.claude/skills/verse-summary/scripts/summary_workflow.js', args: [...]})
// Batches: about 4 units each; a unit with 30+ inputs alone or in a pair.
// Returns per unit its final verdict; then `vs.py mark-verified` the ok ones and publish.
const BASE = '/Users/seankooyman/Desktop/Commentaries-Database/.claude/skills/verse-summary'
const VER = {
  type: 'object',
  properties: {
    units: {
      type: 'array',
      items: {
        type: 'object',
        properties: {
          unit: { type: 'string' },
          ok: { type: 'boolean' },
          problems: {
            type: 'array',
            items: {
              type: 'object',
              properties: { type: { type: 'string' }, sentence: { type: 'string' }, detail: { type: 'string' }, fix: { type: 'string' } },
              required: ['type', 'detail'],
            },
          },
        },
        required: ['unit', 'ok', 'problems'],
      },
    },
  },
  required: ['units'],
}

const batches = args.flatMap(c => c.batches.map((units, k) => ({ ...c, units, k: k + 1 })))
log(`${batches.length} batches, ${batches.reduce((n, b) => n + b.units.length, 0)} units`)

function paths(b) {
  const w = `${BASE}/work/${b.dir}`
  return { packets: `${w}/packets`, drafts: `${w}/drafts`, gists: `${w}/gist_problems.jsonl`, verify: (round) => `${w}/verify_wf_${b.k}_${round}.jsonl` }
}

function verifyPrompt(b, round, earlier) {
  const p = paths(b)
  return `Read ${BASE}/prompts/verify.md and follow it, with VERSES = ${b.units.join(', ')}, DRAFTS = ${p.drafts}, ` +
    `PACKETS = ${p.packets}, OUTFILE = ${p.verify(round)}, BOOK = ${b.book}, CHAPTER = ${b.chapter}. Work from /Users/seankooyman/Desktop/Commentaries-Database.` +
    (earlier ? `\nThese drafts were revised after an earlier check found the problems below; confirm each is fixed and ` +
      `re-check every sentence, since edits introduce new problems:\n${JSON.stringify(earlier)}` : '') +
    `\nAlso return the verdicts as structured output (one entry per unit).`
}

// A unit the verifier left out of its answer has not passed.
function complete(v, b) {
  if (!v) return v
  v.units.forEach(u => { u.unit = u.unit.replace(':', '_'); if (u.problems.length) u.ok = false })
  const got = new Set(v.units.map(u => u.unit))
  const missing = b.units.filter(u => !got.has(u))
  return { units: [...v.units, ...missing.map(unit => ({ unit, ok: false, problems: [{ type: 'no verdict', detail: 'the verifier gave no verdict on this unit: nothing to fix, it needs checking' }] }))] }
}

const results = await pipeline(
  batches,
  (_, b) => agent(
    `Read ${BASE}/prompts/write.md and follow it exactly, with VERSES = ${b.units.join(', ')}, PACKETS = ${paths(b).packets}, ` +
    `BOOK = ${b.book}, CHAPTER = ${b.chapter}. Run commands from /Users/seankooyman/Desktop/Commentaries-Database. ` +
    `Write only the draft files the packets name, and gist problems to ${paths(b).gists}.`,
    { label: `write ${b.dir} ${b.units.join(',')}`, phase: 'Write' }),
  (_, b) => agent(verifyPrompt(b, 1), { label: `verify ${b.dir} batch ${b.k}`, phase: 'Verify', schema: VER }).then(v => complete(v, b)),
  async (v, b) => {
    let verdict = v
    const rounds = [v]
    for (let round = 2; round <= 3 && verdict; round++) {
      const bad = verdict.units.filter(u => !u.ok)
      if (!bad.length) break
      const p = paths(b)
      const broken = bad.filter(u => u.problems.some(x => x.type !== 'no verdict'))
      if (broken.length) await agent(
        `You are fixing AI-written verse summaries. Read ${BASE}/prompts/write.md (the rules). A verifier found the ` +
        `problems below. For each, edit the draft ${p.drafts}/<unit>.md, checking against its packet ${p.packets}/<unit>.md ` +
        `(and the block files it names). Change only what the problems require. Then run ` +
        `\`python3 .claude/skills/verse-summary/scripts/vs.py check "${b.book}" ${b.chapter} <unit>\` from ` +
        `/Users/seankooyman/Desktop/Commentaries-Database for each unit until OK. Edit only these draft files ` +
        `(and append to ${p.gists} if a gist is wrong, as write.md says; its PACKETS is ${p.packets}).\n` +
        JSON.stringify(broken),
        { label: `fix ${b.dir} batch ${b.k} r${round}`, phase: 'Fix' })
      verdict = complete(await agent(verifyPrompt(b, round, bad), { label: `re-verify ${b.dir} batch ${b.k} r${round}`, phase: 'Fix', schema: VER }), b)
      rounds.push(verdict)
    }
    return { dir: b.dir, book: b.book, chapter: b.chapter, units: b.units, first: rounds[0], final: verdict, rounds: rounds.length }
  },
)
return results.filter(Boolean)
