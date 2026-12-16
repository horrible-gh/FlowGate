// The server of the test card's windows: the TS document as the windows read and write it (the raw source, the brief
// text, the structured cases and title, the remarks, the case evidence listing and the card's own time limit). Each
// save writes what it sent into this state, so the next read shows it. A test queues a refusal or a function of the
// request for the next save of one kind, or holds the time-limit read until it releases it.
import { apiFake, type Hold, type Reply, type ReplyInput, type RecordedRequest } from '@testkit/network/apiFake'
import { notFound } from '@testkit/network/httpErrors'
import { testCardSessionServer, type TestCardQueue, type TestCardSessionServer } from '@testkit/seed/features/designer/inspector/features/testSpec/testCardSessionServer'
import { TS_DOC, tsDocument } from '@testkit/seed/features/designer/inspector/features/testSpec/testSpecFixtures'

export type WindowQueue = 'raw' | 'spec' | 'brief' | 'remark'

export type WindowServer = Omit<TestCardSessionServer, 'next'> & {
  /** The raw source of the TS document (the raw read and the raw save use it). */
  source: string
  /** The instruction text of the brief slot. */
  brief: string
  /** The remark rows of the TS document; a resolve (PATCH) changes the row's state. */
  remarks: Record<string, unknown>[]
  /** The case evidence listing (`GET …/test-spec/evidence`), as the server answers it now. */
  evidence: Record<string, unknown>
  /** The card's own code-case time limit (`GET /api/v1/me/card-run-defaults`); null is an older server (no API). */
  myTimeout: number | null
  /** The next request of that kind gets this reply, once: a refusal, or a function of the request. */
  next: (kind: TestCardQueue | WindowQueue, input: ReplyInput) => void
  /** Hold the time-limit read; the returned function releases it, and the read then answers with `myTimeout`. */
  holdTimeout: () => () => void
  /** The review and rejection history the document read carries (`ai_review_history`, `rejection_history`). */
  history: Record<string, unknown>
  /** The bodies of the saves of one kind, in the order they were sent. */
  saved: (kind: 'raw' | 'spec' | 'brief') => Record<string, unknown>[]
}

const segment = (request: RecordedRequest, index: number): string => decodeURIComponent(request.path.split('/')[index] ?? '')
const bodyOf = (request: RecordedRequest) => request.body as Record<string, unknown>

/** The time-limit read's answer for a card whose own value is `mine` (the system's 300 s when none is set). */
function runDefaults(mine: number | null) {
  const system = { time_limit_sec: 600, verify_run_sec: 120, ai_judge_run_sec: 180, code_case_timeout_sec: 300 }
  return { values: { time_limit_sec: null, verify_run_sec: null, ai_judge_run_sec: null, code_case_timeout_sec: mine }, system, effective: { ...system, code_case_timeout_sec: mine ?? 300 }, ranges: {} }
}

