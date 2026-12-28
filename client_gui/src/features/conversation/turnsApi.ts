import { deleteRequest, downloadBlobRequest, getRequest, patchRequest, postFormRequest, postRequest, type BackgroundReadOption } from '@shared/api'
import { randomUuid } from '@shared/utils/uuid'
import { toTurnAudio } from './voice/api'
import { API, call, clientCheckFailure, doc, textOrNull } from './apiRequest'
import { storedTexts } from './messageTexts'
import type { ConversationParticipant, ConversationTurn, EdgeContext, EdgeStep, TurnAttachmentLink, TurnImage, TurnText, TurnsPage } from './types'

// ── Turns ────────────────────────────────────────────────────────────────────────────
interface RawTurn {
  message_version?: number
  deleted_at?: string | null
  source_run_id?: string | null
  seq: number
  speaker: string
  participant_key?: string | null
  display_name?: string | null
  body?: string | null
  based_on_seq?: number | null
  stale_since_seq?: number | null
  /** 0067 #2: an AI answer of a read chat that started while a card of the Flow ran (server `chat_run_observations`). */
  observed_during_card_run?: boolean | null
  created_at?: string | null
  images?: RawTurnImage[] | null
  texts?: unknown
  audio?: unknown
  /** the state of the body's fg-attachment links (server `conversation_attachment_links.statuses`). */
  attachment_links?: unknown
  /** the edge level's notice or blocked work of an AI answer (null for an ordinary turn). */
  edge_context?: unknown
}

export interface RawTurnImage {
  image_id?: string
  media_type?: string
  size?: number
  width?: number
  height?: number
  url?: string
}

interface RawParticipant {
  participant_key: string
  kind?: string | null
  display_name?: string | null
  last_read_seq?: number | null
}

interface RawTurnsPage {
  turns?: RawTurn[] | null
  participants?: RawParticipant[] | null
  me?: RawParticipant | null
  head_seq?: number | null
  next_after_seq?: number | null
  prev_before_seq?: number | null
}

/** an image entry without an id or a content address cannot be shown, so it is left out. */
export function toTurnImages(raw: readonly RawTurnImage[] | null | undefined): TurnImage[] {
  if (!Array.isArray(raw)) return []
  return raw.flatMap((image) => image && typeof image.image_id === 'string' && typeof image.url === 'string'
    ? [{ imageId: image.image_id, mediaType: image.media_type ?? '', size: Number(image.size) || 0,
      width: Number(image.width) || 0, height: Number(image.height) || 0, url: image.url }]
    : [])
}

/** a text file entry without an id or a content address cannot be shown, so it is left out. */
export function toTurnTexts(raw: unknown): TurnText[] {
  return storedTexts(Array.isArray(raw) ? raw.map((text) => ({ ...text, textId: text?.text_id })) : raw)
}

/**
 * the linked files of a turn. Undefined when the server sent no list at all (the chips then draw without a
 * state); an entry without a key or with a state this screen does not know is left out.
 */
export function toTurnAttachmentLinks(raw: unknown): TurnAttachmentLink[] | undefined {
  if (!Array.isArray(raw)) return undefined
  return raw.flatMap((entry) => {
    const link = entry && typeof entry === 'object' ? (entry as Record<string, unknown>) : null
    const status = link?.status
    if (!link || typeof link.key !== 'string' || !link.key) return []
    if (status !== 'available' && status !== 'replaced' && status !== 'deleted') return []
    const replacementKey = typeof link.replacement_key === 'string' && link.replacement_key ? link.replacement_key : null
    // A replaced link without the new key cannot be downloaded: it is shown as deleted rather than guessed.
    return [{
      key: link.key,
      status: status === 'replaced' && !replacementKey ? 'deleted' as const : status,
      name: typeof link.name === 'string' && link.name ? link.name : null,
      size: typeof link.size === 'number' && Number.isFinite(link.size) && link.size >= 0 ? link.size : null,
      replacementKey: status === 'replaced' ? replacementKey : null,
    }]
  })
}

const EDGE_STEPS: readonly EdgeStep[] = ['requirement', 'investigation', 'design']
const recordOf = (value: unknown): Record<string, unknown> | null =>
  value !== null && typeof value === 'object' && !Array.isArray(value) ? value as Record<string, unknown> : null

/** The `edge_context` of a turn; null for an ordinary turn. Blocked work that names nothing cannot be shown. */
export function toEdgeContext(raw: unknown): EdgeContext | null {
  const edge = recordOf(raw)
  if (!edge) return null
  const allow = recordOf(edge.allow)
  const text = textOrNull(allow?.text)
  const action = allow?.action === 'source_change' || allow?.action === 'card_run' ? allow.action : null
  const steps: unknown[] = Array.isArray(allow?.missing_steps) ? allow.missing_steps : []
  return {
    fallback: edge.fallback === true,
    allow: allow && (text || action) ? {
      text, action,
      missingSteps: EDGE_STEPS.filter((step) => steps.includes(step)),
      participantKey: textOrNull(allow.participant_key),
      allowed: allow.allowed === true,
    } : null,
  }
}

