// A card's memos as the server holds and answers them: the list, a create, a change and a delete of the Graph card memo API.
import { apiFake, type RecordedRequest, type Reply, type RouteHandle } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import { CARD_FLOW } from '@testkit/seed/features/designer/inspector/cardLineFixtures'

/** The node key of the card the memo specs select. */
export const CARD_MEMO_NODE = 'gn_t'
export const CARD_MEMOS_PATH = `/api/v1/flows/${CARD_FLOW}/nodes/${CARD_MEMO_NODE}/memos`

export const CARD_MEMOS_ROUTE = 'GET /api/v1/flows/:flow/nodes/:node/memos'
export const CARD_MEMO_CREATE_ROUTE = 'POST /api/v1/flows/:flow/nodes/:node/memos'
const MEMO_PATH = '/api/v1/flows/:flow/nodes/:node/memos/:memo'
export const CARD_MEMO_UPDATE_ROUTE = `PATCH ${MEMO_PATH}`

/** One memo as the server sends it. */
export interface CardMemoRow {
  memo_id: string
  title: string
  body: string
  ai_ref: boolean
  created_by: string
  created_at: string
  updated_at: string
  updated_by: string
}

/** A memo row; its body is the title followed by a fixed body-text suffix unless `fields` gives one. */
export function cardMemoRow(id: string, title: string, fields: Partial<CardMemoRow> = {}): CardMemoRow {
  return {
    memo_id: id,
    title,
    body: `${title} 본문`,
    ai_ref: false,
    created_by: 'u1',
    created_at: '2026-10-13T00:00:00Z',
    updated_at: '2026-10-13T00:00:00Z',
    updated_by: 'u1',
    ...fields,
  }
}

/** The two memos most specs start from: the first one is referred to by the AI. */
export const defaultCardMemos = (): CardMemoRow[] => [cardMemoRow('m1', '배경', { ai_ref: true }), cardMemoRow('m2', '주의')]

/** A refused memo call as the server sends it: its error code, message and parameters. */
export const memoRefusal = (status: number, code: string, message = '', params: Record<string, unknown> = {}): Reply =>
  httpError(status, { ok: false, error: { code, message, params } })

export interface CardMemoServer {
  /** The memos the server holds, in written order. Change the array to change the next answers. */
  stored: CardMemoRow[]
  readonly list: RouteHandle
  readonly create: RouteHandle
  readonly update: RouteHandle
  readonly remove: RouteHandle
}

export interface CardMemoServerOptions {
  /** The answer to the first list read (the later reads answer the memos). */
  firstRead?: Reply
}

const segment = (request: RecordedRequest, index: number): string => request.path.split('/')[index] ?? ''

/**
 * Answer the card memo API of every node: the memos of `gn_t` (the others have none), a create that gives the next id
 * (`m3` after two), a change of the fields sent and a delete. Register the quiet reads of the Frame before it.
 */
export function cardMemoServer(initial: readonly CardMemoRow[] = defaultCardMemos(), options: CardMemoServerOptions = {}): CardMemoServer {
  const server = { stored: [...initial] } as CardMemoServer
  let reads = 0
  const missing = () => memoRefusal(404, 'memo_not_found', '', {})
  const list = apiFake.on(CARD_MEMOS_ROUTE, (request) => {
    reads += 1
    if (reads === 1 && options.firstRead) return options.firstRead
    const node = segment(request, 6)
    return apiFake.ok({ ok: true, flow_id: CARD_FLOW, node_key: node, memos: node === CARD_MEMO_NODE ? server.stored : [] })
  })
  const create = apiFake.on(CARD_MEMO_CREATE_ROUTE, (request) => {
    const body = request.body as { title: string; body?: string; ai_ref?: boolean }
    const memo = cardMemoRow(`m${server.stored.length + 1}`, body.title, { body: body.body ?? '', ai_ref: body.ai_ref ?? false })
    server.stored.push(memo)
    return apiFake.ok({ ok: true, memo }, 201)
  })
  const update = apiFake.on(CARD_MEMO_UPDATE_ROUTE, (request) => {
    const memo = server.stored.find((item) => item.memo_id === segment(request, 8))
    if (!memo) return missing()
    Object.assign(memo, request.body)
    return apiFake.ok({ ok: true, memo })
  })
  const remove = apiFake.on(`DELETE ${MEMO_PATH}`, (request) => {
    const id = segment(request, 8)
    if (!server.stored.some((item) => item.memo_id === id)) return missing()
    server.stored = server.stored.filter((item) => item.memo_id !== id)
    return apiFake.ok({ ok: true, memo_id: id, deleted: true })
  })
  Object.assign(server, { list, create, update, remove })
  return server
}
