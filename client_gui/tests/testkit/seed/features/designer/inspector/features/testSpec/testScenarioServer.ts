// The scenario API as the case window reads and writes it (F198-4 design 5.1): one card's scenario, its cases with their
// current state, runs, reviews, definition versions, evidence, remarks and approvals. A write changes this state, so the
// next read shows it. The current state of a case is the fixture's (the server computes it; this fake does not).
import { apiFake, type RecordedRequest, type Reply } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'

type Raw = Record<string, unknown>
export interface TestScenarioFake {
  scenario: Raw | null
  /** Every case row, removed ones too; `current` is the state the list shows. */
  cases: Raw[]
  runs: Record<string, Raw[]>
  reviews: Record<string, Raw[]>
  versions: Record<string, Raw[]>
  remarks: Record<string, Raw[]>
  unbound: Record<string, Raw[]>
  approval: Raw | null
  approvals: Raw[]
  /** The bodies of the writes the window sent, as "METHOD /path" with the body. */
  writes: () => { route: string; body: Raw }[]
}

export const SCENARIO_AT = '2026-12-19T01:30:00Z'
const caseRow = (caseId: string, label: string, title: string, more: Raw): Raw => ({
  case_id: caseId, scenario_id: 'tsn_1', case_label: label, order_no: Number(label.slice(3)), title, category: null, content: `${title} content`,
  case_procedure: 'Do it', expected: 'It works', check_method: 'manual', checker: 'human', run_command: null, run_cwd: null, automation_ref: null,
  timeout_sec: null, required: 1, definition_version: 1, state: 'active', removed_at: null, ...more,
})
const run = (execId: string, caseId: string, more: Raw = {}): Raw => ({
  exec_id: execId, case_id: caseId, definition_version: 1, actor_kind: 'ai', actor_name: 'Runner', state: 'done', outcome: 'pass',
  source_commit: 'abcdef1234', source_dirty: 0, started_at: SCENARIO_AT, finished_at: SCENARIO_AT, evidence: [], ...more,
})
const review = (reviewId: string, caseId: string, execId: string | null, verdict: string, more: Raw = {}): Raw => ({
  review_id: reviewId, case_id: caseId, exec_id: execId, definition_version: 1, verdict, note: verdict === 'fail' ? 'Wrong order' : null,
  reviewer_kind: 'ai', reviewer_name: 'Reviewer', created_at: SCENARIO_AT, ...more,
})