/** The card's answers plus the window routes; the card's own routes stay as `testCardSessionServer` answers them. */
export function testCardWindowServer(): WindowServer {
  const base = testCardSessionServer()
  apiFake.on('GET /rbac/projects/:project/members', () => apiFake.ok([]))
  // Keep the underlying queue method before extending the same server object.
  const nextOnBase = base.next
  base.views.set(TS_DOC, keptView())
  const view = (): Record<string, unknown> => base.views.get(TS_DOC) ?? tsDocument()
  const queues: Record<WindowQueue, ReplyInput[]> = { raw: [], spec: [], brief: [], remark: [] }
  const writes: Record<'raw' | 'spec' | 'brief', Record<string, unknown>[]> = { raw: [], spec: [], brief: [] }
  let gate: Hold | null = null
  const take = (kind: WindowQueue, request: RecordedRequest): Reply | null => {
    const input = queues[kind].shift()
    if (input === undefined) return null
    return typeof input === 'function' ? input(request) : input
  }
  const revision = (expected: number) => apiFake.ok({ ok: true, doc_id: TS_DOC, revision_no: expected + 1, updated_at: 'u', replayed: false, line: {} })
  const snapshot = (content: string, projection?: unknown) => ({
    doc_id: TS_DOC, revision_no: 4, updated_at: 'u', content, body_state: 'readable', line: {}, ...(projection === undefined ? {} : { projection }),
  })

  const server = Object.assign(base, {
    source: KEPT_SOURCE,
    brief: '',
    remarks: [] as Record<string, unknown>[],
    evidence: { attachments: [], cases: { 'TC-1': { attempt: 1, pass_reason: null } } } as Record<string, unknown>,
    myTimeout: null as number | null,
    history: {} as Record<string, unknown>,
    next: (kind: TestCardQueue | WindowQueue, input: ReplyInput) => {
      if (kind in queues) queues[kind as WindowQueue].push(input)
      else nextOnBase(kind as TestCardQueue, input)
    },
    holdTimeout: () => {
      gate = apiFake.hold()
      return () => { gate?.release(server.myTimeout === null ? notFound() : apiFake.ok(runDefaults(server.myTimeout))); gate = null }
    },
    saved: (kind: 'raw' | 'spec' | 'brief') => writes[kind],
  })

  // The document read: the guard fields, plus the history the scenario window lists (registered before the content
  // route below, which takes `/api/v1/documents/content` back from this pattern).
  apiFake.on('GET /api/v1/documents/:doc', (request) => {
    const docId = segment(request, 4)
    return apiFake.ok({
      doc_id: docId, type_code: 'TS', title: docId, status: 'open', doc_review_status: 'approved',
      is_editable: base.editableFor(docId), group_disposed: base.disposed, ...server.history,
    })
  })

  // The document read: the whole source, the brief slot's text, and the spec's structured title and cases.
  apiFake.on('GET /api/v2/flows/:flow/nodes/:node/slots/:slot/document', () => apiFake.ok(snapshot(server.source)))
  apiFake.on('GET /api/v2/flows/:flow/nodes/:node/slots/:slot/document/test-brief', () => apiFake.ok(snapshot(server.brief)))
  apiFake.on('GET /api/v2/flows/:flow/nodes/:node/slots/:slot/document/test-spec', () => {
    const current = view()
    return apiFake.ok(snapshot(server.source, { title: current.title ?? null, cases: current.cases }))
  })
  apiFake.on('GET /api/v1/documents/content', () => apiFake.ok({ doc_id: TS_DOC, content: server.source }))

  // The three saves: every sent body is recorded (refused ones too); an accepted one is written into the state and
  // confirmed as expected + 1. A queued reply answers instead, and a queued function may change the state itself.
  apiFake.on('POST /api/v2/flows/:flow/nodes/:node/slots/:slot/document/revisions', (request) => {
    writes.raw.push(bodyOf(request))
    const queued = take('raw', request)
    if (queued) return queued
    server.source = String(bodyOf(request).content ?? '')
    return revision(Number(bodyOf(request).expected_revision))
  })
  apiFake.on('POST /api/v2/flows/:flow/nodes/:node/slots/:slot/document/test-spec/revisions', (request) => {
    const body = bodyOf(request)
    writes.spec.push(body)
    const queued = take('spec', request)
    if (queued) return queued
    const current = view()
    current.cases = (body.cases as Record<string, unknown>[]).map(item => ({
      ...item, execution_mode: item.check === 'code' ? 'automated' : item.checker === 'human' ? 'manual' : item.checker === 'external' ? 'external' : 'ai',
    }))
    if (body.title !== undefined) current.title = body.title
    return revision(Number(body.expected_revision))
  })
  apiFake.on('POST /api/v2/flows/:flow/nodes/:node/slots/:slot/document/test-brief/revisions', (request) => {
    writes.brief.push(bodyOf(request))
    const queued = take('brief', request)
    if (queued) return queued
    server.brief = String(bodyOf(request).text ?? '')
    return revision(Number(bodyOf(request).expected_revision))
  })

  // The remarks of the TS document and their resolution (`/api/v1/documents/:doc/test-spec/remarks/:remark`).
  apiFake.on('GET /api/v1/documents/:doc/test-spec/remarks', () => apiFake.ok({ doc_id: TS_DOC, remarks: server.remarks }))
  apiFake.on('PATCH /api/v1/documents/:doc/test-spec/remarks/:remark', (request) => {
    const queued = take('remark', request)
    if (queued) return queued
    const id = segment(request, 7)
    server.remarks = server.remarks.map((row) => (row.remark_id === id ? { ...row, state: bodyOf(request).state, resolved_by: 'Kim' } : row))
    return apiFake.ok(server.remarks.find((row) => row.remark_id === id) ?? {})
  })

  // The case evidence listing, and the card's own code-case time limit (a held read answers on its release).
  apiFake.on('GET /api/v1/documents/:doc/test-spec/evidence', () => apiFake.ok(server.evidence))
  apiFake.on('GET /api/v1/me/card-run-defaults', () => {
    if (gate !== null) return gate.reply
    return server.myTimeout === null ? notFound() : apiFake.ok(runDefaults(server.myTimeout))
  })
  return server
}

