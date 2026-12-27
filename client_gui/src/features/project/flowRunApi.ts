import { toRunGateState } from '@/features/document/api/run'
// Graph run transport: start a Flow's run, read its
// current run, stop and resume a run. snake_case stays inside this file; every request carries this tab's
// `x-canvas-client-id` (flowCanvasApi.ts) like the Graph saver's. A refused request rejects with a
// FlowGraphApiError (flowGraphApi.ts): `code` / `params` are the server's (`run_policy_undecided`,
// `run_already_active`, `run_not_running`, `flow_owned_by_v01`, …), `message` is safe to show.
//
//   command POST /api/v1/flows/{flow_id}/runs { revision_no: null, mode } -> 201 { run } (
//            the earlier implementation step / full command — a new run of the latest revision, or the Flow's idle run going on)
//            `subflow` (a subflow's node key) runs only the cards inside it; a run answers the `subflow` it is scoped to
//   current  GET  /api/v1/flows/{flow_id}/runs/current                 -> { run | null }
//   pause POST /api/v1/runs/{run_id}/pause { reason? } -> { run } (Pause: running -> paused)
//   stop POST /api/v1/runs/{run_id}/stop { reason? } -> { run } (Stop: stopping, then idle)
//   resume   POST /api/v1/runs/{run_id}/resume { reason? }              -> { run }  (a paused run's own command)
//   rewind   POST /api/v1/runs/{run_id}/nodes/{node_key}/time-machine (no body) -> { time_machine, run }
//            (the earlier implementation Graph Time Machine of a done node and everything below it; 409
//            `graph_time_machine_blocked` carries the assessment — its `reasons` and `impact` — in the params)
//
// a run also carries `pending_propagation_count` / `pending_node_keys` (cards approved
// while it was stopped, their successors waiting) and each node `awaiting_approval` / `stage` (O1 / O2 §4-2).
//
// a run also carries its command (`mode`), `idle_reason`, the running / requested execution
// counts with the Flow's `execution_limit`, and each node its attempt's `integration_status` and `hold`. and
// each node its current `attempt_id` (kept only when sent). And each node `node_running` (the
// card's running lock a title save is refused by; kept only when sent). And each node
// `approval_wait_reason` (B-2) and the run `viewer.can_approve` (B-6), kept only when sent.
//
// The run events (P0008 §8.2 `graph_run_status_changed` / `graph_node_state_changed`) are refresh
// signals of the Canvas (flowCanvasEvents.ts), never state.
import { getRequest, postRequest, reportRunStart } from '@shared/api'
import type { RunStartReport } from '@shared/runStartReports'
import { canvasHeaders, num, str, toQuestionState, toQuestionWait, toRaisedQuestions, toReportPolicy, toRoleRunFields, toUncarriedChanges, type Raw } from './flowCanvasApi'
import { FlowGraphApiError, toGraphError, serverRequestIdOf } from './flowGraphApi'
import type { FlowQaResponder, FlowRun, FlowRunNode, FlowRunTimeMachine, FlowRunTimeMachineRefusal } from './types'

export type { RunStartReport }

const rawList = (value: unknown): Raw[] => (Array.isArray(value) ? value.filter((v): v is Raw => !!v && typeof v === 'object') : [])
const strings = (value: unknown): string[] => (Array.isArray(value) ? value.filter((v): v is string => typeof v === 'string') : [])

