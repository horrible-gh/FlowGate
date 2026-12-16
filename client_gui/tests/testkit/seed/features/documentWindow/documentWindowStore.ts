// Stored files, document records and their server routes for the document window specs: one body and one record per document.
import { apiFake, type RouteHandle } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import { cardDocumentReplies, type CardDocumentReplies } from '@testkit/seed/features/documentWindow/cardDocumentReplies'

export const WINDOW_FLOW = 'flowgate.v02.0053'
const FRONT = '---\ntitle: 레포트\n---'

export interface DocumentWindowStore {
  /** The stored file of each document (doc_id -> body); a missing entry is a file not written yet. */
  files: Map<string, string>
  /** The document record of each document, as the document read sends it (snake_case). */
  records: Map<string, Record<string, unknown>>
  /** Stores a record; the window opener sees it as an editable document of the test Flow. */
  record: (docId: string, fields: Record<string, unknown>) => void
  /** The card document routes, answered from `files`. */
  cards: CardDocumentReplies
  /** How many times the body of a document was read (the card read and the plain content read both count). */
  contentReads: (docId: string) => number
  /** How many times the record of a document was read. */
  recordReads: (docId: string) => number
  /** Every save sent to the card or standalone document routes, as `[docId, content]`, oldest first. */
  saves: () => Array<[string, string | undefined]>
  /** The route of the record read, for counting its requests. */
  recordRoute: RouteHandle
  /** Documents whose body read answers "file not found" (an unreadable body). */
  unreadable: Set<string>
  /** Documents whose body read fails with a server error. */
  failing: Set<string>
  /** Documents whose record read answers with this status instead of the record (a refusal or a missing document). */
  denied: Map<string, number>
  /** Errors thrown by the next card or standalone saves, one per save, oldest first (a `{ response }` answers its status). */
  saveFailures: unknown[]
}

/** Body text of a document with the frontmatter the stored files carry. */
export const withFront = (body: string): string => `${FRONT}\n${body}`

/** Installs the routes of the stored files and records; call once per test, after setup. */
export function documentWindowStore(): DocumentWindowStore {
  const files = new Map<string, string>()
  const records = new Map<string, Record<string, unknown>>()
  const contentCount = new Map<string, number>()
  const bump = (docId: string) => contentCount.set(docId, (contentCount.get(docId) ?? 0) + 1)
  const unreadable = new Set<string>()
  const failing = new Set<string>()
  const saveFailures: unknown[] = []
  const denied = new Map<string, number>()

  const cards = cardDocumentReplies(
    (docId) => {
      bump(docId)
      if (failing.has(docId)) throw { response: { status: 500, data: {} } }
      if (unreadable.has(docId)) return { missing: true, reason: 'file_not_found' }
      return files.has(docId) ? { content: files.get(docId) } : { missing: true }
    },
    async (docId, content) => {
      const failure = saveFailures.shift()
      if (failure !== undefined) throw failure
      files.set(docId, content ?? '')
    },
  )

  const recordRoute = apiFake.on('GET /api/v1/documents/:doc', (request) => {
    const docId = decodeURIComponent(request.path.split('/')[4] ?? '')
    const status = denied.get(docId)
    if (status) return httpError(status, { detail: 'Refused' })
    const row = records.get(docId)
    return row ? apiFake.ok({ ...row }) : httpError(404, { detail: 'Document not found' })
  })
  // Registered after the record route: a later route wins, so `/documents/content` is this route and not a record.
  apiFake.on('GET /api/v1/documents/content', (request) => {
    const docId = request.query.doc_id ?? ''
    bump(docId)
    if (failing.has(docId)) return httpError(500, { detail: 'Internal error' })
    if (unreadable.has(docId)) return httpError(404, { detail: 'Not found', reason: 'file_not_found' })
    return files.has(docId) ? apiFake.ok({ content: files.get(docId) }) : httpError(404, { detail: 'Not found' })
  })

  return {
    files,
    records,
    record: (docId, fields) => {
      records.set(docId, {
        doc_id: docId,
        project_id: 'flowgate',
        group_id: WINDOW_FLOW,
        type_code: 'TR',
        is_editable: true,
        ...fields,
      })
    },
    cards,
    contentReads: (docId) => contentCount.get(docId) ?? 0,
    recordReads: (docId) => recordRoute.requests.filter((r) => r.path === `/api/v1/documents/${docId}`).length,
    saves: () => [...cards.calls, ...cards.standaloneCalls].map((call) => [call.expectedDocId, call.content]),
    recordRoute,
    unreadable,
    failing,
    saveFailures,
    denied,
  }
}
