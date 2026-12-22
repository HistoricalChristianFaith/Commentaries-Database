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
// Re-check published summaries: add verifyOnly: true and run: "<tag>" to an entry (after vs.py plan --revise): no
// writer runs, and only units a verifier faults are edited.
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
// A reused output file name can be refused by `vs.py verdicts`: a second run on a chapter needs its own tag.
if (args.some(c => c.verifyOnly && !c.run)) throw new Error('verifyOnly needs `run`: a tag no earlier run on the chapter used')
if (new Set(args.map(c => `${c.dir} ${c.run || ''}`)).size < args.length) throw new Error('one args entry per chapter: batches number from 1 in each, and the output files would collide')
log(`${batches.length} batches, ${batches.reduce((n, b) => n + b.units.length, 0)} units`)

function paths(b) {
  const w = `${BASE}/work/${b.dir}`
  return { packets: `${w}/packets`, drafts: `${w}/drafts`, gists: `${w}/gist_problems.jsonl`, verify: (round) => `${w}/verify_wf_${b.run ? b.run + '_' : ''}${b.k}_${round}.jsonl` }
}

// earlier: the verdicts, with real problems only, that the drafts were revised for.
function verifyPrompt(b, units, round, earlier) {
  const p = paths(b)
  return `Read ${BASE}/prompts/verify.md and follow it, with VERSES = ${units.join(', ')}, DRAFTS = ${p.drafts}, ` +
    `PACKETS = ${p.packets}, OUTFILE = ${p.verify(round)}, BOOK = ${b.book}, CHAPTER = ${b.chapter}. Work from /Users/seankooyman/Desktop/Commentaries-Database.` +
    (earlier.length ? `\nThese drafts were revised after an earlier check found the problems below; confirm each is fixed and ` +
      `re-check every sentence, since edits introduce new problems:\n${JSON.stringify(earlier)}` : '') +
    `\nAlso return the verdicts as structured output (one entry per unit).`
}

// One verdict per unit asked for. A unit the verifier left out (or all, if it died) has not passed.
function complete(v, units) {
  const name = (u) => (u.unit.replace(':', '_').match(/\d+_\d+(-\d+)?/) || [''])[0] // "Romans 5:1" is 5_1
  return units.map(unit => {
    const us = (v ? v.units : []).filter(u => name(u) === unit) // two entries for a unit: it passes only if both do
    const problems = us.flatMap(u => u.problems)
    return us.length ? { unit, ok: us.every(u => u.ok) && !problems.length, problems }
      : { unit, ok: false, problems: [{ type: 'no verdict', detail: 'the verifier gave no verdict on this unit: nothing to fix, it needs checking' }] }
  })
}

async function verify(b, units, round, earlier) {
  const v = await agent(verifyPrompt(b, units, round, earlier),
    { label: `${round > 1 ? 're-' : ''}verify ${b.dir} batch ${b.k}${round > 1 ? ' r' + round : ''}`, phase: round > 1 ? 'Fix' : 'Verify', schema: VER, effort: 'high' })
  return complete(v, units)
}

const results = await pipeline(
  batches,
  (_, b) => b.verifyOnly ? 'no writer' : agent(
    `Read ${BASE}/prompts/write.md and follow it exactly, with VERSES = ${b.units.join(', ')}, PACKETS = ${paths(b).packets}, ` +
    `BOOK = ${b.book}, CHAPTER = ${b.chapter}. Run commands from /Users/seankooyman/Desktop/Commentaries-Database. ` +
    `Write only the draft files the packets name, and gist problems to ${paths(b).gists}.`,
    { label: `write ${b.dir} ${b.units.join(',')}`, phase: 'Write' }),
  (_, b) => verify(b, b.units, 1, []),
  async (first, b) => {
    const latest = new Map(first.map(u => [u.unit, u]))
    const found = new Map() // unit -> its last verdict with real problems, for the next verifier
    let round = 1
    while (round < 3) {
      const bad = [...latest.values()].filter(u => !u.ok)
      if (!bad.length) break
      round++
      const p = paths(b)
      const broken = bad.filter(u => u.problems.some(x => x.type !== 'no verdict'))
      broken.forEach(u => found.set(u.unit, u))
      if (broken.length) await agent(
        `You are fixing AI-written verse summaries. Read ${BASE}/prompts/write.md (the rules). A verifier found the ` +
        `problems below. For each, edit the draft ${p.drafts}/<unit>.md, checking against its packet ${p.packets}/<unit>.md ` +
        `(and the block files it names): the block's text decides, not the gist. Change only what the problems require, ` +
        `then reread the sentences around each edit: a cut or added sentence can change what the next one's "this" or "he" refers to. Then run ` +
        `\`python3 .claude/skills/verse-summary/scripts/vs.py check "${b.book}" ${b.chapter} <unit>\` from ` +
        `/Users/seankooyman/Desktop/Commentaries-Database for each unit until OK. Edit only these draft files ` +
        `(and append to ${p.gists} if a gist is wrong, as write.md says; its PACKETS is ${p.packets}).\n` +
        JSON.stringify(broken),
        { label: `fix ${b.dir} batch ${b.k} r${round}`, phase: 'Fix' })
      // Only the units not yet ok: the others' drafts are untouched and their verdicts are recorded.
      const again = bad.map(u => u.unit)
      for (const u of await verify(b, again, round, again.filter(x => found.has(x)).map(x => found.get(x)))) latest.set(u.unit, u)
    }
    return { dir: b.dir, book: b.book, chapter: b.chapter, units: b.units, first: { units: first }, final: { units: [...latest.values()] }, rounds: round }
  },
)
return results.filter(Boolean)