function toRunNode(raw: Raw): FlowRunNode {
  const running = wholeCount(raw.running_execution_count)
  const requested = wholeCount(raw.requested_execution_count)
  return {
    nodeKey: String(raw.node_key ?? ''),
    status: String(raw.status ?? ''),
    resultDocId: str(raw.result_doc_id),
    ...(typeof raw.awaiting_approval === 'boolean' ? { awaitingApproval: raw.awaiting_approval } : {}),
    ...('stage' in raw ? { stage: str(raw.stage) } : {}),
    ...('integration_status' in raw ? { integrationStatus: str(raw.integration_status) } : {}),
    // why a failed integration failed (`verification_failed`: the result's syntax check).
    ...('integration_reason' in raw ? { integrationReason: str(raw.integration_reason) } : {}),
    // the card whose merge this one waits for (its node key), kept only when sent.
    ...('integration_blocked_by' in raw ? { integrationBlockedBy: str(raw.integration_blocked_by) } : {}),
    ...(typeof raw.hold === 'boolean' ? { hold: raw.hold } : {}),
    ...(typeof raw.discarded === 'boolean' ? { discarded: raw.discarded } : {}),
    ...(typeof raw.question === 'boolean' ? { question: raw.question } : {}),
    ...('question_wait' in raw ? { questionWait: toQuestionWait(raw.question_wait) } : {}),
    // whose turn the card's question is ("AI 답변 중" / "사람 답 대기"), kept only when sent.
    ...('question_state' in raw ? { questionState: toQuestionState(raw.question_state) } : {}),
    // the questions the card's own AI asked, answered ones too, kept only when sent.
    ...('raised_questions' in raw ? { raisedQuestions: toRaisedQuestions(raw.raised_questions) } : {}),
    ...(typeof raw.node_running === 'boolean' ? { nodeRunning: raw.node_running } : {}),
    ...(running !== null ? { runningExecutionCount: running } : {}),
    ...(requested !== null ? { requestedExecutionCount: requested } : {}),
    ...('attempt_id' in raw ? { attemptId: str(raw.attempt_id) } : {}),
    ...('review_exhaustion_approval' in raw ? { reviewExhaustionApproval: raw.review_exhaustion_approval ?? null } : {}),
    ...('judged_approval' in raw ? { judgedApproval: raw.judged_approval ?? null } : {}),
    ...('left_broken' in raw ? { leftBroken: typeof raw.left_broken === 'number' ? raw.left_broken : null } : {}),
    ...('approval_wait_reason' in raw ? { approvalWaitReason: str(raw.approval_wait_reason) } : {}),
    // the report section's policy rejections and "방침 미충족" mark, kept only when sent.
    ...('report_policy' in raw ? { reportPolicy: toReportPolicy(raw.report_policy) } : {}),
    // the earlier attempts' uncommitted changes the card's attempt did not take.
    ...('uncarried_changes' in raw ? { uncarriedChanges: toUncarriedChanges(raw.uncarried_changes) } : {}),
    ...toRoleRunFields(raw),
    ...('intervention' in raw ? { intervention: raw.intervention ?? null } : {}),
    ...(typeof raw.already_published === 'boolean' ? { alreadyPublished: raw.already_published } : {}),
    ...('gate' in raw ? { gate: toRunGateState(raw.gate) } : {}),
    ...(raw.gate && typeof raw.gate === 'object' ? { gateRecoveryResetRequired: (raw.gate as Raw).recovery_reset_required === true } : {}),
  }
}

/** A count the server sent as a whole number of zero or more; null otherwise. */
function wholeCount(value: unknown): number | null {
  return typeof value === 'number' && Number.isInteger(value) && value >= 0 ? value : null
}

const countOf = (value: unknown): number => wholeCount(value) ?? 0

/**
 * the run read's `qa_responders` -> FlowQaResponder[]; an entry without a label or a card
 * is left out (the label is the server's "<card name> · Q Answer", never made up here).
 */
export function toQaResponders(value: unknown): FlowQaResponder[] {
  return rawList(value).flatMap((raw): FlowQaResponder[] => {
    const label = str(raw.label)?.trim()
    const nodeKey = str(raw.node_key)
    if (!label || !nodeKey) return []
    return [{
      label,
      nodeKey,
      cardName: str(raw.card_name) ?? nodeKey,
      itemId: num(raw.item_id),
      seq: num(raw.seq),
      docId: str(raw.doc_id),
      responderRunId: str(raw.responder_run_id),
      providerId: str(raw.provider_id),
      state: str(raw.state) ?? 'starting',
    }]
  })
}