/** TC-001 a code case done and passed; TC-002 to run again (its definition changed) after a fail; TC-003 an optional case judged without a run; TC-009 removed. */
export function scenarioFixture(): Omit<TestScenarioFake, 'writes'> {
  const evidence = (id: string, execId: string, kind: string) => ({ evidence_id: id, exec_id: execId, kind, created_by_kind: 'server', state: 'active', created_at: SCENARIO_AT })
  const r1 = run('tcx_1', 'tc_1', { actor_kind: 'server', evidence: [evidence('tce_1', 'tcx_1', 'output'), evidence('tce_2', 'tcx_1', 'log')] })
  const r2 = run('tcx_2', 'tc_2', { outcome: 'fail' })
  const pass1 = review('tcrv_1', 'tc_1', 'tcx_1', 'pass'), fail2 = review('tcrv_2', 'tc_2', 'tcx_2', 'fail'), none3 = review('tcrv_3', 'tc_3', null, 'fail')
  const state = (more: Raw): Raw => ({ run_state: 'done', rerun_reason: null, outcome: null, exec_id: null, review_result: 'unreviewed', review: null, previous_review: null, previous_run: null, ...more })
  return {
    scenario: { scenario_id: 'tsn_1', flow_id: 'flow', node_key: 'node', anchor_doc_id: 'ts-doc', title: 'Login', created_via: 'card_cycle', change_seq: 7, approved_snapshot_id: 'tsa_1' },
    cases: [
      caseRow('tc_1', 'TC-001', 'Sort', { check_method: 'code', checker: null, run_command: 'pytest -q tests/test_sort.py', run_cwd: 'server', automation_ref: 'tests/test_sort.py',
        current: state({ outcome: 'pass', exec_id: 'tcx_1', review_result: 'pass', review: pass1 }) }),
      caseRow('tc_2', 'TC-002', 'Manual', { definition_version: 2,
        current: state({ run_state: 'rerun_needed', rerun_reason: 'definition_changed', previous_run: r2, previous_review: fail2, review_result: 'waiting' }) }),
      caseRow('tc_3', 'TC-003', 'Optional', { checker: 'ai', required: 0, current: state({ run_state: 'not_run', review_result: 'fail_no_run', review: none3, left_broken: true }) }),
      caseRow('tc_9', 'TC-009', 'Gone', { state: 'removed', removed_at: SCENARIO_AT }),
    ],
    runs: { tc_1: [r1], tc_2: [r2], tc_3: [], tc_9: [] },
    reviews: { tc_1: [pass1], tc_2: [fail2], tc_3: [none3], tc_9: [] },
    versions: {
      tc_1: [{ definition_version: 1, changed_by: 'AI', changed_at: SCENARIO_AT, change_note: null, source_revision: null, restored: 1 }],
      tc_2: [{ definition_version: 1, changed_by: 'migration', changed_at: SCENARIO_AT, change_note: null, source_revision: { first: 1, last: 2 }, restored: 0 },
        { definition_version: 2, changed_by: 'Kim', changed_at: SCENARIO_AT, change_note: 'Clearer steps', source_revision: null, restored: 1 }],
      tc_3: [], tc_9: [],
    },
    remarks: { tc_1: [], tc_2: [{ remark_id: 'tcr_1', case_id: 'TC-002', text: 'Check the order', state: 'open', author: { kind: 'human', name: 'Kim' }, created_at: SCENARIO_AT }], tc_3: [], tc_9: [] },
    unbound: { tc_1: [], tc_2: [{ evidence_id: 'tce_9', exec_id: null, kind: 'screenshot', created_by_kind: 'ai', state: 'active', created_at: SCENARIO_AT, link_state: 'unbound' }], tc_3: [], tc_9: [] },
    approval: { snapshot_id: 'tsa_1', approval_kind: 'review_pass', approved_at: SCENARIO_AT, approved_by: 'Reviewer', changed_since: ['tc_2'] },
    approvals: [{ snapshot_id: 'tsa_1', approval_kind: 'review_pass', approved_at: SCENARIO_AT, approved_by: 'Reviewer', changed_since: ['tc_2'],
      cases: [{ case_id: 'tc_1' }, { case_id: 'tc_2' }, { case_id: 'tc_9' }] }],
  }
}

const DEFINITION = ['content', 'case_procedure', 'expected', 'check_method', 'checker', 'run_command', 'run_cwd', 'automation_ref', 'timeout_sec']
const id = (request: RecordedRequest, index: number) => decodeURIComponent(request.path.split('/')[index] ?? '')
const bodyOf = (request: RecordedRequest) => (request.body ?? {}) as Raw

