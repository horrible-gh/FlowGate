// A small server for the kind switch specs: the root documents of one unassigned Flow, the AI activity of its group and the root-type converter.
import { apiFake, type RecordedRequest, type Reply } from '@testkit/network/apiFake'
import { httpError, serverError } from '@testkit/network/httpErrors'
import { UNASSIGNED_GRAPH, UNASSIGNED_REQ_NODE } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import { answerReadsNotFound } from '@testkit/seed/features/designer/inspector/silentReads'

export const FLOW = UNASSIGNED_GRAPH.flowId
export const ROOT_R = UNASSIGNED_REQ_NODE.document!.docId
export const ROOT_B = `${FLOW}.0001-B`

export const DOCUMENT_ROUTE = 'GET /api/v1/documents/:doc'
export const ACTIVITY_ROUTE = 'GET /api/v1/ai-invoke/active'
export const CONVERT_ROUTE = 'PATCH /api/v1/documents/:doc/root-type'
export const QA_ROUTE = 'GET /api/v1/q/:doc'

export interface RootDocument {
  typeCode: string
  disposed: boolean
}

/** One request to the converter, as it was sent. */
export interface ConvertRequest {
  docId: string
  newType: unknown
  /** The id the switch named itself with (`x-canvas-client-id`), or null. */
  clientId: string | null
}

export interface KindSwitchServer {
  /** The documents the server knows, by id. The root starts as the R document. */
  docs: Map<string, RootDocument>
  /** An AI run owns the group. */
  running: boolean
  /** The next switch is answered with this reply (once). */
  refusal: Reply | null
  /** The switch judgement the document read carries (`root_conversion`), or null for none. */
  judgement: Record<string, unknown> | null
  /** When set, a switch answers a succession (the old document stays); otherwise it renames the document in place. */
  succession: { newDocId?: string; childCount: number } | null
  /** The Q&A thread answer of a document. */
  qa: (docId: string) => unknown
  /** The next read of the judged document state waits; `answer` gives it the reply it had when it was read, `fail` a server error. */
  holdNextDocumentRead: () => { answer: () => void; fail: () => void }
  /** Reads of the document routes, of one document or of all. */
  documentReads: (docId?: string) => RecordedRequest[]
  activityReads: () => RecordedRequest[]
  converts: () => ConvertRequest[]
}

/** A judgement (`root_conversion`) that refuses the switch of the R root with a code. */
export const judgedRefusal = (code: string): Record<string, unknown> => ({
  target_type: 'B', decision: 'refused', mode: null, refusal: { code }, new_doc_id: null, new_doc_exact: false,
  child_count: 0, chained: false, live_root_doc_id: null,
})

export const docIdOf = (request: RecordedRequest): string => decodeURIComponent(request.path.split('/')[4] ?? '')

const headerOf = (request: RecordedRequest, name: string): string | null =>
  Object.entries(request.headers).find(([key]) => key.toLowerCase() === name)?.[1] ?? null

/** Reads of the document routes (`GET /api/v1/documents/:doc`), of one document or of all. */
export const recordedDocumentReads = (docId?: string): RecordedRequest[] =>
  apiFake.requests.filter((request) =>
    request.method === 'GET' && (docId === undefined
      ? /^\/api\/v1\/documents\/[^/]+$/.test(request.path)
      : request.path === `/api/v1/documents/${encodeURIComponent(docId)}`))

/** The requests to the root-type converter, as they were sent. */
export const recordedConverts = (): ConvertRequest[] =>
  apiFake.requests
    .filter((request) => request.method === 'PATCH' && request.path.endsWith('/root-type'))
    .map((request) => ({ docId: docIdOf(request), newType: (request.body as { new_type?: unknown } | null)?.new_type, clientId: headerOf(request, 'x-canvas-client-id') }))

/**
 * Answer the reads and the switch of the root documents. `quietReads` also answers "not found" to every other read, for
 * a spec that mounts the whole Inspector frame (its other parts read on their own).
 */
export function kindSwitchServer(options: { quietReads?: boolean } = {}): KindSwitchServer {
  if (options.quietReads) answerReadsNotFound()
  const server: KindSwitchServer = {
    docs: new Map<string, RootDocument>([[ROOT_R, { typeCode: 'R', disposed: false }]]),
    running: false,
    refusal: null,
    judgement: null,
    succession: null,
    qa: (docId) => ({ qa: { doc_id: docId, status: null, items: [] } }),
    holdNextDocumentRead: undefined as never,
    documentReads: recordedDocumentReads,
    activityReads: () => apiFake.requests.filter((request) => request.method === 'GET' && request.path === '/api/v1/ai-invoke/active'),
    converts: recordedConverts,
  }

  const rowOf = (docId: string, typeCode: string, disposed: boolean, judged: boolean) => ({
    doc_id: docId,
    project_id: 'flowgate',
    group_id: FLOW,
    type_code: typeCode,
    seq: 1,
    title: '새 요구사항',
    status: 'draft',
    doc_review_status: null,
    group_disposed: disposed,
    converted_from: null,
    converted_to: null,
    live_root_doc_id: docId,
    ...(judged && server.judgement ? { root_conversion: { read_at: '2026-10-16T10:04:50.007+09:00', ...server.judgement } } : {}),
  })

  const document: (request: RecordedRequest) => Reply = (request) => {
    const docId = docIdOf(request)
    const doc = server.docs.get(docId)
    if (!doc) return httpError(404, { detail: `Document not found: ${docId}` })
    return apiFake.ok(rowOf(docId, doc.typeCode, doc.disposed, request.query.include === 'root_conversion'))
  }

  const activity: (request: RecordedRequest) => Reply = (request) =>
    apiFake.ok(
      server.running
        ? { ok: true, active: true, run_id: 'run_1', status: 'running', group_id: request.query.group_id }
        : { ok: true, active: false, group_id: request.query.group_id },
    )

  const convert: (request: RecordedRequest) => Reply = (request) => {
    if (server.refusal) {
      const reply = server.refusal
      server.refusal = null
      return reply
    }
    const docId = docIdOf(request)
    const doc = server.docs.get(docId)
    if (!doc) return httpError(404, { detail: `Document not found: ${docId}` })
    const newType = (request.body as { new_type: string }).new_type
    const renamed = docId.replace(/-[RB]$/, `-${newType}`)
    if (server.succession) {
      const nextId = server.succession.newDocId ?? renamed
      return apiFake.ok({
        data: rowOf(nextId, newType, doc.disposed, false),
        conversion: { mode: 'succession', old_doc_id: docId, new_doc_id: nextId, child_count: server.succession.childCount },
      })
    }
    server.docs.delete(docId)
    server.docs.set(renamed, { ...doc, typeCode: newType })
    return apiFake.ok({ data: rowOf(renamed, newType, doc.disposed, false) })
  }

  apiFake.on(DOCUMENT_ROUTE, document)
  apiFake.on(ACTIVITY_ROUTE, activity)
  apiFake.on(CONVERT_ROUTE, convert)
  apiFake.on(QA_ROUTE, (request) => apiFake.ok(server.qa(docIdOf(request))))

  server.holdNextDocumentRead = () => {
    const held = apiFake.hold()
    let asRead: Reply | null = null
    apiFake.on(DOCUMENT_ROUTE, (request) => {
      if (asRead || request.query.include !== 'root_conversion') return document(request)
      asRead = document(request)
      return held.reply
    })
    return {
      answer: () => {
        if (!asRead) throw new Error('kindSwitchServer: the held read has not reached the server')
        held.release(asRead)
      },
      fail: () => held.release(serverError()),
    }
  }
  return server
}
