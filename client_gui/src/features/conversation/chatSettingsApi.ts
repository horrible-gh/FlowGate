import { getRequest, patchRequest } from '@shared/api'
import { API, call, clientCheckFailure, doc, textOrNull } from './apiRequest'
import { EDGE_LEVELS } from './types'
import type {
  ChatDocSettings,
  ChatDocSettingsPatch,
  ChatSettings,
  ChatSettingsPatch,
  CommandPolicy,
  ContextMode,
  ConversationScope,
  MyAiPrefs,
  MyAiPrefsUpdate,
  ProjectCommitMessage,
  SendAction,
  SourceAccessMode,
} from './types'

// ── Chat settings ────────────────────────────────────────────────────────────────────
interface RawChatSettings {
  source_access_scope?: { project_id?: unknown; group_id?: unknown } | null
  source_access_next_mode?: string | null
  source_access_held_by_card?: boolean
  settings?: {
    send_action?: string
    context_mode?: string
    checkpoint_max_turns?: number
    context_turns?: number
    source_access_mode?: string
    command_policy?: string
    case_self_check_auto_approve?: boolean
    timeout_seconds?: number | null
    command_timeout_seconds?: number | null
    card_followup_limit?: number | null
    provider_id?: string | null
    edge_context_level?: string
  } | null
  edge_context?: { name?: unknown } | null
  domain?: {
    context_turns_presets?: number[]
    context_turns_min?: number
    context_turns_max?: number
    source_access_mode?: string[]
  } | null
}

const SEND_ACTIONS: readonly SendAction[] = ['copy_mention', 'invoke_ai', 'none']
// Button order is fixed here: read -> execute -> edit once -> edit.
const SOURCE_MODES: readonly SourceAccessMode[] = ['read_only', 'execute', 'edit_once', 'edit']
const COMMAND_POLICIES: readonly CommandPolicy[] = ['user_approval', 'always_approve', 'reject']

export const DEFAULT_CHAT_SETTINGS: ChatSettings = {
  sendAction: 'none',
  contextMode: 'checkpoint_recent',
  checkpointMaxTurns: 5,
  contextTurns: 20,
  sourceAccessMode: 'read_only',
  sourceAccessScope: null,
  contextTurnsPresets: [5, 10, 15],
  contextTurnsMin: 1,
  contextTurnsMax: 999,
  sourceAccessModes: [...SOURCE_MODES],
  commandPolicy: 'user_approval',
  caseSelfCheckAutoApprove: false,
}

export function toChatSettings(raw: RawChatSettings | null | undefined): ChatSettings {
  const s = raw?.settings ?? {}
  const d = raw?.domain ?? {}
  const sendAction = SEND_ACTIONS.find((v) => v === s.send_action) ?? DEFAULT_CHAT_SETTINGS.sendAction
  const contextMode: ContextMode = s.context_mode === 'recent' || s.context_mode === 'all' || s.context_mode === 'checkpoint' || s.context_mode === 'checkpoint_recent' ? s.context_mode : DEFAULT_CHAT_SETTINGS.contextMode
  const sourceAccessMode = SOURCE_MODES.find((v) => v === s.source_access_mode) ?? DEFAULT_CHAT_SETTINGS.sourceAccessMode
  const commandPolicy = COMMAND_POLICIES.find((v) => v === s.command_policy) ?? DEFAULT_CHAT_SETTINGS.commandPolicy
  return {
    sendAction,
    contextMode,
    checkpointMaxTurns: s.checkpoint_max_turns ?? DEFAULT_CHAT_SETTINGS.checkpointMaxTurns,
    contextTurns: Number.isInteger(s.context_turns) ? Number(s.context_turns) : DEFAULT_CHAT_SETTINGS.contextTurns,
    sourceAccessMode,
    sourceAccessNextMode: SOURCE_MODES.find((v) => v === raw?.source_access_next_mode),
    sourceAccessHeldByCard: raw?.source_access_held_by_card === true,
    sourceAccessScope: typeof raw?.source_access_scope?.project_id === 'string' && typeof raw?.source_access_scope?.group_id === 'string'
      ? { projectId: raw.source_access_scope.project_id, groupId: raw.source_access_scope.group_id }
      : null,
    contextTurnsPresets: Array.isArray(d.context_turns_presets) ? d.context_turns_presets : DEFAULT_CHAT_SETTINGS.contextTurnsPresets,
    contextTurnsMin: d.context_turns_min ?? DEFAULT_CHAT_SETTINGS.contextTurnsMin,
    contextTurnsMax: d.context_turns_max ?? DEFAULT_CHAT_SETTINGS.contextTurnsMax,
    // An unknown server value fails closed: filtered out rather than shown unlabeled.
    sourceAccessModes: Array.isArray(d.source_access_mode)
      ? SOURCE_MODES.filter((m) => d.source_access_mode!.includes(m))
      : [],
    commandPolicy,
    caseSelfCheckAutoApprove: s.case_self_check_auto_approve === true,
    edgeContextLevel: EDGE_LEVELS.find((v) => v === s.edge_context_level) ?? 'base',
    edgeContextName: textOrNull(raw?.edge_context?.name),
    timeoutSeconds: s.timeout_seconds ?? null,
    commandTimeoutSeconds: s.command_timeout_seconds ?? null,
    cardFollowupLimit: s.card_followup_limit ?? null,
    providerId: typeof s.provider_id === 'string' && s.provider_id ? s.provider_id : null,
  }
}

