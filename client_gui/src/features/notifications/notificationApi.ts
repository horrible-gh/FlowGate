import { getRequest, postRequest } from '@shared/api'
import i18n from '@shared/i18n'

export interface InvokeRun {
  key: string
  runId: string | null
  groupId: string
  docId: string | null
  phase: string
  executing?: boolean
  mode: string
  provider: string | null
  reached: number
  target: number
  reason: string | null
  /** The project and Flow of the run; the names are null when the server gave none. */
  projectId: string | null
  projectName: string | null
  flowTitle: string | null
}
export interface AiNotification {
  run_id: string
  /** The account feed names the project of each run; the feed of one project does not. */
  project_id?: string | null
  project_name?: string | null
  doc_ref?: string | null
  doc_title?: string | null
  succeeded?: boolean | null
  stop_code?: string | null
  end_reason?: string | null
  provider_name?: string | null
  docs_reached?: number | null
  docs_target?: number | null
  outcome?: string | null
  last_message_excerpt?: string | null
  finished_at?: string | null
}
export interface QuestionNotification { doc_id: string; title?: string | null; type_code?: string | null }
export interface NotificationPage<T> { items: T[]; total: number; has_more: boolean; limit: number }
export interface NotificationFeed {
  ai_invoke_runs: NotificationPage<AiNotification>
  open_questions: NotificationPage<QuestionNotification>
  degraded_sections?: string[]
}
/** The finished AI runs the signed-in person started, over every project they may read. */
export interface AccountNotificationFeed {
  generated_at?: string
  ai_invoke_runs: NotificationPage<AiNotification>
  degraded_sections?: string[]
}
const record = (v: unknown): Record<string, unknown> => v && typeof v === 'object' ? v as Record<string, unknown> : {}
const str = (v: unknown): string | null => typeof v === 'string' && v.trim() ? v : null
const count = (v: unknown): number => typeof v === 'number' && Number.isFinite(v) && v >= 0 ? v : 0
/** The project and Flow names the server puts on every item of the bell. */
interface FlowNames { readonly projectId: string | null; readonly projectName: string | null; readonly flowTitle: string | null }
const flowNames = (row: Record<string, unknown>): FlowNames =>
  ({ projectId: str(row.project_id), projectName: str(row.project_name), flowTitle: str(row.flow_title) })

/** active-all includes durable finished review cards too; those belong in the AI feed. */
export function normalizeActiveRuns(payload: unknown): InvokeRun[] {
  const data = record(payload)
  const rows: InvokeRun[] = []
  for (const value of Array.isArray(data.runs) ? data.runs : []) {
    const run = record(value)
    const runId = str(run.run_id), groupId = str(run.group_id)
    if (!runId || !groupId || run.status === 'finished') continue
    const chained = !!str(run.chain_id)
    rows.push({ key: runId, runId, groupId, docId: str(run.doc_ref),
      phase: run.status === 'running' ? str(run.execution_phase) ?? 'running' : str(run.status) ?? 'unknown',
      executing: (str(run.execution_phase) ?? str(run.status)) === 'running',
      mode: str(run.mode) ?? 'unknown',
      provider: str(record(run.provider).name),
      reached: count(chained ? run.chain_docs_reached : run.docs_reached_so_far),
      target: count(chained ? run.chain_docs_target : run.docs_target), reason: null, ...flowNames(run) })
  }
  for (const value of Array.isArray(data.paused) ? data.paused : []) {
    const run = record(value), groupId = str(run.group_id)
    if (!groupId || rows.some((row) => row.groupId === groupId)) continue
    const chained = !!str(run.chain_id)
    rows.push({ key: `paused:${groupId}`, runId: null, groupId, docId: str(run.doc_ref),
      phase: 'paused', mode: str(run.mode) ?? 'continuous', provider: str(run.resume_provider_name),
      reached: count(chained ? run.chain_docs_reached : run.docs_reached),
      target: count(chained ? run.chain_docs_target : run.docs_target),
      reason: str(run.stop_reason) ?? str(run.stop_code), ...flowNames(run) })
  }
  return rows
}
/** `background`: the bell's own poll, a read the person did not start (shared/api BackgroundReadOption). */
export interface NotificationReadOptions { background?: boolean }
export async function fetchActiveRuns(options: NotificationReadOptions = {}): Promise<InvokeRun[]> {
  const path = '/api/v1/ai-invoke/active-all'
  return normalizeActiveRuns((await (options.background ? getRequest<unknown>(path, {}, { background: true }) : getRequest<unknown>(path))).data)
}
export async function fetchNotificationFeed(projectId: string, options: NotificationReadOptions = {}): Promise<NotificationFeed> {
  const path = `/api/v1/projects/${encodeURIComponent(projectId)}/notifications`
  return (await (options.background ? getRequest<NotificationFeed>(path, { limit: 50 }, { background: true }) : getRequest<NotificationFeed>(path, { limit: 50 }))).data
}
export async function fetchAccountNotificationFeed(options: NotificationReadOptions = {}): Promise<AccountNotificationFeed> {
  const path = '/api/v1/notifications'
  return (await (options.background ? getRequest<AccountNotificationFeed>(path, { limit: 50 }, { background: true }) : getRequest<AccountNotificationFeed>(path, { limit: 50 }))).data
}
/**
 * the AI activity inside a project's Flows that every viewer of the project sees
 * (`GET /api/v1/ai-invoke/flow-activity?project_id=`, the project's read permission), not only who started it
 * (without `project_id`: the Flows of every project the person may read):
 * - `flows`: each Flow with a live AI run of any kind and how many (`group_id`, `ai_runs`) — the bell's progress mark;
 * - `responders`: each live automatic Q&A responder with the card whose question it answers — the run tab's
 *   "<card name> · Q Answer" rows (state `answering`: a live responder run).
 */
