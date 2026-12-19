export const meta = {
  name: 'verse-summary-review-proposals',
  description: 'One adversarial reviewer per curation proposal; a second reviewer confirms any edit',
  whenToUse: 'verse-summary step 3, after vs.py review-packets; args: [{dir: "Galatians_5", ids: ["P001", ...]}] (the ids from work/<dir>/review/items.json)',
  phases: [
    { title: 'Review', detail: 'one reviewer per proposal: agree / drop / edit' },
    { title: 'Confirm', detail: 'independent confirmer for each edited proposal' },
  ],
}

// Run: Workflow({scriptPath: '<repo>/.claude/skills/verse-summary/scripts/review_workflow.js',
//                args: [{dir: 'Galatians_5', ids: [...]}, ...]})
// Then: vs.py tick "<Book>" <ch> <the workflow's output file>   (tick reads its "result" list)
const BASE = '/Users/seankooyman/Desktop/Commentaries-Database/.claude/skills/verse-summary'
const REVIEW = {
  type: 'object',
  properties: {
    verdict: { type: 'string', enum: ['agree', 'drop', 'edit'] },
    action: { type: 'string', enum: ['move', 'copy', 'delete', 'none'] },
    targets: { type: 'array', items: { type: 'string' } },
    reason: { type: 'string' },
  },
  required: ['verdict', 'reason'],
}
const CONFIRM = {
  type: 'object',
  properties: { confirm: { type: 'boolean' }, reason: { type: 'string' } },
  required: ['confirm', 'reason'],
}

const items = args.flatMap(g => g.ids.map(id => ({ dir: g.dir, id, packet: `${BASE}/work/${g.dir}/review/${id}.md` })))
log(`${items.length} proposals to review`)

const results = await pipeline(
  items,
  (_, it) => agent(
    `Read ${BASE}/prompts/review.md and follow it, with PACKET = ${it.packet}. Return your verdict.`,
    { label: `review ${it.dir} ${it.id}`, phase: 'Review', schema: REVIEW }),
  async (r, it) => {
    if (!r) return { ...it, decision: 'reject', note: 'reviewer failed' }
    if (r.verdict === 'agree') return { ...it, decision: 'apply', note: r.reason }
    if (r.verdict === 'drop') return { ...it, decision: 'reject', note: r.reason }
    const edited = `action: ${r.action}; targets: ${JSON.stringify(r.targets || [])}; first reviewer's reason: ${r.reason}`
    const c = await agent(
      `Read ${BASE}/prompts/confirm.md and follow it, with PACKET = ${it.packet}.\nThe EDITED proposal: ${edited}\nReturn whether you confirm it.`,
      { label: `confirm ${it.dir} ${it.id}`, phase: 'Confirm', schema: CONFIRM })
    if (c && c.confirm) return { ...it, decision: 'apply', action: r.action, targets: r.targets || [], note: `edited: ${r.reason} | confirmed: ${c.reason}` }
    return { ...it, decision: 'reject', note: `edit not confirmed: ${r.reason} | ${c ? c.reason : 'confirmer failed'}`, edited: true }
  },
)
return results.filter(Boolean)