const flowAttachments = (flowId: string) => `/api/v1/flows/${encodeURIComponent(flowId)}/attachments`

/** one Flow attachment's bytes (the attachment window's own download address, the signed-in user's rights). */
export async function fetchFlowAttachment(flowId: string, key: string): Promise<Blob> {
  return (await downloadBlobRequest(`${flowAttachments(flowId)}/${encodeURIComponent(key)}`)).data
}

/** several Flow attachments as one ZIP (the attachment window's own ZIP address). */
export async function fetchFlowAttachmentsZip(flowId: string, keys: readonly string[]): Promise<Blob> {
  return (await postRequest<Blob>(`${flowAttachments(flowId)}-zip`, { keys: [...keys] }, { responseType: 'blob' })).data
}

export function toTurn(raw: RawTurn): ConversationTurn {
  const images = toTurnImages(raw.images)
  const texts = toTurnTexts(raw.texts)
  const audio = toTurnAudio(raw.audio)
  const attachmentLinks = raw.deleted_at ? undefined : toTurnAttachmentLinks(raw.attachment_links)
  const edgeContext = toEdgeContext(raw.edge_context)
  return {
    seq: Number(raw.seq) || 0,
    messageVersion: raw.message_version ?? 1,
    deletedAt: raw.deleted_at ?? null,
    speaker: raw.speaker,
    participantKey: raw.participant_key ?? null,
    displayName: raw.display_name ?? null,
    body: raw.body ?? '',
    ...(images.length ? { images } : {}),
    ...(texts.length ? { texts } : {}),
    ...(audio ? { audio } : {}),
    sourceRunId: textOrNull(raw.source_run_id),
    basedOnSeq: raw.based_on_seq ?? null,
    staleSinceSeq: raw.stale_since_seq ?? null,
    ...(raw.observed_during_card_run === true ? { observedDuringCardRun: true } : {}),
    ...(attachmentLinks ? { attachmentLinks } : {}),
    ...(edgeContext ? { edgeContext } : {}),
    createdAt: raw.created_at ?? null,
  }
}

export function toParticipant(raw: RawParticipant): ConversationParticipant {
  return {
    key: raw.participant_key,
    kind: raw.kind ?? 'user',
    displayName: raw.display_name ?? null,
    lastReadSeq: Number(raw.last_read_seq) || 0,
  }
}

/** `background`: a timer read the person did not start (shared/api BackgroundReadOption); it is not sent to the server. */
export interface TurnsQuery extends BackgroundReadOption {
  includeHead?: boolean
  afterSeq?: number
  beforeSeq?: number
  limit: number
}

export async function fetchTurns(chatId: string, query: TurnsQuery): Promise<TurnsPage> {
  const params: Record<string, unknown> = { limit: query.limit }
  if (query.includeHead) params.include_head = 1
  if (query.afterSeq != null) params.after_seq = query.afterSeq
  if (query.beforeSeq != null) params.before_seq = query.beforeSeq
  const data = await call(() => getRequest<RawTurnsPage>(`${doc(chatId)}/conversation/turns`, params, { background: query.background === true }))
  return {
    turns: (data?.turns ?? []).map(toTurn),
    participants: (data?.participants ?? []).filter((p) => p?.participant_key).map(toParticipant),
    myParticipantKey: data?.me?.participant_key ?? null,
    myReadSeq: data?.me ? Number(data.me.last_read_seq) || 0 : null,
    headSeq: Number(data?.head_seq) || 0,
    nextAfterSeq: data?.next_after_seq ?? null,
    prevBeforeSeq: data?.prev_before_seq ?? null,
  }
}

/** Same key shape as the v0.1 composer (`sess_<uuid>`, L0004 §2-17). */
export function newIdempotencyKey(): string {
  return `sess_${randomUuid()}`
}

export interface PostTurnInput {
  body: string
  idempotencyKey: string
  basedOnSeq: number
  traceId?: string
  /** ids of uploaded message images (at most 5) the turn carries; never image bytes. */
  images?: string[]
  /** ids of uploaded text files the turn carries; never their text. */
  texts?: string[]
  /** Id of an uploaded voice recording the turn carries (its transcript is the body). */
  audioId?: string
}

export async function postTurn(chatId: string, input: PostTurnInput): Promise<{ turn: ConversationTurn | null; headSeq: number }> {
  const payload = { body: input.body, idempotency_key: input.idempotencyKey, based_on_seq: input.basedOnSeq,
    ...(input.images?.length ? { images: input.images } : {}), ...(input.texts?.length ? { texts: input.texts } : {}), ...(input.audioId ? { audio_id: input.audioId } : {}) }
  type Response = { turn?: RawTurn | null; head_seq?: number }
  const path = `${doc(chatId)}/conversation/turn`
  const data = await call(() => input.traceId
    ? postRequest<Response>(path, payload, { headers: { 'X-Conversation-Trace': input.traceId } })
    : postRequest<Response>(path, payload))
  return { turn: data?.turn ? toTurn(data.turn) : null, headSeq: Number(data?.head_seq) || 0 }
}