/** Registers the scenario routes over the card's other routes; `initial` replaces parts of the fixture (`scenario: null`: no scenario yet). */
export function testScenarioServer(initial: Partial<Omit<TestScenarioFake, 'writes'>> = {}): TestScenarioFake {
  const fake: TestScenarioFake = { ...scenarioFixture(), ...initial, writes: () => apiFake.requests
    .filter(request => request.method !== 'GET' && /\/(test-scenarios|test-cases|test-case-runs|test-case-remarks|test-case-evidence|flows)\//.test(request.path))
    .map(request => ({ route: `${request.method} ${request.path}`, body: bodyOf(request) })) }
  const caseOf = (caseId: string) => fake.cases.find(row => row.case_id === caseId)
  const active = () => fake.cases.filter(row => row.state === 'active')
  const bump = () => { if (fake.scenario) fake.scenario = { ...fake.scenario, change_seq: Number(fake.scenario.change_seq) + 1 } }
  const viewOf = () => ({ ok: true, scenario: fake.scenario, change_seq: fake.scenario?.change_seq, cases: active(),
    removed_case_count: fake.cases.length - active().length, approval: fake.approval })
  const start = (caseIds: string[]) => caseIds.map((caseId, n) => {
    const row = caseOf(caseId)!, made = run(`tcx_new${n}`, caseId, { state: 'running', outcome: null, actor_kind: row.check_method === 'code' ? 'server' : 'human' })
    fake.runs[caseId] = [...(fake.runs[caseId] ?? []), made]
    row.current = { ...(row.current as Raw), run_state: 'running', exec_id: made.exec_id, review_result: 'waiting', left_broken: false }
    return made
  })
  apiFake.on('GET /api/v1/flows/:flow/nodes/:node/test-scenario', () => apiFake.ok({ ok: true, scenario: fake.scenario }))
  apiFake.on('POST /api/v1/flows/:flow/nodes/:node/test-scenario', () => {
    const created = !fake.scenario
    fake.scenario ??= { ...scenarioFixture().scenario, change_seq: 0, approved_snapshot_id: null }
    if (created) { fake.cases = []; fake.approval = null; fake.approvals = [] }
    return apiFake.ok({ ok: true, created, scenario: fake.scenario }, created ? 201 : 200)
  })
  apiFake.on('GET /api/v1/test-scenarios/:id', () => apiFake.ok(viewOf()))
  apiFake.on('GET /api/v1/test-scenarios/:id/approvals', () => apiFake.ok({ ok: true, approvals: fake.approvals }))
  apiFake.on('GET /api/v1/test-scenarios/:id/removed-cases', () => apiFake.ok({ ok: true, cases: fake.cases.filter(row => row.state === 'removed') }))
  apiFake.on('POST /api/v1/test-scenarios/:id/cases', (request) => {
    const made = (bodyOf(request).cases as Raw[]).map((item, n) => {
      const { procedure, case_label: label, ...rest } = item
      const row = caseRow(`tc_new${fake.cases.length + n}`, String(label), String(item.title), { ...rest, case_procedure: procedure, required: item.required ? 1 : 0,
        current: { run_state: 'not_run', review_result: 'unreviewed', review: null } })
      fake.cases.push(row); fake.runs[String(row.case_id)] = []
      return row
    })
    bump()
    return apiFake.ok({ ok: true, cases: made }, 201)
  })
  apiFake.on('POST /api/v1/test-scenarios/:id/runs', (request) => {
    const body = bodyOf(request)
    const ids = body.open_cases ? active().filter(row => row.required && !['done', 'skipped'].includes(String((row.current as Raw)?.run_state))).map(row => String(row.case_id)) : body.case_ids as string[]
    bump()
    return apiFake.ok({ ok: true, runs: start(ids) }, 202)
  })
  apiFake.on('GET /api/v1/test-cases/:case', (request) => { const row = caseOf(id(request, 4)); return apiFake.ok({ ok: true, case: row, current: row?.state === 'active' ? row.current : null }) })
  apiFake.on('GET /api/v1/test-cases/:case/versions', (request) => apiFake.ok({ ok: true, versions: fake.versions[id(request, 4)] ?? [] }))
  apiFake.on('GET /api/v1/test-cases/:case/runs', (request) => apiFake.ok({ ok: true, runs: fake.runs[id(request, 4)] ?? [] }))
  apiFake.on('GET /api/v1/test-cases/:case/reviews', (request) => apiFake.ok({ ok: true, reviews: fake.reviews[id(request, 4)] ?? [] }))
  apiFake.on('GET /api/v1/test-cases/:case/evidence', (request) => apiFake.ok({ ok: true, runs: [], unbound_evidence: fake.unbound[id(request, 4)] ?? [] }))
  apiFake.on('GET /api/v1/test-cases/:case/remarks', (request) => apiFake.ok({ ok: true, remarks: fake.remarks[id(request, 4)] ?? [] }))
  apiFake.on('PATCH /api/v1/test-cases/:case', (request) => {
    const row = caseOf(id(request, 4))!, body = bodyOf(request)
    const changes = Object.fromEntries(Object.entries(body).filter(([key]) => key !== 'expected_definition_version').map(([key, value]) => [key === 'procedure' ? 'case_procedure' : key, value]))
    if (Object.keys(changes).some(key => DEFINITION.includes(key))) row.definition_version = Number(row.definition_version) + 1
    Object.assign(row, changes); bump()
    return apiFake.ok({ ok: true, case: row })
  })
  apiFake.on('POST /api/v1/test-cases/:case/remove', (request) => { const row = caseOf(id(request, 4))!; row.state = 'removed'; bump(); return apiFake.ok({ ok: true, case: row }) })
  apiFake.on('POST /api/v1/test-cases/:case/runs', (request) => { bump(); return apiFake.ok({ ok: true, runs: start([id(request, 4)]) }, 202) })
  // A person records a code case as broken: one ended run of its own; every other result is the server's.
  apiFake.on('POST /api/v1/test-cases/:case/result', (request) => {
    const caseId = id(request, 4), body = bodyOf(request), row = caseOf(caseId)!, current = row.current as Raw
    if (row.check_method !== 'code' || body.state !== 'broken') return httpError(409, { error: row.check_method === 'code' ? 'code_case_server_only' : 'code_case_only' })
    if (!String(body.broken_reason ?? '').trim()) return httpError(422, { error: 'broken_reason_required' })
    if (current.run_state === 'running') return httpError(409, { error: 'run_in_progress' })
    const made = run(`tcx_person${fake.runs[caseId]!.length}`, caseId, { actor_kind: 'human', actor_name: 'Me', state: 'broken', outcome: null, broken_reason: body.broken_reason })
    fake.runs[caseId] = [...fake.runs[caseId]!, made]
    row.current = { ...current, run_state: 'broken', outcome: null, exec_id: made.exec_id, review_result: 'waiting', review: null, previous_review: current.review, left_broken: true }
    bump()
    return apiFake.ok({ ok: true, run: made })
  })
  apiFake.on('POST /api/v1/test-case-runs/:exec/result', (request) => {
    const execId = id(request, 4), body = bodyOf(request)
    const caseId = Object.keys(fake.runs).find(key => fake.runs[key]!.some(row => row.exec_id === execId))!
    const done = { ...fake.runs[caseId]!.find(row => row.exec_id === execId), state: body.state, outcome: body.outcome ?? null,
      broken_reason: body.broken_reason ?? null, skip_reason: body.skip_reason ?? null }
    fake.runs[caseId] = fake.runs[caseId]!.map(row => (row.exec_id === execId ? done : row))
    const row = caseOf(caseId)!
    row.current = { ...(row.current as Raw), run_state: body.state, outcome: body.outcome ?? null, left_broken: body.state === 'broken' }
    bump()
    return apiFake.ok({ ok: true, run: done })
  })
  apiFake.on('POST /api/v1/test-case-runs/:exec/cancel', () => { bump(); return apiFake.ok({ ok: true, run: {} }) })
  apiFake.on('POST /api/v1/test-cases/:case/remarks', (request) => {
    const caseId = id(request, 4), remark = { remark_id: `tcr_${Date.now()}`, text: bodyOf(request).text, state: 'open', author: { kind: 'human', name: 'Me' }, created_at: SCENARIO_AT }
    fake.remarks[caseId] = [...(fake.remarks[caseId] ?? []), remark]
    return apiFake.ok({ ok: true, remark }, 201)
  })
  apiFake.on('POST /api/v1/test-scenarios/:id/reviews', (request) => {
    const made = (bodyOf(request).results as Raw[]).map((item, n) => {
      const caseId = String(item.case_id), execId = (item.exec_id as string | null) ?? null
      const row = review(`tcrv_new${n}`, caseId, execId, String(item.verdict), { note: item.note ?? null, reviewer_kind: 'human', reviewer_name: 'Me' })
      fake.reviews[caseId] = [...(fake.reviews[caseId] ?? []), row]
      const target = caseOf(caseId)!
      target.current = { ...(target.current as Raw), review_result: execId ? item.verdict : 'fail_no_run', review: row, left_broken: item.verdict === 'fail' }
      return row
    })
    bump()
    return apiFake.ok({ ok: true, reviews: made })
  })
  apiFake.on('PATCH /api/v1/test-case-remarks/:remark', (request) => {
    const remarkId = id(request, 4), state = bodyOf(request).state
    for (const key of Object.keys(fake.remarks)) {
      fake.remarks[key] = fake.remarks[key]!.map(row => (row.remark_id === remarkId ? { ...row, state, resolved_by: state === 'resolved' ? 'Me' : null } : row))
    }
    return apiFake.ok({ ok: true })
  })
  // The TS document the scenario is anchored on: once the card has a scenario the server refuses its case routes with
  // 409 scenario_is_api_only (delivery/verify/runs/routes.py `_scenario_api_only`), as here; without one they answer as before.
  const apiOnly = (answer: (request: RecordedRequest) => Reply) => (request: RecordedRequest): Reply => (fake.scenario
    ? httpError(409, { error: 'scenario_is_api_only', doc_id: id(request, 4), scenario_id: fake.scenario.scenario_id, next_action: 'use_scenario_api' })
    : answer(request))
  apiFake.on('GET /api/v1/documents/:doc/test-spec/case-reviews', apiOnly(request => apiFake.ok({ doc_id: id(request, 4), revision_no: 4, run_id: null, cases: [] })))
  apiFake.on('POST /api/v1/documents/:doc/test-spec/case-reviews', apiOnly(() => apiFake.ok({ ok: true })))
  apiFake.on('GET /api/v1/test-case-evidence/:evidence/preview', () => apiFake.ok({ ok: true, kind: 'text', text: 'head' }))
  apiFake.on('POST /api/v1/test-case-evidence/:evidence/delete-request', () => apiFake.ok({ ok: true }))
  return fake
}
