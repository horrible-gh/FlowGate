// Conversation session browser storage: start stops kept until the server answered them and the outbox of unconfirmed sends.
import { storedTexts } from './messageTexts'
import type { SubmissionPhase } from './submissionTrace'
import type { SendFailure } from './timeline'
import type { SendAction, TurnText } from './types'

// B: a stop pressed while the AI call was starting is kept in this tab's sessionStorage until the
// server answered it, so an F5 in between still delivers it (the server keeps the stop under the press's request id).
const START_STOPS_KEY = 'flowgate.conversation.startStops' // fg-legacy-ref: storage-key (stored browser key, not a module path; renaming drops pending stops)
const START_STOP_TTL_MS = 30 * 60 * 1000
interface StoredStartStop { userId: string; chatId: string; requestId: string; at: number }

export function readStartStops(): StoredStartStop[] {
  try {
    const raw = globalThis.sessionStorage?.getItem(START_STOPS_KEY)
    const list: unknown = raw ? JSON.parse(raw) : []
    if (!Array.isArray(list)) return []
    return list.filter((e): e is StoredStartStop => !!e && typeof e.userId === 'string' && typeof e.chatId === 'string' &&
      typeof e.requestId === 'string' && typeof e.at === 'number' && Date.now() - e.at < START_STOP_TTL_MS)
  } catch {
    return []
  }
}

function writeStartStops(list: StoredStartStop[]): void {
  try {
    if (list.length) globalThis.sessionStorage?.setItem(START_STOPS_KEY, JSON.stringify(list))
    else globalThis.sessionStorage?.removeItem(START_STOPS_KEY)
  } catch {
    // Storage unavailable: the stop still goes out now; only the F5 replay is lost.
  }
}

export function rememberStartStop(entry: StoredStartStop): void {
  writeStartStops([...readStartStops().filter((e) => e.requestId !== entry.requestId), entry])
}

export function forgetStartStop(requestId: string): void {
  writeStartStops(readStartStops().filter((e) => e.requestId !== requestId))
}

// every send the server has not confirmed yet is kept in this browser's localStorage, per signed-in
// user and project, until the server answers it: an F5 or a closed panel no longer loses it. A new session of the same
// user restores the entries of the Flow it opens: a message whose chat exists and that was still on its way is shown
// Sending and sent again with the SAME idempotency key (the server answers a stored turn by that key, never a second
// one); a message whose sending had already failed comes back as the failed bubble with its retry; the first message
// of a chat never confirmed made comes back as a failed bubble in its draft — a reload never creates a chat by itself.
// An entry goes once the server stored the message, or refused it for good (400 / 404 / 409 / 422: the failed bubble
// stays on screen with its same-key retry). Another user's session never reads them; entries older than OUTBOX_TTL_MS
// are dropped.
export const OUTBOX_TTL_MS = 24 * 60 * 60 * 1000
const OUTBOX_LIMIT = 50
const OUTBOX_KEY = /^flowgate\.user\..+\.chat\.outbox\./
/** A send's state when it was last written: creating / loading its chat (first message), sending, failed. */
export type StoredSendPhase = SubmissionPhase['phase']
export interface StoredSend {
  localId: string
  idempotencyKey: string
  body: string
  basedOnSeq: number
  /** The bubble's time (ISO); the TTL counts from it. */
  createdAt: string
  projectId: string
  groupId: string
  /** The chat it goes to; null while that chat is not made (a first message, then `intentId` is its draft). */
  chatId: string | null
  intentId: string | null
  createIntentId: string | null
  phase: StoredSendPhase
  providerId: string
  sendAction?: SendAction
  /** ids of the message images the message carries (sent again with the same key after F5). */
  images?: string[]
  /** the text files the message carries (sent again by id; the rest is what the bubble's chips show). */
  texts?: TurnText[]
  /** Id of the voice recording the message carries (sent again with the same key after F5). */
  audio?: string
  /** The stamp of the stored draft its text was sent from. Absent: no draft goes with it (also an entry kept before this field). */
  draftStamp?: string
}

export function outboxStorageKey(userId: string, projectId: string): string {
  return `flowgate.user.${userId}.chat.outbox.${encodeURIComponent(projectId)}`
}

