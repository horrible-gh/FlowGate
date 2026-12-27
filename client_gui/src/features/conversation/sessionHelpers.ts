// Conversation session helpers: request error checks, request ids and the default wait.
import { ConversationRequestError } from './api'
import { textIds } from './messageTexts'

/**
 * (WP answer 2): the server refused an edit / edit-once source access because the Flow's Graph
 * run is running, paused or stopping (409 `graph_run_locked`).
 */
export function isSourceLocked(error: unknown): boolean {
  return error instanceof ConversationRequestError && error.code === 'graph_run_locked'
}

/** the request got no answer (timeout / network); the server may still have acted. */
export function isNoResponse(error: unknown): boolean {
  return error instanceof ConversationRequestError && error.status === null
}

/** the server is still admitting the first request of this same press; ask again shortly. */
export function isStartPending(error: unknown): boolean {
  return error instanceof ConversationRequestError && error.status === 409 && error.code === 'start_pending'
}

/** one id per AI-call press (`client_request_id`, 8..200 of [A-Za-z0-9._:-]). */
export function newStartRequest(): string {
  const random = globalThis.crypto?.randomUUID?.() ?? `${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`
  return `run-${random}`
}

/** a fresh create intent id (`client_request_id`, 8..200 of [A-Za-z0-9._:-]). */
export function newCreateIntent(): string {
  const random = globalThis.crypto?.randomUUID?.() ?? `${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`
  return `chat-${random}`
}

export function messageOf(error: unknown): string {
  return error instanceof Error ? error.message : String(error)
}

export const defaultSleep = (ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms))

/** B: the server stopped this press before it started anything (409 `start_cancelled`). */
export function isStartCancelled(error: unknown): boolean {
  return error instanceof ConversationRequestError && error.status === 409 && error.code === 'start_cancelled'
}

/**
 * two sends are the same message only when the text AND the image list (ids, in order) are the
 * same. The same idempotency key may only go out again with the images it first went with (the server refuses a key
 * reused with other images), so a failed bubble is reused only for an equal image list.
 */
export function sameImageIds(a: readonly string[] | undefined, b: readonly string[] | undefined): boolean {
  const left = a ?? []
  const right = b ?? []
  return left.length === right.length && left.every((id, index) => id === right[index])
}

/** Like the images: a key may only go out again with the text files it first went with. */
export function sameTexts(a: readonly { textId: string }[] | undefined, b: readonly { textId: string }[] | undefined): boolean {
  return sameImageIds(textIds(a), textIds(b))
}

/** Like the images: a key may only go out again with the voice recording it first went with. */
export function sameAudio(a: string | undefined, b: string | undefined): boolean {
  return (a ?? '') === (b ?? '')
}

/** the server refused to make the chat for good (also the readOnly meanings: 403, disposed). */
export function isTerminalCreateFailure(error: unknown): boolean {
  return error instanceof ConversationRequestError && error.status !== null &&
    ([400, 403, 404, 409, 422].includes(error.status) || error.code === 'conversation_group_disposed')
}
