import { getRequest, postRequest, reportForbidden } from '@shared/api'
import { beginChatActivity } from './flowChatActivity'
import { API, call, clientCheckFailure, ConversationRequestError, nullableNumber, splitGroupId, textOrNull } from './apiRequest'
import type { AiRunFailure, AiRunList, AiRunState, ChatProvider, ConversationScope, ProviderList, ProviderOrigin, SourceAccessMode } from './types'

// ── Providers ────────────────────────────────────────────────────────────────────────
export async function fetchProviders(projectId: string): Promise<ProviderList> {
  const data = await call(
    () => getRequest<{ providers?: Array<{ id: string; name?: string | null; owner?: string | null }>; default_provider_id?: string | null }>(
      `${API}/ai-invoke/providers`,
      { project: projectId },
    ),
  )
  const providers: ChatProvider[] = (data?.providers ?? [])
    .filter((p) => p && typeof p.id === 'string')
    .map((p) => ({
      id: p.id,
      name: p.name || p.id,
      ...(p.owner === 'user' || p.owner === 'system' ? { owner: p.owner } : {}),
    }))
  return { providers, defaultProviderId: data?.default_provider_id ?? null }
}

// ── Chat AI run ──────────────────────────────────────────────────────────────────────
/**
 * the screen this call is made from, read off `<html data-device>` (core/device keeps it): the mobile screen
 * (a phone or tablet layout) or the PC screen. Unset (no device installed) sends nothing. The server fixes it on the
 * call: a chat called from the mobile screen works in the chat alone.
 */
function clientDevice(): 'mobile' | 'desktop' | undefined {
  const kind = typeof document !== 'undefined' ? document.documentElement.dataset.device : undefined
  if (!kind) return undefined
  return kind === 'desktop' ? 'desktop' : 'mobile'
}

/**
 * `clientRequestId` names one [AI 호출] press. The session sends the same id again when a /start
 * got no answer, and the server answers that resend with the run the first request admitted (running or finished)
 * instead of starting a second one; 409 `start_pending` means the first request is still being admitted.
 * `sourceAccessMode` is the mode the screen shows for this call (`client_source_access_mode`).
 * `edgeAllowanceId` is the [Allow this time] permission this call uses (registerEdgeAllowance).
 * `pendingMessageSeqs` are the messages waiting for this answer (followUps.pendingMessageSeqs).
 */
export async function startChatRun(chatId: string, providerId: string | null, clientRequestId?: string, providerOrigin?: ProviderOrigin,
  sourceAccessMode?: SourceAccessMode, edgeAllowanceId?: string, pendingMessageSeqs?: number[]): Promise<string | null> {
  const parts = splitGroupId(chatId)
  if (!parts) throw clientCheckFailure()
  // A CH id is `project.module.group.seq-TYPE`; the group is the third segment.
  const group = chatId.split('.')[2]
  const finishActivity = beginChatActivity(chatId.split('.').slice(0, 3).join('.'))
  try {
  const data = await call(
    () => postRequest<{ run_id?: string }>(`${API}/ai-invoke/start`, {
      project: parts.project,
      module: parts.module,
      group,
      doc_ref: chatId,
      action_scope: 'chat',
      mode: 'single',
      provider_id: providerId || undefined,
      ...(clientRequestId ? { client_request_id: clientRequestId } : {}),
      // how the AI was chosen (user_pick / stored / last_answered / default_fallback).
      ...(providerOrigin ? { client_provider_origin: providerOrigin } : {}),
      ...(clientDevice() ? { client_device: clientDevice() } : {}),
      ...(sourceAccessMode ? { client_source_access_mode: sourceAccessMode } : {}),
      ...(edgeAllowanceId ? { edge_allowance_id: edgeAllowanceId } : {}),
      ...(pendingMessageSeqs?.length ? { pending_message_seqs: pendingMessageSeqs } : {}),
    }),
  )
  return data?.run_id ?? null
  } finally { finishActivity() }
}

interface RawFallbackEntry {
  reason?: string | null
  detail?: string | null
  remote_final?: { cause?: string | null; message?: string | null; workdir?: string | null } | null
}

/** the last failed connection of a run that started none. */
function runFailure(history: unknown): AiRunFailure | null {
  if (!Array.isArray(history) || !history.length) return null
  // Older runs may have image diagnostics after the actual startup failure.
  const attempts = history.filter((entry) => entry?.reason !== 'message_images')
  const last = (attempts[attempts.length - 1] ?? {}) as RawFallbackEntry
  const remote = last.remote_final ?? {}
  const failure = {
    cause: textOrNull(remote.cause),
    message: textOrNull(remote.message),
    workdir: textOrNull(remote.workdir),
    detail: textOrNull(last.detail),
  }
  return failure.cause || failure.detail ? failure : null
}

/** Extra detail fields stay optional for sources speaking the older run contract. */
export interface ChatRunState extends AiRunState {
  succeeded?: boolean | null
  stopCode?: string | null
  apiTurnsUsed?: number | null
  providerId?: string | null
}

