import { getRequest, patchRequest, postRequest } from '@shared/api'
import { API, call, clientCheckFailure, doc, splitGroupId } from './apiRequest'
import type { ChatAutoTitle, ChatSummary, ConversationScope } from './types'

// ── Chat list / title / new chat ──────────────────────────────────────────────────────
interface RawDocument {
  meta?: unknown
  doc_id: string
  title?: string | null
  type_code?: string | null
  created_at?: string | null
  updated_at?: string | null
}

function autoTitleMeta(value: unknown): ChatAutoTitle | null {
  try {
    const meta = typeof value === 'string' ? JSON.parse(value) : value
    if (!meta || typeof meta !== 'object' || Array.isArray(meta)) return null
    const marker = (meta as Record<string, unknown>).chat_auto_title
    if (!marker || typeof marker !== 'object' || Array.isArray(marker)) return null
    const { state, title } = marker as Record<string, unknown>
    if (typeof state !== 'string' || !['owed', 'claimed', 'done', 'manual', 'failed'].includes(state) || typeof title !== 'string') return null
    return { state: state as ChatAutoTitle['state'], provisionalTitle: title }
  } catch { return null }
}

function toChatSummary(raw: RawDocument): ChatSummary {
  return { id: raw.doc_id, title: raw.title || raw.doc_id, updatedAt: raw.updated_at ?? raw.created_at ?? null,
    ...(raw.meta === undefined ? {} : { autoTitle: autoTitleMeta(raw.meta) }) }
}

function rawDocuments(data: unknown): RawDocument[] {
  const list = Array.isArray(data) ? data : (data as { documents?: unknown } | null)?.documents
  return Array.isArray(list) ? list.filter((d): d is RawDocument => Boolean(d && typeof d.doc_id === 'string')) : []
}

function newestFirst(a: { updatedAt: string | null }, b: { updatedAt: string | null }): number {
  return (b.updatedAt ?? '').localeCompare(a.updatedAt ?? '')
}

/** The CH documents of a Flow, newest first. */
export async function fetchChats(scope: ConversationScope): Promise<ChatSummary[]> {
  const data = await call(
    () => getRequest<unknown>(`${API}/documents`, { project_id: scope.projectId, group_id: scope.groupId, type_code: 'CH', limit: 200 }),
  )
  return rawDocuments(data).map(toChatSummary).sort(newestFirst)
}

export async function renameChat(chatId: string, title: string): Promise<ChatSummary> {
  const data = await call(() => patchRequest<RawDocument>(doc(chatId), { title }))
  return toChatSummary({ ...data, doc_id: data?.doc_id || chatId, title: data?.title ?? title })
}

/**
 * A standalone CH: POST /conversations. The server numbers it in the Flow's
 * group and owns every other decision — no workflow head, sequence slot, `prev_doc_id` or
 * module is computed here, so it works in any workflow state and during an AI run.
 */
export interface CreateChatOptions {
  /** the chat owes its one AI title on the title it is created with. */
  autoTitle?: boolean
  /**
   * the create intent (`client_request_id`). Every try of one draft sends the same id, so a
   * try whose answer was lost — the server still made the chat — gets that chat back instead of a second one.
   */
  clientRequestId?: string
}

export async function createChat(scope: ConversationScope, title: string, options: CreateChatOptions = {}): Promise<ChatSummary> {
  const body = {
    project_id: scope.projectId,
    group_id: scope.groupId,
    title,
    ...(options.autoTitle ? { auto_title: true } : {}),
    ...(options.clientRequestId ? { client_request_id: options.clientRequestId } : {}),
  }
  const created = await call(
    () => postRequest<RawDocument>(`${API}/conversations`, body),
  )
  if (!created?.doc_id) throw clientCheckFailure()
  return toChatSummary({ ...created, title: created.title ?? title })
}

/**
 * the one AI title of a chat created with `autoTitle`, on the project's AI
 * settings and the provider picked in the composer. The server keeps the debt itself: it is
 * paid once, and a title the user set ends it (409 conversation_auto_title_not_owed /
 * conversation_title_changed).
 */
export async function autoTitleChat(chatId: string, providerId: string): Promise<ChatSummary> {
  const data = await call(
    () => postRequest<RawDocument>(`${API}/conversations/${encodeURIComponent(chatId)}/auto-title`, { provider_id: providerId }),
  )
  if (data?.doc_id !== chatId || typeof data?.title !== 'string' || !data.title.trim()) throw clientCheckFailure()
  return toChatSummary(data)
}

// ── Mention copy ─────────────────────────────────────────────────────────────────────
/** The compact chat mention the server builds with an edit token (0293, action_scope chat). */
export async function issueChatMention(chatId: string): Promise<string> {
  const parts = splitGroupId(chatId)
  if (!parts) throw clientCheckFailure()
  const data = await call(
    () => postRequest<{ mention?: string | null }>(`${API}/token/issue`, {
      project: parts.project,
      module: parts.module,
      group: chatId.split('.')[2],
      doc_ref: chatId,
      action_scope: 'chat',
    }),
  )
  if (!data?.mention) throw clientCheckFailure()
  return data.mention
}