/** The server's `run` object -> FlowRun, or null (no run). */
export function toFlowRun(raw: unknown): FlowRun | null {
  if (!raw || typeof raw !== 'object') return null
  const run = raw as Raw
  const runId = str(run.run_id)
  if (!runId) return null
  return {
    runId,
    flowId: String(run.flow_id ?? ''),
    revisionNo: num(run.revision_no),
    status: String(run.status ?? ''),
    mode: str(run.mode),
    idleReason: str(run.idle_reason),
    runningExecutionCount: countOf(run.running_execution_count),
    requestedExecutionCount: countOf(run.requested_execution_count),
    executionLimit: num(run.execution_limit),
    openNodeKeys: strings(run.open_node_keys),
    nodeRuns: Array.isArray(run.node_runs) ? run.node_runs.filter((n: unknown) => n && typeof n === 'object').map(toRunNode) : null,
    lastEventSeq: num(run.last_event_seq) ?? 0,
    pendingPropagationCount: Math.max(0, num(run.pending_propagation_count) ?? 0),
    pendingNodeKeys: strings(run.pending_node_keys),
    ...(run.viewer && typeof run.viewer === 'object' && typeof (run.viewer as Raw).can_approve === 'boolean'
      ? { viewerCanApprove: (run.viewer as Raw).can_approve as boolean }
      : {}),
    ...(str(run.subflow) ? { subflow: str(run.subflow)! } : {}),
    // (W1): an automatic Q&A responder answers now — kept only when sent.
    ...(typeof run.qa_responding === 'boolean' ? { qaResponding: run.qa_responding } : {}),
    // the run's Q-answer AIs ("<card name> · Q Answer") — kept only when sent.
    ...(Array.isArray(run.qa_responders) ? { qaResponders: toQaResponders(run.qa_responders) } : {}),
  }
}

const flowRunsPath = (flowId: string) => `/api/v1/flows/${encodeURIComponent(flowId)}/runs`
const runPath = (runId: string) => `/api/v1/runs/${encodeURIComponent(runId)}`

/** GET /api/v1/flows/{flowId}/runs/current — the Flow's run (running / paused / stopping / idle), or null. */
export async function fetchCurrentFlowRun(flowId: string): Promise<FlowRun | null> {
  try {
    const response = await getRequest<Raw>(`${flowRunsPath(flowId)}/current`, {}, canvasHeaders())
    return toFlowRun(response.data?.run)
  } catch (error) {
    throw toGraphError(error, 'Failed to read the flow run.')
  }
}

/** A refusal is a successful assessment; transport/server failures reject separately. */
export async function checkFlowRevisionAdoption(flowId: string): Promise<FlowGraphApiError | null> {
  try {
    const response = await getRequest<Raw>(`${flowRunsPath(flowId)}/revision-adoption`, {}, canvasHeaders())
    const data = response.data
    if (data?.adoptable === true) return null
    if (data?.adoptable === false && typeof data.error?.code === 'string') {
      const error = data.error
      return new FlowGraphApiError(str(error.message) ?? '', error.code, error.params ?? {}, num(error.status), null, serverRequestIdOf(response))
    }
    throw new Error('Invalid revision adoption assessment.')
  } catch (error) {
    throw toGraphError(error, 'Failed to check revision adoption.')
  }
}

function runOf(data: Raw | undefined, fallback: string, response?: { status?: number; headers?: unknown }): FlowRun {
  const run = toFlowRun(data?.run)
  if (!run) throw new FlowGraphApiError(fallback, 'run_response_unreadable', {}, response?.status ?? 200, null, serverRequestIdOf(response))
  return run
}

export interface RunCommandIdentity {
  readonly commandRequestId: string
  readonly runId: string
  readonly commandSeq: number
  readonly replayed: boolean
}
export type RunCommandLookup =
  | { kind: 'found'; runId: string; commandSeq: number; mode: FlowRunCommand | null; cause: 'user_start' | 'user_command' }
  | { kind: 'not_found' | 'voided' | 'flow_gone' | 'legacy' }
  /** No verdict on the identity; `error` says why (no answer, a refusal, an unreadable answer). */
  | { kind: 'failed'; error?: FlowGraphApiError }
export type FlowRunAnswer = FlowRun & { command?: RunCommandIdentity }
export const commandUuid = (v: unknown): v is string => typeof v === 'string'
  && /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i.test(v)
const runIdentifier = (v: unknown): v is string => typeof v === 'string' && /^[A-Za-z0-9_.:-]{1,128}$/.test(v)
const positiveSeq = (v: unknown): v is number => typeof v === 'number' && Number.isSafeInteger(v) && v > 0
export function commandIdentityOf(raw: unknown): RunCommandIdentity | undefined {
  if (!raw || typeof raw !== 'object') return undefined
  const c = raw as Raw
  if (!commandUuid(c.command_request_id) || !runIdentifier(c.run_id) || !positiveSeq(c.command_seq) || typeof c.replayed !== 'boolean') return undefined
  return { commandRequestId: c.command_request_id.toLowerCase(), runId: c.run_id, commandSeq: c.command_seq, replayed: c.replayed }
}