interface RawRunDetail {
  run_id?: string; status?: string; end_reason?: string | null; outcome?: string | null;
  exit_code?: number | null; doc_ref?: string | null; action_scope?: string | null; group_id?: string | null;
  finished_at?: string | null; fallback_history?: unknown; succeeded?: boolean | null; stop_code?: string | null;
  api_turns_used?: number | null; provider_id?: string | null; last_message?: string | null;
  started_at?: string | null; provider?: { id?: unknown; name?: unknown } | null; provider_name?: string | null;
  requested_provider_id?: string | null; source_access?: string | null; command_access?: string | null;
  remote_cli?: boolean | null
}

const runPath = (runId: string) => `${API}/ai-invoke/${encodeURIComponent(runId)}`

/** Always a background read: it follows a run on a timer or after a request that reported itself (shared/api BackgroundReadOption). */
export async function fetchRun(runId: string): Promise<ChatRunState> {
  return toChatRun(runId, await call(() => getRequest<RawRunDetail>(runPath(runId), {}, { background: true })))
}

const isRecord = (value: unknown): value is Record<string, unknown> =>
  value !== null && typeof value === 'object' && !Array.isArray(value)

const isRunRefusal = (status: unknown): status is number =>
  typeof status === 'number' && Number.isInteger(status) && status >= 400 && status <= 599 && ![502, 503, 504].includes(status)

const LIVE_RUN_STATUSES = ['running', 'cancelling', 'pause_requested']

const isRunDetail = (body: unknown, runId: string): body is RawRunDetail =>
  isRecord(body) && body.run_id === runId && typeof body.status === 'string' &&
  ['finished', ...LIVE_RUN_STATUSES].includes(body.status) &&
  [body.doc_ref, body.action_scope, body.group_id].every((value) => value == null || typeof value === 'string')

const isRefusalBody = (status: number, body: unknown): boolean =>
  isRecord(body) ? body.detail != null || typeof body.code === 'string'
    : status === 500 && typeof body === 'string' && body.trim() !== ''

export async function fetchRunDetails(runIds: string[]): Promise<Map<string, ChatRunState | ConversationRequestError>> {
  const query = runIds.map((runId) => `run_id=${encodeURIComponent(runId)}`).join('&')
  const data = await call(() => getRequest<{ items?: unknown }>(`${API}/ai-invoke/runs/details?${query}`))
  const answers = new Map<string, ChatRunState | ConversationRequestError>()
  for (const item of Array.isArray(data?.items) ? data.items : []) {
    if (!isRecord(item) || typeof item.run_id !== 'string') continue
    const { run_id: runId, status, body } = item
    if (!runIds.includes(runId) || answers.has(runId)) continue
    if (status === 200 && isRunDetail(body, runId)) answers.set(runId, toChatRun(runId, body))
    if (!isRunRefusal(status) || !isRefusalBody(status, body)) continue
    if (status === 403) reportForbidden(runPath(runId), isRecord(body) ? body.detail : undefined)
    answers.set(runId, new ConversationRequestError('', status, null))
  }
  return answers
}

function toChatRun(runId: string, data: RawRunDetail | null | undefined): ChatRunState {
  const endReason = data?.end_reason ?? null
  const failure = endReason === 'all_providers_failed' ? runFailure(data?.fallback_history) : null
  // D: a live detail names its AI in `provider` (null until it spawned one — then the pinned
  // `requested_provider_id`), a finished one in `provider_id` / `provider_name`.
  const live = data?.provider && typeof data.provider === 'object' ? data.provider : null
  // an execute-mode run keeps `source_access=read` and says `command_access=execute`.
  const sourceAccess = data?.source_access === 'read' && data?.command_access === 'execute' ? 'execute'
    : data?.source_access === 'read' || data?.source_access === 'read_write' ? data.source_access : null
  // only a remote CLI run (the server marks one that went to a remote Agent,
  // `remote_cli`) keeps its last message on the run record alone. A server-local CLI run and an API run
  // (api_turns_used set, already a chat turn) never carry one, nor does a server that does not say.
  // Kept as sent; the preview masks its own copy.
  const lastMessage = data?.remote_cli === true && data?.api_turns_used == null
    && typeof data?.last_message === 'string' && data.last_message.trim() ? data.last_message : null
  return {
    runId: textOrNull(data?.run_id) ?? runId,
    status: data?.status === 'finished' ? 'finished' :
      LIVE_RUN_STATUSES.includes(data?.status ?? '') ? 'running' : 'unknown',
    endReason, outcome: data?.outcome ?? null, exitCode: nullableNumber(data?.exit_code),
    succeeded: typeof data?.succeeded === 'boolean' ? data.succeeded : null,
    stopCode: textOrNull(data?.stop_code), apiTurnsUsed: nullableNumber(data?.api_turns_used),
    providerId: textOrNull(data?.provider_id) ?? textOrNull(live?.id) ?? textOrNull(data?.requested_provider_id),
    providerName: textOrNull(data?.provider_name) ?? textOrNull(live?.name), sourceAccess,
    docRef: textOrNull(data?.doc_ref), actionScope: textOrNull(data?.action_scope), groupId: textOrNull(data?.group_id),
    startedAt: textOrNull(data?.started_at), finishedAt: textOrNull(data?.finished_at), ...(failure ? { failure } : {}),
    ...(lastMessage ? { lastMessage } : {}),
  }
}