function validStoredSend(value: unknown): value is StoredSend {
  const e = value as Partial<StoredSend> | null
  return !!e && typeof e.localId === 'string' && typeof e.idempotencyKey === 'string' && !!e.idempotencyKey &&
    typeof e.body === 'string' && (!!e.body.trim() || (Array.isArray(e.images) && e.images.some((id) => typeof id === 'string')) || storedTexts(e.texts).length > 0) && typeof e.basedOnSeq === 'number' && typeof e.createdAt === 'string' &&
    typeof e.projectId === 'string' && typeof e.groupId === 'string' && (e.chatId === null || typeof e.chatId === 'string') &&
    (e.intentId === null || typeof e.intentId === 'string') && (e.chatId !== null || !!e.intentId) &&
    ['creating', 'loading', 'sending', 'failed'].includes(e.phase as string) && typeof e.providerId === 'string'
}

function storedFresh(entry: StoredSend, now: number): boolean {
  const at = Date.parse(entry.createdAt)
  return Number.isFinite(at) && now - at < OUTBOX_TTL_MS
}

function writeStoredList(key: string, list: StoredSend[]): void {
  try {
    if (list.length) localStorage.setItem(key, JSON.stringify(list.slice(-OUTBOX_LIMIT)))
    else localStorage.removeItem(key)
  } catch {
    // Storage unavailable or full: the send still goes out now; only the F5 restore is lost.
  }
}

/** The valid, unexpired entries under `key`; anything else found there is dropped from storage. */
function readStoredList(key: string, now = Date.now()): StoredSend[] {
  try {
    const raw = localStorage.getItem(key)
    if (!raw) return []
    const parsed: unknown = JSON.parse(raw)
    const list = Array.isArray(parsed) ? parsed : []
    const kept = list.filter((e): e is StoredSend => validStoredSend(e) && storedFresh(e, now))
    if (kept.length !== list.length) writeStoredList(key, kept)
    return kept
  } catch {
    writeStoredList(key, [])
    return []
  }
}

export function readStoredSends(userId: string, projectId: string, now = Date.now()): StoredSend[] {
  return readStoredList(outboxStorageKey(userId, projectId), now)
}

export function keepStoredSend(userId: string, entry: StoredSend): void {
  const key = outboxStorageKey(userId, entry.projectId)
  writeStoredList(key, [...readStoredList(key).filter((e) => e.localId !== entry.localId), entry])
}

export function patchStoredSend(userId: string, projectId: string, localId: string, patch: Partial<Pick<StoredSend, 'chatId' | 'phase' | 'basedOnSeq'>>): void {
  const key = outboxStorageKey(userId, projectId)
  const list = readStoredList(key)
  if (list.some((e) => e.localId === localId)) writeStoredList(key, list.map((e) => e.localId === localId ? { ...e, ...patch } : e))
}

export function forgetStoredSend(userId: string, projectId: string, localId: string): void {
  const key = outboxStorageKey(userId, projectId)
  const list = readStoredList(key)
  if (list.some((e) => e.localId === localId)) writeStoredList(key, list.filter((e) => e.localId !== localId))
}

/** Drops the expired entries of every user of this browser (each user's list is otherwise read only by that user). */
export function sweepStoredSends(now = Date.now()): void {
  try {
    const keys: string[] = []
    for (let i = 0; i < localStorage.length; i++) {
      const key = localStorage.key(i)
      if (key && OUTBOX_KEY.test(key)) keys.push(key)
    }
    for (const key of keys) readStoredList(key, now)
  } catch {
    // Best effort.
  }
}

/** the server refused this message for good; resending it (now or after F5) cannot help. */
export function isTerminalSendFailure(failure: SendFailure): boolean {
  return failure.status != null && [400, 404, 409, 422].includes(failure.status)
}

/** 0060: the try got no answer or the server was failing — the same message may simply be sent again. */
export function isInterruptedSendFailure(failure: SendFailure | null | undefined): boolean {
  return !!failure && !isTerminalSendFailure(failure) && (failure.status == null || failure.status >= 500)
}