/** The source the raw editor starts with: a frontmatter, a heading, a kept section and trailing spaces the save must keep. */
export const KEPT_SOURCE = '---\ntest_contract_version: 2\n---\n# Keep H1\n\n## 시험 사양\n...\n\n## Notes\nPreserve me  \n'

/** The two cases of the window tests; every field is set, so a test can see what a save keeps and what it changes. */
export const fullCases = () => [
  { case_id: 'TC-1', title: 'Sort', category: 'boundary', requirement: 'R §1', execution_mode: 'automated', required: true,
    precondition: null, input: 'hidden input\nwith spaces  ', procedure: '1. Run\n2. Check', expected: 'Sorted', check_points: 'hidden checks', automation_ref: 'tests/sort.py::test_sort', test_assets: 'fixtures/data.json' },
  { case_id: 'TC-2', title: 'Manual', category: 'regression', requirement: 'R §2', execution_mode: 'manual', required: false,
    precondition: 'Ready', input: 'other input', procedure: 'Look', expected: 'Visible', check_points: 'other checks', automation_ref: 'keep/old.py', test_assets: 'other.png' },
]

/** The explicit F81 structured write projection of the two legacy cases above. Legacy requirement and
 * precondition become content; the hidden fields survive unchanged, but old execution_mode is not sent. */
export const fullCasePayloads = () => [
  { case_id: 'TC-1', title: 'Sort', content: 'R §1', check: 'code', checker: null, category: 'boundary',
    required: true, input: 'hidden input\nwith spaces  ', procedure: '1. Run\n2. Check', expected: 'Sorted',
    check_points: 'hidden checks', automation_ref: 'tests/sort.py::test_sort', test_assets: 'fixtures/data.json' },
  { case_id: 'TC-2', title: 'Manual', content: 'R §2\nReady', check: 'manual', checker: 'human', category: 'regression',
    required: false, input: 'other input', procedure: 'Look', expected: 'Visible', check_points: 'other checks',
    automation_ref: 'keep/old.py', test_assets: 'other.png' },
]

/** The TS view the window tests start from: the kept title and intro and the two full cases; `fields` replace any. */
export function keptView(fields: Record<string, unknown> = {}): Record<string, unknown> {
  return tsDocument({ title: 'Keep H1', intro: 'Keep intro', cases: fullCases(), ...fields })
}

/** Replace fields of the TS document's view for the next reads (cases, errors, results, the basis). */
export function setView(server: WindowServer, fields: Record<string, unknown>): void {
  Object.assign(server.views.get(TS_DOC) ?? {}, fields)
}

/** A successful save's answer for the request's expected revision (the card's confirmation shape). */
export const savedAnswer = (expected: number) => apiFake.ok({ ok: true, doc_id: TS_DOC, revision_no: expected + 1, updated_at: 'u', replayed: false, line: {} })

/** A queued save that writes `fields` into the TS view (the server's state after that save), then answers as saved. */
export function savedWith(server: WindowServer, fields: Record<string, unknown>): (request: RecordedRequest) => Reply {
  return (request) => {
    setView(server, fields)
    return savedAnswer(Number((request.body as { expected_revision: number }).expected_revision))
  }
}

/** Replace the TS document's view with a fresh fixture view (the fixture's defaults plus `fields`). */
export function replaceView(server: WindowServer, fields: Record<string, unknown>): void {
  server.views.set(TS_DOC, tsDocument(fields))
}