/** With `chatId` the mode answered is that chat's: the grant of its running AI call, if any; without it, what a new call gets. */
function chatSettingsUrl(scope?: ConversationScope, chatId?: string): string {
  if (!scope) return `${API}/me/chat-settings`
  const chat = chatId ? `&chat_doc_id=${encodeURIComponent(chatId)}` : ''
  return `${API}/me/chat-settings?project_id=${encodeURIComponent(scope.projectId)}&group_id=${encodeURIComponent(scope.groupId)}${chat}`
}

export async function fetchChatSettings(scope?: ConversationScope, chatId?: string): Promise<ChatSettings> {
  return toChatSettings(await call(() => getRequest<RawChatSettings>(chatSettingsUrl(scope, chatId))))
}

export async function saveChatSettings(patch: ChatSettingsPatch, scope?: ConversationScope, chatId?: string): Promise<ChatSettings> {
  return toChatSettings(await call(() => patchRequest<RawChatSettings>(chatSettingsUrl(scope, chatId), patch)))
}

// ── Per-chat settings ───────────────────────────────────────────
interface RawChatDocSettings {
  settings?: { context_checkpoint_seq?: number | null; context_checkpoint_kind?: string | null } | null
}

function toChatDocSettings(raw: RawChatDocSettings | null | undefined): ChatDocSettings {
  const s = raw?.settings ?? {}
  const seq = s.context_checkpoint_seq
  const checkpointSeq = Number.isInteger(seq) && Number(seq) >= 1 ? Number(seq) : null
  return {
    checkpointSeq,
    checkpointKind: checkpointSeq == null ? null : s.context_checkpoint_kind === 'exclude' ? 'exclude' : 'include',
  }
}

/** The user's context checkpoint of one chat. */
export async function fetchChatDocSettings(chatId: string): Promise<ChatDocSettings> {
  return toChatDocSettings(await call(() => getRequest<RawChatDocSettings>(`${doc(chatId)}/conversation/settings`)))
}

/** Saves only the sent fields; answers the stored settings. */
export async function saveChatDocSettings(chatId: string, patch: ChatDocSettingsPatch): Promise<ChatDocSettings> {
  return toChatDocSettings(await call(() => patchRequest<RawChatDocSettings>(`${doc(chatId)}/conversation/settings`, patch)))
}

// ── The project's commit message style ──────────────────────
// One value per project, not mine: the project settings API, of which only these two fields are read and sent.
const projectSettings = (projectId: string) => `${API}/projects/${encodeURIComponent(projectId)}/settings`

function toProjectCommitMessage(raw: Partial<Record<keyof ProjectCommitMessage, unknown>> | null | undefined): ProjectCommitMessage {
  const mode = raw?.commit_message_mode
  const style = raw?.commit_message_style
  if ((mode !== 'default' && mode !== 'custom') || typeof style !== 'string') throw clientCheckFailure()
  return { commit_message_mode: mode, commit_message_style: style }
}

export async function fetchProjectCommitMessage(projectId: string): Promise<ProjectCommitMessage> {
  return toProjectCommitMessage(await call(() => getRequest<ProjectCommitMessage>(projectSettings(projectId))))
}

/** Saves only the sent field; answers the stored values. */
export async function saveProjectCommitMessage(projectId: string, patch: Partial<ProjectCommitMessage>): Promise<ProjectCommitMessage> {
  return toProjectCommitMessage(await call(() => patchRequest<ProjectCommitMessage>(projectSettings(projectId), patch)))
}

// ── My AI preferences ──────────────────────────────────────
// The ⚙ AI tab's Title generation AI (its Max repeats row is gone; AI management › Other settings keeps it): the existing GET/PATCH /me/ai-preferences, the same API
// the AI management screen uses — nothing new on the server.
export async function fetchMyAiPrefs(): Promise<MyAiPrefs> {
  return call(() => getRequest<MyAiPrefs>(`${API}/me/ai-preferences`))
}

/** Saves only the sent fields; answers the stored preferences (same shape as GET). */
export async function saveMyAiPrefs(update: MyAiPrefsUpdate): Promise<MyAiPrefs> {
  return call(() => patchRequest<MyAiPrefs>(`${API}/me/ai-preferences`, update))
}
