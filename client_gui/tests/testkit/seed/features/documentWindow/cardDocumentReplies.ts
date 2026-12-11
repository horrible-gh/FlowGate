// Server replies of the card document routes of the document window, answered from a stored body per document.
import type { CardDocumentContext } from '@/features/document'
import { apiFake, type Reply, type RouteHandle } from '@testkit/network/apiFake'
import { deferred } from '@testkit/time/deferred'

/** What the stored file of a document looks like to a read: its text, or that it is missing or unreadable. */
interface StoredFile {
  content?: unknown
  missing?: boolean
  state?: string
  reason?: string
}

type Maybe<T> = T | Promise<T>

/** Reads the stored body of a document (the window specs keep their files in a map). */
export type ContentRead = (docId: string) => Maybe<StoredFile | undefined>
/** Writes the saved text of a document. A rejection becomes the failed reply: an error with `response` is its status and body, any other is a lost connection. */
export type ContentSave = (docId: string, content: string | undefined) => Maybe<unknown>

interface SentRevision {
  expectedDocId: string
  expectedRevision: number
  idempotencyKey: string
  content?: string
}

interface RevisionBody {
  expected_doc_id?: string
  expected_revision: number
  idempotency_key: string
  content?: string
}

export interface CardDocumentRoutes {
  cardRead: RouteHandle
  cardRevise: RouteHandle
  standaloneRead: RouteHandle
  standaloneRevise: RouteHandle
}

export interface CardDocumentReplies {
  /** The revision number of each document; a save moves it to the saved revision plus one. */
  revisions: Map<string, number>
  /** Current document bound to a card node; absent means the original document id in that node key. */
  bindings: Map<string, string>
  /** Every save sent to a card route, in order. */
  calls: SentRevision[]
  /** Every save sent to the standalone document route, in order (never mixed with `calls`). */
  standaloneCalls: Array<SentRevision & { docId: string }>
  /** What the server says about a document on a standalone read (default `non_card`). */
  editPaths: Map<string, string>
  routes: CardDocumentRoutes
}

/**
 * The card coordinates an opener hands for a document. The Flow and slot are fixed; the node key carries the document id so
 * that one route can answer for several documents.
 */
export const cardContext = (docId: string): CardDocumentContext => ({
  projectId: 'flowgate',
  flowId: 'flowgate.v02.0053',
  nodeKey: `doc:${docId}`,
  ownerSlot: 'instruction',
  openedDocId: docId,
})

const segmentOf = (path: string, index: number): string => decodeURIComponent(path.split('/')[index] ?? '')

/** A reply that comes when `work` finishes; a failure becomes the error reply it describes. */
function afterwards(work: () => Promise<Reply>): Reply {
  const gate = deferred<Reply>()
  void work().then(gate.resolve, (error: unknown) => {
    const response = (error as { response?: { status?: number; data?: unknown } } | null)?.response
    gate.resolve(response?.status ? { kind: 'response', status: response.status, data: response.data } : { kind: 'networkError' })
  })
  return { kind: 'hold', gate }
}

/**
 * Answer the card document read and save routes, the standalone document read and save routes, from `contentRead` and
 * `contentSave`: the window specs state the stored file once, and the requests keep the real shapes with one revision counter
 * per document.
 */
export function cardDocumentReplies(contentRead: ContentRead, contentSave: ContentSave): CardDocumentReplies {
  const revisions = new Map<string, number>()
  const bindings = new Map<string, string>()
  const calls: SentRevision[] = []
  const standaloneCalls: Array<SentRevision & { docId: string }> = []
  const editPaths = new Map<string, string>()
  const revisionOf = (docId: string) => revisions.get(docId) ?? 0

  async function snapshotOf(docId: string): Promise<Record<string, unknown>> {
    const read = await contentRead(docId)
    const base = { doc_id: docId, revision_no: revisionOf(docId), updated_at: 't', line: {} }
    if (read && (read.missing === true || read.state === 'unreadable')) {
      return { ...base, content: null, body_state: read.reason ?? 'file_path_missing' }
    }
    return { ...base, content: typeof read?.content === 'string' ? read.content : '', body_state: 'readable' }
  }

  const cardDocId = (path: string) => {
    const original = segmentOf(path, 6).replace(/^doc:/, '')
    return bindings.get(original) ?? original
  }
  const sent = (body: RevisionBody, docId: string): SentRevision => ({
    expectedDocId: docId,
    expectedRevision: body.expected_revision,
    idempotencyKey: body.idempotency_key,
    content: body.content,
  })

  return {
    revisions,
    bindings,
    calls,
    standaloneCalls,
    editPaths,
    routes: {
      cardRead: apiFake.on('GET /api/v2/flows/:flow/nodes/:node/slots/:slot/document', (request) =>
        afterwards(async () => apiFake.ok(await snapshotOf(cardDocId(request.path)))),
      ),
      cardRevise: apiFake.on('POST /api/v2/flows/:flow/nodes/:node/slots/:slot/document/revisions', (request) =>
        afterwards(async () => {
          const body = request.body as RevisionBody
          const docId = body.expected_doc_id ?? cardDocId(request.path)
          calls.push(sent(body, docId))
          await contentSave(docId, body.content)
          revisions.set(docId, body.expected_revision + 1)
          return apiFake.ok({
            ok: true,
            server_ts: 't',
            doc_id: docId,
            revision_no: body.expected_revision + 1,
            updated_at: 'u',
            replayed: false,
            line: { slot: segmentOf(request.path, 8) },
          })
        }),
      ),
      standaloneRead: apiFake.on('GET /api/v2/documents/:doc', (request) =>
        afterwards(async () => {
          const docId = segmentOf(request.path, 4)
          return apiFake.ok({ ...(await snapshotOf(docId)), line: null, edit_path: editPaths.get(docId) ?? 'non_card' })
        }),
      ),
      standaloneRevise: apiFake.on('POST /api/v2/documents/:doc/revisions', (request) =>
        afterwards(async () => {
          const docId = segmentOf(request.path, 4)
          const body = request.body as RevisionBody
          standaloneCalls.push({ docId, ...sent(body, docId) })
          await contentSave(docId, body.content)
          revisions.set(docId, body.expected_revision + 1)
          return apiFake.ok({
            ok: true,
            server_ts: 't',
            doc_id: docId,
            revision_no: body.expected_revision + 1,
            updated_at: 'u',
            replayed: false,
            edit_path: 'non_card',
          })
        }),
      ),
    },
  }
}
