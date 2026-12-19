// The server of a TS card session: each TS's test document, the card's settings, the group's AI activity, the document
// guard, the structured and revision routes, and the run / case run / result routes. Every route answers from this
// state; a test queues a reply (a refusal, or a held request) for the next request of one kind.
import { apiFake, type Reply, type ReplyInput, type RecordedRequest } from '@testkit/network/apiFake'
import { notFound } from '@testkit/network/httpErrors'
import { targetOf } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import { answerReadsNotFound } from '@testkit/seed/features/designer/inspector/silentReads'
import {
  TS_DOC, TS_NODE, liveRun, testSelection, tsDocument,
} from '@testkit/seed/features/designer/inspector/features/testSpec/testSpecFixtures'

export type TestCardQueue = 'save' | 'structured' | 'run' | 'cancel' | 'retry' | 'enter' | 'setting'

export const OTHER_TS_DOC = 'doc_other_ts'
/** The flow the card's Node sits in (the graph fixture's flow). */
export const TEST_CARD_FLOW = targetOf(testSelection('graph', TS_NODE)).flowId

export interface TestCardSessionServer {
  /** The test document answer of each TS, by document id. */
  readonly views: Map<string, Record<string, unknown>>
  /** The settings values a PATCH stored, by node key. */
  readonly stored: Map<string, Record<string, unknown>>
  /** The raw AI activity answer of the group (the document AI run, the review run). */
  activity: Record<string, unknown>
  /** Whether a document accepts edits (the document read); a test may replace it per document. */
  editableFor: (docId: string) => boolean
  /** Whether the group is disposed. */
  disposed: boolean
  /** Whether the card's settings are locked. */
  locked: boolean
  /** The structured read's answer when no reply is queued. */
  structured: Record<string, unknown>
  /** Queue the input for the next request of one kind; the default answers when the queue is empty. */
  next: (kind: TestCardQueue, input: ReplyInput) => void
  /** The requests received with a method and a path part, in order. */
  requests: (method: string, part: string) => RecordedRequest[]
  /** The settings answer of a node as the server holds it now. */
  settingsOf: (nodeKey: string) => Record<string, unknown>
}

const segment = (request: RecordedRequest, index: number): string => decodeURIComponent(request.path.split('/')[index] ?? '')

const SETTING_ROWS: readonly (readonly [string, unknown, readonly unknown[] | null])[] = [
  ['instruction', 'use', ['use', 'omit']],
  ['run_ai', null, null],
  ['review_ai', null, null],
  ['review_count', 0, [0, 1, 2]],
  ['result_cause', 'ai', ['ai', 'human']],
  ['follow_scope', 'summary', ['summary', 'full']],
]

function settingsRaw(server: TestCardSessionServer, flow: string, key: string): Record<string, unknown> {
  const values = server.stored.get(key) ?? {}
  // a copy: the rows a test's stored values add below never stay on SETTING_ROWS for the next read.
  const rows: (readonly [string, unknown, readonly unknown[] | null])[] = values.case_review_count === undefined
    ? [...SETTING_ROWS]
    : [...SETTING_ROWS, ['case_review_count', 1, [0, 1, 2]]]
  // the zones of the AI tab follow `scenario_pre_approval`; left out of the stored values, the field is not sent.
  if (values.scenario_pre_approval !== undefined) rows.push(['scenario_pre_approval', values.scenario_pre_approval, null])
  // the card's ⚙ time per verification (a new case's first time limit), sent only when a test stores it.
  if (values.verify_run_sec !== undefined) rows.push(['verify_run_sec', values.verify_run_sec, null])
  return {
    flow_id: flow,
    node_key: key,
    card_kind: 'test',
    locked: server.locked,
    fields: Object.fromEntries(rows.map(([name, def, choices]) => [name, { value: values[name] ?? def, default: def, choices }])),
    ...(values.case_review_count === undefined && values.scenario_pre_approval === undefined ? {} : { ai_roles: { options_state: 'ok', options: [], roles: {} } }),
  }
}

/** The raw test-document answer of a TS, from the fixture. */
export function testDocumentDefaults(): Map<string, Record<string, unknown>> {
  return new Map([
    [TS_DOC, tsDocument({ doc_review_status: 'approved' })],
    [OTHER_TS_DOC, tsDocument({ doc_id: OTHER_TS_DOC, latest_result: null, effective_result: null, run_history: [], last_execution: null })],
  ])
}

/**
 * Answer the card's reads and writes. Call it once per test; the routes are dropped after the test.
 * Unmatched reads of the API answer "not found" (silent reads), so an Inspector part that reads on its own stays quiet.
 */
