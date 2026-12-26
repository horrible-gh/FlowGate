// unsent composer text per chat. Same browser key as the v0.1
// ConversationView (`flowgate.user.<user>.chat.drafts.<docId>`), so a draft typed in one
// generation of the screen is still there in the other. Best effort: storage failures never
// block typing or sending.

import type { TurnText } from './types'

export function draftUserId(): string {
  try {
    const token = (window as unknown as { __accessToken__?: string }).__accessToken__
    if (!token) return 'guest'
    const payload = JSON.parse(atob(token.split('.')[1])) as { username?: string; sub?: string; user_id?: string }
    return String(payload.username ?? payload.sub ?? payload.user_id ?? 'guest')
  } catch {
    return 'guest'
  }
}

/** A fixed owner, including the user at the time typing/sending started. */
export interface DraftOwner {
  userId: string
  projectId: string
  groupId: string
  intentId: string
  chatId: string | null
}

export interface DraftSendSnapshot {
  owner: DraftOwner
  body: string
  revision: number
  /** ids of the uploaded message images sent with the text (the composer's ready thumbnails). */
  images?: string[]
  /** the text files sent with it (the composer's ready chips), with what a chip shows of each. */
  texts?: TurnText[]
  /** Id of an uploaded voice recording sent as this message (the body is its transcript). */
  audio?: string
  createIntentId?: string
  createdChatId?: string
}

type DraftTarget = string | DraftOwner
const intentFallback = new Map<string, string>()
const freshIntent = () => globalThis.crypto?.randomUUID?.() ?? `${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`
const scopeKey = (scope: Pick<DraftOwner, 'userId' | 'projectId' | 'groupId'>) =>
  `flowgate.user.${scope.userId}.chat.draft-intents.${encodeURIComponent(scope.projectId)}.${encodeURIComponent(scope.groupId)}`

/** The latest unsent intent survives re-entry; [+] explicitly allocates a different one. */
export function draftIntent(scope: Pick<DraftOwner, 'userId' | 'projectId' | 'groupId'>, fresh = false): string {
  const key = `${scopeKey(scope)}.current`
  let intent = intentFallback.get(key)
  try { intent = localStorage.getItem(key) ?? intent } catch { /* best effort */ }
  if (fresh || !intent) intent = freshIntent()
  intentFallback.set(key, intent)
  try { localStorage.setItem(key, intent) } catch { /* best effort */ }
  return intent
}

/** Separate from the draft id, but stable for retries/re-entry of that same draft. */
export function draftCreateIntent(owner: DraftOwner): string {
  const key = `${scopeKey(owner)}.${encodeURIComponent(owner.intentId)}.create-intent`
  let intent = intentFallback.get(key)
  try { intent = localStorage.getItem(key) ?? intent } catch { /* best effort */ }
  if (!intent) intent = `chat-${freshIntent()}`
  intentFallback.set(key, intent)
  try { localStorage.setItem(key, intent) } catch { /* best effort */ }
  return intent
}

export function draftKey(target: DraftTarget): string {
  if (typeof target === 'string') return `flowgate.user.${draftUserId()}.chat.drafts.${target}`
  // Confirmed CH keys retain the v0.1 format and existing values are never migrated.
  if (target.chatId) return `flowgate.user.${target.userId}.chat.drafts.${target.chatId}`
  return `${scopeKey(target)}.${encodeURIComponent(target.intentId)}.text`
}

export function loadDraft(target: DraftTarget | null): string {
  if (!target) return ''
  try {
    return localStorage.getItem(draftKey(target)) ?? ''
  } catch {
    return ''
  }
}

export function saveDraft(target: DraftTarget | null, value: string): void {
  if (!target) return
  try {
    if (value === '') localStorage.removeItem(draftKey(target))
    else localStorage.setItem(draftKey(target), value)
  } catch {
    /* best effort */
  }
}

// the draft's attached message images are kept as their image ids only (the bytes live on the
// server for 24 hours; one the server already cleaned up is shown as gone when the draft is read again). A separate key
// beside the text, so the v0.1 text key keeps its format.
const imagesKey = (target: DraftTarget) => `${draftKey(target)}.images`

export function loadDraftImages(target: DraftTarget | null): string[] {
  if (!target) return []
  try {
    const raw = JSON.parse(localStorage.getItem(imagesKey(target)) ?? '[]')
    return Array.isArray(raw) ? raw.filter((id): id is string => typeof id === 'string' && id !== '') : []
  } catch {
    return []
  }
}

/**
 * a pasted text chip of the draft. A file the server keeps is stored as what its chip shows. While there is no such file
 * (`textId` empty) the text itself is in this browser's IndexedDB under `keptAs` (draftTextStore.ts); `text` holds it
 * only until it is there, or where there is no IndexedDB.
 */
export interface DraftText extends TurnText {
  big?: boolean
  keptAs?: string
  text?: string
}
const textsKey = (target: DraftTarget) => `${draftKey(target)}.texts`

export function loadDraftTexts(target: DraftTarget | null): DraftText[] {
  if (!target) return []
  try {
    const raw: unknown = JSON.parse(localStorage.getItem(textsKey(target)) ?? '[]')
    if (!Array.isArray(raw)) return []
    return (raw as (DraftText | null)[]).flatMap((entry) => entry && typeof entry.textId === 'string' && typeof entry.head === 'string'
      ? [{ textId: entry.textId, name: entry.name ?? '', size: Number(entry.size) || 0, chars: Number(entry.chars) || 0, lines: Number(entry.lines) || 0,
        head: entry.head, url: entry.url ?? '', ...(entry.big ? { big: true } : {}),
        ...(typeof entry.keptAs === 'string' ? { keptAs: entry.keptAs } : {}), ...(typeof entry.text === 'string' ? { text: entry.text } : {}) }]
      : [])
  } catch {
    return []
  }
}

export function saveDraftTexts(target: DraftTarget | null, texts: readonly DraftText[]): void {
  if (!target) return
  if (texts.length === 0) {
    try { localStorage.removeItem(textsKey(target)) } catch { /* best effort */ }
    return
  }
  // Storage full: the longest text is left out, one after another, until the rest fits. Every chip stays in the draft.
  for (let list = [...texts]; ;) {
    try {
      localStorage.setItem(textsKey(target), JSON.stringify(list))
      return
    } catch {
      const longest = list.reduce((most, entry) => (entry.text?.length ?? 0) > (most.text?.length ?? 0) ? entry : most)
      if (!longest.text) return
      list = list.map((entry) => entry === longest ? { ...entry, text: undefined } : entry)
    }
  }
}

export function saveDraftImages(target: DraftTarget | null, ids: readonly string[]): void {
  if (!target) return
  try {
    if (ids.length === 0) localStorage.removeItem(imagesKey(target))
    else localStorage.setItem(imagesKey(target), JSON.stringify(ids))
  } catch {
    /* best effort */
  }
}