/** Keyset pages scoped to the open chat; no arbitrary history ceiling. */
export async function fetchChatRuns(scope: ConversationScope, limit: number, cursor?: string, chatId?: string): Promise<AiRunList> {
  const data = await call(() => getRequest<{ items?: Array<{ run_id?: string; doc_ref?: string | null; status?: string; action_scope?: string; group_id?: string; end_reason?: string | null; outcome?: string | null; exit_code?: number | null; succeeded?: boolean | null; started_at?: string | null; finished_at?: string | null }>;
    total?: number; has_more?: boolean; next_cursor?: string | null }>(`${API}/ai-invoke/runs`, { group_id: scope.groupId, limit: Math.min(100, Math.max(1, limit)), ...(cursor ? { cursor } : {}), ...(chatId ? { doc_ref: chatId } : {}) }))
  const items = (data?.items ?? []).filter((item) => typeof item?.run_id === 'string' && item.run_id.trim()).map((item) => ({
    runId: item.run_id!, docRef: textOrNull(item.doc_ref),
    ...(item.status === 'finished' && 'exit_code' in item ? { result: {
      runId: item.run_id!, docRef: textOrNull(item.doc_ref), status: 'finished' as const,
      actionScope: textOrNull(item.action_scope), groupId: textOrNull(item.group_id),
      endReason: textOrNull(item.end_reason), outcome: textOrNull(item.outcome), exitCode: nullableNumber(item.exit_code),
      succeeded: typeof item.succeeded === 'boolean' ? item.succeeded : null,
      startedAt: textOrNull(item.started_at), finishedAt: textOrNull(item.finished_at),
    } } : {}),
  }))
  const total = nullableNumber(data?.total)
  return { items, total, hasMore: data?.has_more !== false || items.length !== (data?.items ?? []).length || (data?.next_cursor === undefined && total != null && total > items.length), ...(data?.next_cursor !== undefined ? { nextCursor: textOrNull(data.next_cursor) } : {}) }
}

export async function cancelRun(runId: string): Promise<void> {
  await call(() => postRequest<unknown>(`${API}/ai-invoke/${encodeURIComponent(runId)}/cancel`, {}))
}

/**
 * B: what a stop of a starting AI call found. `cancelled` = nothing was started and nothing will
 * be; `cancel_pending` = the run is being admitted and is stopped as soon as it exists; `cancelling` / `finished` = the
 * run (`runId`) existed and was stopped (or had already ended).
 */
export interface ChatStartCancel {
  state: 'cancelled' | 'cancel_pending' | 'cancelling' | 'finished'
  runId: string | null
}

/** stops an [AI 호출] press by its `client_request_id`, before /start has named its run. */
export async function cancelChatStart(chatId: string, clientRequestId: string): Promise<ChatStartCancel> {
  const data = await call(
    () => postRequest<{ state?: string; run_id?: string | null }>(`${API}/ai-invoke/start/cancel`, {
      doc_ref: chatId,
      client_request_id: clientRequestId,
    }),
  )
  const state = data?.state
  return {
    state: state === 'cancelled' || state === 'cancel_pending' || state === 'finished' ? state : 'cancelling',
    runId: textOrNull(data?.run_id),
  }
}

/** The chat run still owning this CH document, if any (re-attach after a remount). */
export async function fetchActiveChatRun(chatId: string): Promise<string | null> {
  const groupId = chatId.split('.').slice(0, 3).join('.')
  const data = await call(
    () => getRequest<{ active?: boolean; run_id?: string; status?: string; doc_ref?: string }>(`${API}/ai-invoke/active`, { group_id: groupId }),
  )
  if (!data?.active || !data.run_id || data.doc_ref !== chatId || data.status === 'finished') return null
  return data.run_id
}

/**
 * GET /api/v1/flows/{flow_id}/runs/current — only the status of the Flow's Graph run
 * (`running` / `paused` / `stopping` / `idle` …), or null when the Flow has no run. The Flow id is the chat's group id
 * (the server's 409 `graph_run_locked` names it as `flow_id`). A refused or failed read rejects (the caller waits on).
 */
export async function fetchFlowRunStatus(flowId: string): Promise<string | null> {
  const data = await call(() => getRequest<{ run?: { status?: unknown } | null }>(`${API}/flows/${encodeURIComponent(flowId)}/runs/current`))
  const status = data?.run?.status
  return typeof status === 'string' && status ? status : null
}