export function testCardSessionServer(): TestCardSessionServer {
  answerReadsNotFound()
  const queues: Record<TestCardQueue, ReplyInput[]> = { save: [], structured: [], run: [], cancel: [], retry: [], enter: [], setting: [] }
  const take = (kind: TestCardQueue, request: RecordedRequest): Reply | null => {
    const input = queues[kind].shift()
    if (input === undefined) return null
    return typeof input === 'function' ? input(request) : input
  }
  const server: TestCardSessionServer = {
    views: testDocumentDefaults(),
    stored: new Map(),
    activity: { active: false },
    editableFor: () => true,
    disposed: false,
    locked: false,
    structured: { doc_id: TS_DOC, revision_no: 4, updated_at: 't', content: 'x', body_state: 'readable', line: {}, projection: { cases: [] } },
    next: (kind, input) => { queues[kind].push(input) },
    requests: (method, part) => apiFake.requests.filter((request) => request.method === method && request.path.includes(part)),
    settingsOf: (nodeKey) => settingsRaw(server, TEST_CARD_FLOW, nodeKey),
  }

  apiFake.on('GET /api/v1/documents/:doc/test-document', (request) => {
    const view = server.views.get(segment(request, 4))
    return view ? apiFake.ok(view) : notFound()
  })
  apiFake.on('GET /api/v1/documents/:doc', (request) => {
    const docId = segment(request, 4)
    return apiFake.ok({ doc_id: docId, type_code: 'TS', title: docId, is_editable: server.editableFor(docId), group_disposed: server.disposed, doc_review_status: 'approved', status: 'open' })
  })
  // the card's scenario on the scenario API: none (a card of the document era keeps its document's cases).
  apiFake.on('GET /api/v1/flows/:flow/nodes/:node/test-scenario', apiFake.ok({ ok: true, scenario: null }))
  apiFake.on('GET /api/v1/ai-invoke/active', () => apiFake.ok(server.activity))
  apiFake.on('GET /api/v1/ai-invoke/providers', apiFake.ok({ providers: [], execution_policy: { repeat_count_max: 2 } }))
  apiFake.on('GET /api/v1/flows/:flow/nodes/:node/settings', (request) => apiFake.ok(settingsRaw(server, segment(request, 4), segment(request, 6))))
  apiFake.on('PATCH /api/v1/flows/:flow/nodes/:node/settings', (request) => {
    const queued = take('setting', request)
    if (queued) return queued
    const key = segment(request, 6)
    const body = request.body as { field: string; value: unknown }
    server.stored.set(key, { ...server.stored.get(key), [body.field]: body.value })
    return apiFake.ok(settingsRaw(server, segment(request, 4), key))
  })
  apiFake.on('GET /api/v2/flows/:flow/nodes/:node/slots/:slot/document/test-spec', (request) => {
    return take('structured', request) ?? apiFake.ok(server.structured)
  })
  const save = (request: RecordedRequest): Reply => {
    const queued = take('save', request)
    if (queued) return queued
    const body = request.body as { expected_doc_id: string; expected_revision: number }
    return apiFake.ok({ ok: true, doc_id: body.expected_doc_id, revision_no: body.expected_revision + 1, updated_at: 'u', replayed: false, line: {} })
  }
  apiFake.on('POST /api/v2/flows/:flow/nodes/:node/slots/:slot/document/revisions', save)
  apiFake.on('POST /api/v2/flows/:flow/nodes/:node/slots/:slot/document/test-spec/revisions', save)
  apiFake.on('POST /api/v2/flows/:flow/nodes/:node/slots/:slot/document/test-brief/revisions', save)
  apiFake.on('POST /api/v1/documents/:doc/test-spec/runs', (request) => {
    const queued = take('run', request)
    if (queued) return queued
    const current = server.views.get(segment(request, 4))
    if (current) {
      current.active_run = liveRun('run-live')
      current.last_execution = current.active_run
    }
    return apiFake.ok({ run_id: 'run-live', status: 'running' })
  })
  apiFake.on('POST /api/v1/documents/test-run/:run/cancel', (request) => {
    const queued = take('cancel', request)
    if (queued) return queued
    const current = server.views.get(TS_DOC)
    if (current) current.active_run = liveRun('run-live', { status: 'cancelling' })
    return apiFake.ok({ run_id: segment(request, 5), status: 'cancelling' })
  })
  apiFake.on('POST /api/v1/documents/:doc/test-spec/cases/:case/run', (request) => take('retry', request) ?? apiFake.ok({ run_id: 'retry', status: 'running' }))
  apiFake.on('POST /api/v1/documents/test-results', (request) => take('enter', request) ?? apiFake.ok({ ok: true }))
  // the case reviews of a scenario none was judged in yet (a test answers its own reviews on the same route).
  apiFake.on('GET /api/v1/documents/:doc/test-spec/case-reviews', (request) => apiFake.ok({ doc_id: segment(request, 4), revision_no: 4, run_id: null, cases: [] }))
  return server
}