async function readCommand(flowId: string, cid: string, voiding: boolean): Promise<RunCommandLookup> {
  const path = `${flowRunsPath(flowId)}/commands/${encodeURIComponent(cid)}`
  try {
    const response = voiding ? await postRequest<Raw>(`${path}/void`, {}, canvasHeaders()) : await getRequest<Raw>(path, {}, canvasHeaders())
    const d = response.data
    const unreadable = (): RunCommandLookup => ({ kind: 'failed',
      error: new FlowGraphApiError('The run command answer is unreadable.', 'run_response_unreadable', {}, response.status ?? 200, null, serverRequestIdOf(response)) })
    if (!d || typeof d !== 'object' || ('voided' in d && typeof d.voided !== 'boolean') || ('found' in d && typeof d.found !== 'boolean')) return unreadable()
    if (d.voided === true && d.found !== true) return { kind: 'voided' }
    if (d.found === true && d.voided !== true && runIdentifier(d.run_id) && positiveSeq(d.command_seq)
      && (d.mode === null || d.mode === 'step' || d.mode === 'full') && ['user_start', 'user_command'].includes(d.cause)) {
      return { kind: 'found', runId: d.run_id, commandSeq: d.command_seq, mode: d.mode, cause: d.cause }
    }
    return !voiding && d.found === false ? { kind: 'not_found' } : unreadable()
  } catch (error) {
    const response = (error as { response?: { status?: number; data?: Raw } })?.response
    const data = response?.data
    const enveloped = data?.ok === false && typeof data?.error?.code === 'string'
    if (enveloped && response?.status === 404 && data?.error?.code === 'flow_not_found') return { kind: 'flow_gone' }
    if ([404, 405].includes(response?.status ?? 0) && !enveloped) return { kind: 'legacy' }
    return { kind: 'failed', error: toGraphError(error, 'Failed to check the run command.') }
  }
}
export const lookupFlowRunCommand = (flowId: string, cid: string) => readCommand(flowId, cid, false)
export const voidFlowRunCommand = (flowId: string, cid: string) => readCommand(flowId, cid, true)

/** The server's step / full command. */
export type FlowRunCommand = 'step' | 'full'

/** Tells the server how a start that met trouble ended (its server log). Best effort: kept in the browser until it is taken. */
export const reportFlowRunStart = (report: RunStartReport): void => { void reportRunStart(report) }

/**
 * POST /api/v1/flows/{flowId}/runs — one step / full command. The server starts a run of the
 * latest revision, or lets the Flow's idle run go on with the command; nothing else is called after it.
 */
export async function startFlowRun(flowId: string, mode: FlowRunCommand = 'full', commandRequestId?: string, subflow?: string): Promise<FlowRunAnswer> {
  try {
    const response = await postRequest<Raw>(flowRunsPath(flowId), {
      revision_no: null, mode, ...(commandRequestId ? { command_request_id: commandRequestId } : {}), ...(subflow ? { subflow } : {}),
    }, canvasHeaders())
    const run = runOf(response.data, 'The run did not start.', response)
    const command = commandIdentityOf(response.data?.command)
    return command && (!commandRequestId || command.commandRequestId === commandRequestId.toLowerCase()) && command.runId === run.runId ? { ...run, command } : run
  } catch (error) {
    throw toGraphError(error, 'Failed to start the flow run.')
  }
}

/** POST /api/v1/runs/{runId}/pause — Pause (running -> paused, open nodes keep their work). */
export async function pauseFlowRun(runId: string, reason?: string): Promise<FlowRun> {
  try {
    const response = await postRequest<Raw>(`${runPath(runId)}/pause`, reason ? { reason } : {}, canvasHeaders())
    return runOf(response.data, 'The run did not pause.', response)
  } catch (error) {
    throw toGraphError(error, 'Failed to pause the flow run.')
  }
}

/**
 * POST /api/v1/runs/{runId}/stop — Stop: the run is stopping at once and idle (stopped) once
 * its AI processes ended; its unfinished nodes go back to pending.
 */
export async function stopFlowRun(runId: string, reason?: string): Promise<FlowRun> {
  try {
    const response = await postRequest<Raw>(`${runPath(runId)}/stop`, reason ? { reason } : {}, canvasHeaders())
    return runOf(response.data, 'The run did not stop.', response)
  } catch (error) {
    throw toGraphError(error, 'Failed to stop the flow run.')
  }
}