// ── Message images ───────────────────────────────────────────
//   upload   POST   /api/v1/flows/{flow_id}/message-images                 multipart `file` → { image } (state temp)
//   content  GET    /api/v1/flows/{flow_id}/message-images/{id}/content     the bytes (authenticated; never a bare <img src>)
//   remove   DELETE /api/v1/flows/{flow_id}/message-images/{id}            the uploader's own temp image
// The flow id is the group id (`project.module.group`), so the first message of a chat — before any chat exists — can
// carry images. The limits live in messageImages.ts (they mirror the server constants).
const messageImagesPath = (flowId: string) => `${API}/flows/${encodeURIComponent(flowId)}/message-images`

/** The content address of an image of this Flow (an image restored from a draft has only its id). */
export function messageImageUrl(flowId: string, imageId: string): string {
  return `${messageImagesPath(flowId)}/${encodeURIComponent(imageId)}/content`
}

/**
 * The server lists `url` with its deployment prefix (`/flowgate/api/v1/...`) while the request client already carries
 * that prefix, so only the part from `/api/v1/` on is requested.
 */
export function messageImageRequestPath(url: string): string {
  const at = url.indexOf(`${API}/`)
  return at >= 0 ? url.slice(at) : url
}

export async function uploadMessageImage(flowId: string, file: Blob, filename: string): Promise<TurnImage> {
  const form = new FormData()
  form.append('file', file, filename)
  const data = await call(() => postFormRequest<{ image?: RawTurnImage | null }>(messageImagesPath(flowId), form))
  const [image] = toTurnImages(data?.image ? [data.image] : [])
  if (!image) throw clientCheckFailure()
  return image
}

export async function deleteMessageImage(flowId: string, imageId: string): Promise<void> {
  await call(() => deleteRequest<unknown>(`${messageImagesPath(flowId)}/${encodeURIComponent(imageId)}`))
}

/** The image bytes through the signed-in session (the content endpoint takes no token in its address). */
export async function fetchMessageImageBlob(url: string): Promise<Blob> {
  return call(() => downloadBlobRequest(messageImageRequestPath(url)))
}

// ── Pasted text files ────────────────────────────────────────
// The same three routes as the images, under /message-texts: upload (multipart `file` → { text }), content and remove.
const messageTextsPath = (flowId: string) => `${API}/flows/${encodeURIComponent(flowId)}/message-texts`

export function messageTextUrl(flowId: string, textId: string): string {
  return `${messageTextsPath(flowId)}/${encodeURIComponent(textId)}/content`
}

export async function uploadMessageText(flowId: string, text: string): Promise<TurnText> {
  const form = new FormData()
  form.append('file', new Blob([text], { type: 'text/plain;charset=utf-8' }), 'pasted.txt')
  const data = await call(() => postFormRequest<{ text?: unknown }>(messageTextsPath(flowId), form))
  const [kept] = toTurnTexts(data?.text ? [data.text] : [])
  if (!kept) throw clientCheckFailure()
  return kept
}

export async function deleteMessageText(flowId: string, textId: string): Promise<void> {
  await call(() => deleteRequest<unknown>(`${messageTextsPath(flowId)}/${encodeURIComponent(textId)}`))
}

/** The whole text of a file through the signed-in session, every character kept (a leading BOM too). */
export async function fetchMessageText(url: string): Promise<string> {
  const blob = await call(() => downloadBlobRequest(messageImageRequestPath(url)))
  const bytes = await new Promise<ArrayBuffer>((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(reader.result as ArrayBuffer)
    reader.onerror = () => reject(reader.error)
    reader.readAsArrayBuffer(blob)
  })
  return new TextDecoder('utf-8', { ignoreBOM: true }).decode(new Uint8Array(bytes))
}

export async function markRead(chatId: string, lastReadSeq: number): Promise<number | null> {
  const data = await call(
    () => postRequest<{ me?: RawParticipant | null }>(`${doc(chatId)}/conversation/read`, { last_read_seq: lastReadSeq, reason: 'viewed' }),
  )
  return data?.me ? Number(data.me.last_read_seq) || 0 : null
}

/** Registers [Allow this time] for a blocked answer; the id goes with the AI call that may use it once (startChatRun). */
export async function registerEdgeAllowance(chatId: string, seq: number): Promise<string> {
  const data = await call(() => postRequest<{ allowance?: { allowance_id?: unknown } | null }>(
    `${doc(chatId)}/conversation/turns/${seq}/edge-allowance`, {}))
  const id = textOrNull(data?.allowance?.allowance_id)
  if (!id) throw clientCheckFailure()
  return id
}

export async function mutateTurn(chatId: string, seq: number, version: number, body: string | null): Promise<ConversationTurn> {
  const result = await call(() => patchRequest<{ turn: RawTurn }>(`${doc(chatId)}/conversation/turns/${seq}`,
    { expected_version: version, ...(body === null ? { delete: true } : { body }) }))
  return toTurn(result.turn)
}
