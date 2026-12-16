// The v0.1 memo documents of a Flow as the server answers them: the target document, the paged M-document list and the related-document create.
import { apiFake, type RouteHandle } from '@testkit/network/apiFake'
import { serverError } from '@testkit/network/httpErrors'
import { answerReadsNotFound } from '@testkit/seed/features/designer/inspector/silentReads'

export const MEMO_FLOW = 'flowgate.v02.0048'
/** The document whose memos are read (the document of the shared sequence selection). */
export const MEMO_DOC = `${MEMO_FLOW}.0011-TR`
/** The id the server gives a memo created through the related-document route. */
export const MEMO_CREATED = `${MEMO_FLOW}.0099-M`

export const MEMO_TARGET_ROUTE = `GET /api/v1/documents/${MEMO_DOC}`
export const MEMO_LIST_ROUTE = 'GET /api/v1/documents'
export const MEMO_CREATE_ROUTE = 'POST /api/v1/documents/related'

/** One row of the document list as the server sends it. */
export interface MemoRow {
  readonly doc_id: string
  readonly title: string
  readonly target_id: string
  readonly updated_at: string
}

export const memoRow = (seq: number, title: string, target: string = MEMO_DOC, updatedAt = '2026-10-11T09:00:00Z'): MemoRow => ({
  doc_id: `${MEMO_FLOW}.${String(seq).padStart(4, '0')}-M`,
  title,
  target_id: target,
  updated_at: updatedAt,
})

/** `count` memos of another document, newest first, all newer than the memo of the target document that follows them. */
export const otherMemos = (count: number): MemoRow[] =>
  Array.from({ length: count }, (_, index) => memoRow(9000 - index, `다른 문서 메모 ${index}`, `${MEMO_FLOW}.0001-R`, '2026-10-11T13:00:00Z'))

/** The memo of the target document that lies past the first 500 rows. */
export const SECOND_PAGE_MEMO: MemoRow = memoRow(40, '메모 — 둘째 쪽')

export interface MemoDocumentServer {
  readonly target: RouteHandle
  readonly list: RouteHandle
  readonly create: RouteHandle
  /** The `offset` of every list page asked for so far, in order. */
  offsets(): number[]
}

/**
 * Answer the target document, the Flow's M documents in their order cut by `limit` (at most 500) and `offset`, and a memo
 * create (the created memo joins the list first). Every other read is answered "not found". A page for which `fails(offset)`
 * holds answers 500.
 */
export function memoDocumentServer(rows: readonly MemoRow[], fails: (offset: number) => boolean = () => false): MemoDocumentServer {
  const held = [...rows]
  answerReadsNotFound()
  const target = apiFake.on(MEMO_TARGET_ROUTE, apiFake.ok({ doc_id: MEMO_DOC, project_id: 'flowgate', group_id: MEMO_FLOW, module: 'v02' }))
  const list = apiFake.on(MEMO_LIST_ROUTE, (request) => {
    const limit = Math.min(Number(request.query.limit ?? 100), 500)
    const offset = Number(request.query.offset ?? 0)
    return fails(offset) ? serverError() : apiFake.ok(held.slice(offset, offset + limit))
  })
  const create = apiFake.on(MEMO_CREATE_ROUTE, (request) => {
    const body = request.body as { title: string; target_id: string }
    held.unshift({ doc_id: MEMO_CREATED, title: body.title, target_id: body.target_id, updated_at: '2026-10-11T15:00:00Z' })
    return apiFake.ok({ doc_id: MEMO_CREATED }, 201)
  })
  return { target, list, create, offsets: () => list.requests.map((request) => Number(request.query.offset ?? 0)) }
}