/** POST /api/v1/runs/{runId}/resume — a paused run goes on with its own command (results bound meanwhile first). */
export async function resumeFlowRun(runId: string, reason?: string): Promise<FlowRun> {
  try {
    const response = await postRequest<Raw>(`${runPath(runId)}/resume`, reason ? { reason } : {}, canvasHeaders())
    return runOf(response.data, 'The run did not resume.', response)
  } catch (error) {
    throw toGraphError(error, 'Failed to resume the flow run.')
  }
}

/** the server's `time_machine` object -> FlowRunTimeMachine. */
export function toFlowRunTimeMachine(raw: unknown, nodeKey: string): FlowRunTimeMachine {
  const body = raw && typeof raw === 'object' ? (raw as Raw) : {}
  const impact = body.impact && typeof body.impact === 'object' ? (body.impact as Raw) : {}
  const conflict = body.conflict_session && typeof body.conflict_session === 'object' ? (body.conflict_session as Raw) : {}
  return {
    conflictFiles: strings(conflict.files),
    conflictMergeId: typeof conflict.merge_id === 'number' ? conflict.merge_id : null,
    conflictNodeKey: str(conflict.node_key),
    revertSteps: rawList(body.reverts).map((r) => ({ nodeKey: str(r.node_key) ?? '', revertCommit: str(r.revert_commit), outcome: str(r.outcome) })),
    waitingNodeKeys: rawList(body.pending).map((p) => str(p.node_key) ?? '').filter(Boolean),
    operationId: str(body.operation_id),
    operationStatus: str(body.operation_status),
    nodeKey: str(body.node_key) ?? nodeKey,
    impactNodeKeys: strings(impact.node_keys),
    resetNodeKeys: strings(body.reset_node_keys),
    reopenedDocumentIds: strings(body.reopened_document_ids),
    revertedCommitCount: Array.isArray(body.reverts) ? body.reverts.length : 0,
    invalidatedAttemptCount: strings(body.invalidated_attempt_ids).length,
    revokedTokenCount: countOf(body.revoked_token_count),
    idleReason: str(body.idle_reason),
  }
}

/**
 * the assessment a refused Graph Time Machine sends in its params (`reasons` with the
 * server's sentences, `impact.node_keys`), or null when the params carry no reason list.
 */
export function toFlowRunTimeMachineRefusal(params: unknown): FlowRunTimeMachineRefusal | null {
  const body = params && typeof params === 'object' ? (params as Raw) : {}
  if (!Array.isArray(body.reasons)) return null
  const impact = body.impact && typeof body.impact === 'object' ? (body.impact as Raw) : {}
  return {
    reasons: body.reasons
      .filter((r: unknown): r is Raw => !!r && typeof r === 'object')
      .map((r: Raw) => ({ code: String(r.code ?? ''), message: str(r.message) ?? '' })),
    impactNodeKeys: strings(impact.node_keys),
  }
}

/**
 * POST /api/v1/runs/{runId}/nodes/{nodeKey}/time-machine: the Graph Time Machine of a done
 * node: the node and every node below it go back to pending, their merges are reverted on the group branch, and
 * the run stays idle (nothing starts until the next command). Answers what it did and the run after it. A refusal
 * rejects with a FlowGraphApiError carrying the server's code / params / message; a `graph_time_machine_blocked` one
 * also carries the assessment as `timeMachine` (toFlowRunTimeMachineRefusal).
 */
export async function timeMachineFlowRunNode(runId: string, nodeKey: string): Promise<{ run: FlowRun; timeMachine: FlowRunTimeMachine }> {
  try {
    const response = await postRequest<Raw>(`${runPath(runId)}/nodes/${encodeURIComponent(nodeKey)}/time-machine`, {}, canvasHeaders())
    return {
      run: runOf(response.data, 'The Time Machine did not answer the run.'),
      timeMachine: toFlowRunTimeMachine(response.data?.time_machine, nodeKey),
    }
  } catch (error) {
    const refused = toGraphError(error, 'Failed to run the Graph Time Machine.')
    const assessment = toFlowRunTimeMachineRefusal(refused.params)
    if (assessment) Object.defineProperty(refused, 'timeMachine', { value: assessment, configurable: true, enumerable: true })
    throw refused
  }
}

