// Chat quick messages API adapter. Quick messages belong to the signed-in account, not to a project: the same list shows
// in every project, there are no shared (project) quick messages, and the row needs no project permission.
//
//   list   GET    /api/v1/me/quick-messages        -> { data: [{ id, title, message, kind: 'sticky' | 'once', sort_order, updated_at }] }
//          Only the caller's own rows. Ordered by sort_order, id.
//   create POST   /api/v1/me/quick-messages        { title, message, kind, sort_order } -> 201 row
//   update PATCH  /api/v1/me/quick-messages/{id}   { title?, message?, kind?, sort_order? } -> row
//   delete DELETE /api/v1/me/quick-messages/{id}   -> { detail: 'deleted' }   (404 = already gone)
//   order  PATCH  /api/v1/me/quick-messages/{id}   { sort_order } for every row whose position changed (a failed save is
//          undone by writing the old sort_order of every row back, after all requests of the save have finished)
//
// Whoever reads the list may add / edit / delete / reorder their own rows; another person's rows are never visible.
// The document "message management" (project messages, usage=document) is a different API and is not touched here.
//
// A blank title / text or a title over 12 characters is refused here before any call (the server answers 422 too).

import { deleteRequest, getRequest, patchRequest, postRequest } from '@shared/api'

/** 'sticky' = Continuous (stays on until pressed again, survives F5); 'once' = Once (off after one send). */
export type QuickMessageKind = 'sticky' | 'once'

export interface QuickMessage {
  readonly id: number
  /** Short button label (up to 12 characters). */
  readonly title: string
  /** The text appended to the outgoing chat message. */
  readonly message: string
  readonly kind: QuickMessageKind
  readonly sortOrder: number
}

type Raw = Record<string, unknown>

export const quickMessagesPath = '/api/v1/me/quick-messages'

/** One row of the list -> QuickMessage; rows without an id or text are dropped. */
export function toQuickMessage(value: unknown): QuickMessage | null {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return null
  const row = value as Raw
  const id = typeof row.id === 'number' && Number.isInteger(row.id) ? row.id : null
  const message = typeof row.message === 'string' ? row.message.trim() : ''
  if (id === null || !message) return null
  const rawTitle = typeof row.title === 'string' ? row.title.trim() : ''
  return {
    id,
    title: rawTitle || message.slice(0, 12),
    message,
    kind: row.kind === 'sticky' ? 'sticky' : 'once',
    sortOrder: typeof row.sort_order === 'number' && Number.isFinite(row.sort_order) ? row.sort_order : 0,
  }
}

export const QUICK_TITLE_MAX = 12

/** What the add / edit window sends. */
export interface QuickMessageInput {
  readonly title: string
  readonly message: string
  readonly kind: QuickMessageKind
}

export type QuickMessageInputProblem = 'title' | 'message'

/** The first blank / too long field of an input, or null when it can be saved. */
export function checkQuickMessageInput(input: QuickMessageInput): QuickMessageInputProblem | null {
  const title = input.title.trim()
  if (!title || [...title].length > QUICK_TITLE_MAX) return 'title'
  if (!input.message.trim()) return 'message'
  return null
}

const messagePath = (id: number) => `${quickMessagesPath}/${id}`

function rowOrThrow(response: { data?: unknown } | undefined): QuickMessage {
  const row = toQuickMessage(response?.data)
  if (!row) throw new Error('quick_messages_invalid_response')
  return row
}

/** Adds a chat quick message at `sortOrder` and returns the stored row. */
export async function createChatQuickMessage(input: QuickMessageInput, sortOrder: number): Promise<QuickMessage> {
  const response = await postRequest<unknown>(quickMessagesPath, {
    title: input.title.trim(),
    message: input.message.trim(),
    kind: input.kind,
    sort_order: sortOrder,
  })
  return rowOrThrow(response)
}

/** Changes a quick message's title / text / kind and returns the stored row. */
export async function updateChatQuickMessage(id: number, input: QuickMessageInput): Promise<QuickMessage> {
  const response = await patchRequest<unknown>(messagePath(id), {
    title: input.title.trim(),
    message: input.message.trim(),
    kind: input.kind,
  })
  return rowOrThrow(response)
}

/** Deletes a quick message; a row that is already gone (404) counts as deleted. */
export async function deleteChatQuickMessage(id: number): Promise<void> {
  try {
    await deleteRequest(messagePath(id))
  } catch (error) {
    if ((error as { response?: { status?: number } })?.response?.status !== 404) throw error
  }
}

/** Waits until every request has finished (none is left in flight), then rejects with the first failure, if any. */
async function settleAll(requests: Promise<unknown>[]): Promise<void> {
  const results = await Promise.allSettled(requests)
  const failed = results.find((result): result is PromiseRejectedResult => result.status === 'rejected')
  if (failed) throw failed.reason
}

/**
 * Saves a new row order: `order` lists the rows' ids in their new order and gets sort_order 1, 2, 3 … (only changed rows
 * are sent). It settles only after every request has finished, so a rejection means no save is still on its way and part
 * of the order may have been stored.
 */
export async function saveChatQuickMessageOrder(before: readonly QuickMessage[], order: readonly number[]): Promise<void> {
  const known = new Map(before.map((item) => [item.id, item.sortOrder]))
  const changed = order.filter((id, index) => known.has(id) && known.get(id) !== index + 1)
  await settleAll(changed.map((id) => patchRequest(messagePath(id), { sort_order: order.indexOf(id) + 1 })))
}

/**
 * Puts every row of `before` back at its own sort_order. Used after a failed order save: which rows were stored is not
 * known, so all of them are written (the same value again is harmless). Settles after every request has finished and
 * rejects when any of them failed.
 */
export async function restoreChatQuickMessageOrder(before: readonly QuickMessage[]): Promise<void> {
  await settleAll(before.map((item) => patchRequest(messagePath(item.id), { sort_order: item.sortOrder })))
}

/** The signed-in account's chat quick messages in row order. Any failure rejects. */
export async function fetchChatQuickMessages(): Promise<QuickMessage[]> {
  const response = await getRequest<{ data?: unknown }>(quickMessagesPath)
  const data = response?.data?.data
  if (!Array.isArray(data)) throw new Error('quick_messages_invalid_response')
  return data
    .map(toQuickMessage)
    .filter((item): item is QuickMessage => item !== null)
    .sort((a, b) => a.sortOrder - b.sortOrder || a.id - b.id)
}