export interface ProjectFlowActivityFlow extends FlowNames { readonly flowId: string; readonly aiRuns: number }
export interface ProjectQaResponder extends FlowNames {
  readonly flowId: string
  readonly label: string
  readonly nodeKey: string
  readonly cardName: string
  readonly itemId: number | null
  readonly seq: number | null
  readonly docId: string | null
  readonly responderRunId: string | null
  readonly providerId: string | null
  readonly state: string
}
export interface ProjectFlowActivity { readonly flows: readonly ProjectFlowActivityFlow[]; readonly responders: readonly ProjectQaResponder[] }
const int = (v: unknown): number | null => typeof v === 'number' && Number.isInteger(v) ? v : null
/** the run tab's label of a Q-answer AI in the screen's language, as the server's run read words it ("<card name> · Q answer"). */
export const qaResponderLabel = (cardName: string): string =>
  String(i18n.global.t('gui.designer.top.notifications.qa_label', { name: cardName }))

export function normalizeFlowActivity(payload: unknown): ProjectFlowActivity {
  const data = record(payload)
  const flows: ProjectFlowActivityFlow[] = []
  for (const value of Array.isArray(data.flows) ? data.flows : []) {
    const flow = record(value), flowId = str(flow.group_id)
    if (flowId && count(flow.ai_runs) > 0) flows.push({ flowId, aiRuns: count(flow.ai_runs), ...flowNames(flow) })
  }
  const responders: ProjectQaResponder[] = []
  for (const value of Array.isArray(data.runs) ? data.runs : []) {
    const run = record(value), flowId = str(run.group_id), runId = str(run.run_id)
    if (!flowId || !runId || (run.kind !== undefined && run.kind !== 'qa_answer')) continue
    // a responder with no card found (a legacy Flow) still shows, by its document
    const cardName = str(run.card_name) ?? str(run.node_key) ?? str(run.doc_ref) ?? runId
    responders.push({ flowId, label: qaResponderLabel(cardName), nodeKey: str(run.node_key) ?? '', cardName,
      itemId: null, seq: int(run.item_seq), docId: str(run.doc_ref), responderRunId: runId,
      providerId: null, state: 'answering', ...flowNames(run) })
  }
  return { flows, responders }
}
/** `projectId` null: every project the person may read. */
export async function fetchFlowActivity(projectId: string | null, options: NotificationReadOptions = {}): Promise<ProjectFlowActivity> {
  const path = '/api/v1/ai-invoke/flow-activity'
  const params = projectId === null ? {} : { project_id: projectId }
  return normalizeFlowActivity((await (options.background ? getRequest<unknown>(path, params, { background: true }) : getRequest<unknown>(path, params))).data)
}
export async function cancelInvokeRun(runId: string): Promise<void> {
  await postRequest(`/api/v1/ai-invoke/${encodeURIComponent(runId)}/cancel`, {})
}

export interface AiNotificationDetail extends AiNotification {
  stop_reason?: string | null
  last_message?: string | null
  provider?: { name?: string | null } | null
}
export async function fetchAiNotificationDetail(runId: string): Promise<AiNotificationDetail> {
  return (await getRequest<AiNotificationDetail>(`/api/v1/ai-invoke/${encodeURIComponent(runId)}`)).data
}
