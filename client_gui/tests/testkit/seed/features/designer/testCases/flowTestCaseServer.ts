// The Flow's test case API as its window reads and writes it: the groups, the cases with the cards that use them, and the
// writes. A write changes this state, so the next read shows it. An edited case gets a new key; its old key still names it.
import { apiFake, type RecordedRequest, type Reply } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'

type Raw = Record<string, unknown>
export interface FlowTestCaseFake {
  groups: { group_id: string; name: string }[]
  cases: Raw[]
  /** The next write is refused with this status and code, once. */
  refuse: (status: number, error: string) => void
  /** The writes sent, as "METHOD /path under the Flow" with the body. */
  writes: () => { route: string; body: unknown }[]
}

export const FLOW = 'flowgate.demo.0027'
const usedBy = (cardNo: number, ended: boolean): Raw => ({ node_key: `gn_${cardNo}`, card_no: cardNo, card_title: `Test card ${cardNo}`, ended, case_id: `tc_${cardNo}`, case_label: 'TC-001' })
const row = (key: string, title: string, groupId: string | null, cards: Raw[]): Raw => ({
  key, title, group_id: groupId, check_method: 'code', timeout_sec: null, cards,
  content: `${title} content`, case_procedure: 'Do it', expected: 'It works', checker: null, run_command: 'pytest -q', run_cwd: null, automation_ref: null, required: 1, revision: 3,
})

/** Two groups; Sort (group g1, cards 5 and 3), Filter (no group, card 5), Export (no group, no card). */
export function flowTestCaseServer(): FlowTestCaseFake {
  let refusal: Reply | null = null
  const base = `/api/v1/flows/${encodeURIComponent(FLOW)}`
  const fake: FlowTestCaseFake = {
    groups: [{ group_id: 'g1', name: 'Rules' }, { group_id: 'g2', name: 'Modes' }],
    cases: [row('c1', 'Sort', 'g1', [usedBy(5, true), usedBy(3, true)]), row('c2', 'Filter', null, [usedBy(5, true)]), row('c3', 'Export', null, [])],
    refuse: (status, error) => { refusal = httpError(status, { ok: false, error }) },
    writes: () => apiFake.requests.filter((request) => request.method !== 'GET' && request.path.startsWith(base))
      .map((request) => ({ route: `${request.method} ${request.path.slice(base.length)}`, body: request.body })),
  }
  const at = (request: RecordedRequest, index: number) => decodeURIComponent(request.path.split('/')[index] ?? '')
  const caseOf = (key: string) => fake.cases.find((item) => item.key === key || item.old_key === key)
  const on = (route: string, answer: (request: RecordedRequest, body: Raw) => Reply) => apiFake.on(route, (request) => {
    if (request.method !== 'GET' && refusal) { const reply = refusal; refusal = null; return reply }
    return answer(request, (request.body ?? {}) as Raw)
  })
  on('GET /api/v1/flows/:flow/test-cases', () => apiFake.ok({ ok: true, flow_id: FLOW, groups: fake.groups, cases: fake.cases }))
  on('GET /api/v1/flows/:flow/test-cases/:key', (request) => apiFake.ok({ ok: true, case: caseOf(at(request, 6)) }))
  on('POST /api/v1/flows/:flow/test-cases', (_request, body) => {
    const made = { ...row('c9', String(body.title), (body.group_id as string | undefined) ?? null, []), ...body, case_procedure: body.procedure }
    fake.cases = [...fake.cases, made]
    return apiFake.ok({ ok: true, case: made }, 201)
  })
  on('PATCH /api/v1/flows/:flow/test-cases/:key', (request, body) => {
    const before = caseOf(at(request, 6))!, made = { ...before, ...body, key: `${String(before.key)}-new`, old_key: before.key, revision: Number(before.revision) + 1 }
    fake.cases = fake.cases.map((item) => (item === before ? made : item))
    return apiFake.ok({ ok: true, case: made })
  })
  on('DELETE /api/v1/flows/:flow/test-cases/:key', (request) => {
    fake.cases = fake.cases.filter((item) => item !== caseOf(at(request, 6)))
    return apiFake.ok({ ok: true })
  })
  on('POST /api/v1/flows/:flow/nodes/:node/test-cases', (_request, body) => apiFake.ok({ ok: true, added: body.keys, skipped: [] }))
  on('POST /api/v1/flows/:flow/test-case-groups', (_request, body) => {
    const group = { group_id: `g${fake.groups.length + 1}`, name: String(body.name) }
    fake.groups = [...fake.groups, group]
    return apiFake.ok({ ok: true, group }, 201)
  })
  on('PATCH /api/v1/flows/:flow/test-case-groups/:group', (request, body) => {
    fake.groups = fake.groups.map((group) => (group.group_id === at(request, 6) ? { ...group, name: String(body.name) } : group))
    return apiFake.ok({ ok: true, group: fake.groups.find((group) => group.group_id === at(request, 6)) })
  })
  on('DELETE /api/v1/flows/:flow/test-case-groups/:group', (request) => {
    fake.groups = fake.groups.filter((group) => group.group_id !== at(request, 6))
    fake.cases = fake.cases.map((item) => (item.group_id === at(request, 6) ? { ...item, group_id: null } : item))
    return apiFake.ok({ ok: true })
  })
  on('POST /api/v1/flows/:flow/test-case-groups/assign', (_request, body) => {
    fake.cases = fake.cases.map((item) => ((body.keys as string[]).includes(String(item.key)) ? { ...item, group_id: body.group_id } : item))
    return apiFake.ok({ ok: true })
  })
  return fake
}
