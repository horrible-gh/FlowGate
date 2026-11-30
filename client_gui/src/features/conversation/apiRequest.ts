import { extractApiErrorMessage } from '@shared/api'

export const API = '/api/v1'
export const doc = (docId: string) => `${API}/documents/${encodeURIComponent(docId)}`

/** A failed conversation request: the readable message plus the HTTP status / server code. */
export class ConversationRequestError extends Error {
  constructor(message: string, readonly status: number | null, readonly code: string | null, readonly runId: string | null = null) {
    super(message)
    this.name = 'ConversationRequestError'
  }
}

function messageOf(value: unknown): string | null {
  const message = (value as { message?: unknown } | null | undefined)?.message
  return typeof message === 'string' && message.trim() ? message.trim() : null
}

function codeOf(value: unknown): string | null {
  const code = (value as { code?: unknown } | null | undefined)?.code
  return typeof code === 'string' && code ? code : null
}

/** Whether the response body itself carries `text` (a string anywhere in its first levels). */
function bodyCarries(value: unknown, text: string, depth = 0): boolean {
  if (typeof value === 'string') return value.trim() === text
  if (depth > 3 || !value || typeof value !== 'object') return false
  return Object.values(value as Record<string, unknown>).some((child) => bodyCarries(child, text, depth + 1))
}

/**
 * the server's own diagnostic of a failed request — '' without an answer (network /
 * timeout), with an empty body, or when the transport only repeats its own English line. It is told apart
 * by where it came from: a text the response body carries is kept even when the Error repeats it.
 */
function serverDetailOf(error: unknown, answered: boolean, data: Record<string, unknown> | null, code: string | null): string {
  if (!answered) return ''
  const detail = extractApiErrorMessage(error, '').trim() || (messageOf(data?.error) ?? messageOf(data) ?? messageOf(data?.detail) ?? '')
  if (!detail || detail === code) return ''
  const transport = error instanceof Error ? error.message.trim() : ''
  return detail === transport && !bodyCarries(data, detail) ? '' : detail
}

/**
 * a check this app makes itself (an answer without its required field, an id that
 * is not a document id) is no server diagnostic, so it carries no words — the session shows its localized
 * notice only. Status and code stay null as before.
 */
export function clientCheckFailure(): ConversationRequestError {
  return new ConversationRequestError('', null, null)
}

// the message is only the server's own diagnostic ('' when it sent none).
// The session reports a failure as a gui.conversation.notice.* code and passes this message on as
// the notice detail, so a localized notice is never followed by an English general line meaning
// the same thing.
function toRequestError(error: unknown): ConversationRequestError {
  const response = (error as { response?: { status?: number; data?: unknown } } | null)?.response
  const data = (response?.data ?? null) as Record<string, unknown> | null
  // Flat `code` (ai-invoke), the `{ ok: false, error: { code } }` envelope (Conversation
  // contract, the design) or a `detail` object.
  const code = codeOf(data) ?? codeOf(data?.error) ?? codeOf(data?.detail)
  const runId = typeof data?.run_id === 'string' ? data.run_id : null
  return new ConversationRequestError(serverDetailOf(error, response != null, data, code), response?.status ?? null, code, runId)
}

export async function call<T>(request: () => Promise<{ data: T }>): Promise<T> {
  try {
    return (await request()).data
  } catch (error) {
    throw toRequestError(error)
  }
}

/** `project.module.group` → its parts; null when the id is not a v0.1 group id. */
export function splitGroupId(groupId: string): { project: string; module: string; group: string } | null {
  const parts = groupId.split('.')
  if (parts.length < 3 || parts.some((p) => p === '')) return null
  return { project: parts[0], module: parts[1], group: parts.slice(2).join('.') }
}

export const nullableNumber = (value: unknown): number | null => (typeof value === 'number' && Number.isFinite(value) ? value : null)

export const textOrNull = (value: unknown): string | null => (typeof value === 'string' && value.trim() ? value.trim() : null)
