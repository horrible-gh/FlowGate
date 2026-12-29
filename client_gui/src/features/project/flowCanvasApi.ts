import { toRunGateState } from '@/features/document/api/run'
// S1+S2 — Graph loader / Graph saver transport (features/project):
// the Canvas read API and the layout save API of P0008 §3 / §4. Reuses the `@shared/api`
// transport like api.ts; snake_case stays inside this file's normalizers. The Designer reaches
// these only through the project store loaders (loadFlowCanvas / saveFlowCanvasLayout).
//
// Every Graph API request carries `x-canvas-client-id` (P0008 §1.1): one opaque id per browser
// tab (this module instance), so the SSE events this tab caused are told apart by tab, not by
// user (P0008 §8.1 / §8.3, flowCanvasEvents.ts).
//
// a node's card title state (`title_state`) and its title save.

import { deleteRequest, extractApiErrorMessage, getRequest, putRequest } from '@shared/api'
import { canvasHeaders } from '@shared/canvasClient'
import { toAiRoleValue } from '@/features/ai/roles/roleValues'
import type { ReportPolicyRecord, RoleRunFields, RoleSubmission, UncarriedChanges } from './types'
import { normalizeApiError } from '@shared/apiErrors'
import type {
  FlowCanvas,
  FlowCanvasCardDocument,
  FlowCanvasDocument,
  FlowCanvasEdge,
  FlowCanvasExternalRelation,
  FlowCanvasGraphBlock,
  FlowCanvasGraphNode,
  FlowCanvasLayoutInput,
  FlowCanvasLayoutResult,
  FlowCanvasLine,
  FlowCanvasLines,
  FlowCanvasNode,
  FlowCanvasNodeLine,
  FlowCanvasNodeRun,
  FlowCanvasOwnership,
  FlowCanvasRun,
  FlowCanvasSlot,
  FlowCanvasSubflow,
  FlowCanvasTitleState,
  FlowCanvasView,
  FlowCanvasViewport,
  FlowCardRef,
  FlowCardCommandsSummary,
  FlowGraphAssignee,
  FlowQuestionState,
  FlowRaisedQuestion,
  FlowSubflowProgress,
} from './types'

export type Raw = Record<string, any>

export const str = (value: unknown): string | null => (typeof value === 'string' ? value : null)
export const num = (value: unknown): number | null => (typeof value === 'number' && Number.isFinite(value) ? value : null)

export function toViewport(raw: Raw | null | undefined): FlowCanvasViewport | null {
  if (!raw || typeof raw !== 'object') return null
  const x = num(raw.x)
  const y = num(raw.y)
  const zoom = num(raw.zoom)
  return x === null || y === null || zoom === null || zoom <= 0 ? null : { x, y, zoom }
}

function toDocument(raw: Raw | null | undefined): FlowCanvasDocument | null {
  if (!raw || typeof raw.doc_id !== 'string') return null
  return {
    docId: raw.doc_id,
    typeCode: str(raw.type_code),
    seq: num(raw.seq),
    title: str(raw.title),
    docReviewStatus: str(raw.doc_review_status),
    status: str(raw.status),
    supersedes: Array.isArray(raw.supersedes) ? raw.supersedes.filter((id: unknown) => typeof id === 'string') : [],
    ...(typeof raw.has_body === 'boolean' ? { hasBody: raw.has_body } : {}),
  }
}

function toSlot(raw: Raw | null | undefined): FlowCanvasSlot | null {
  if (!raw || typeof raw !== 'object') return null
  return {
    itemId: Number(raw.item_id),
    itemSeq: num(raw.item_seq),
    order: Number(raw.order) || 0,
    type: String(raw.type ?? ''),
    label: str(raw.label),
    derivedStatus: str(raw.derived_status),
    protected: raw.protected === true,
    sourceWpCardId: str(raw.source_wp_card_id),
  }
}

export function toAssignee(raw: Raw | null | undefined): FlowGraphAssignee | null {
  if (!raw || typeof raw.kind !== 'string') return null
  return { kind: raw.kind, userId: str(raw.user_id), providerId: str(raw.provider_id) }
}

function toGraphNode(raw: Raw | null | undefined): FlowCanvasGraphNode | null {
  if (!raw || typeof raw !== 'object') return null
  return {
    nodeType: String(raw.node_type ?? 'document'),
    label: str(raw.label) ?? '',
    paletteItemId: str(raw.palette_item_id),
    assignee: toAssignee(raw.assignee),
    rootBound: raw.root_bound === true,
  }
}

// kept for the Inspector; the edge `condition` stays dropped (the top-level `run`: toRun).
// `awaiting_approval` (O1) and `stage` / `instruction_doc_id` (O2), kept only when sent.
// the attempt's `integration_status` / `integration_reason`, `hold` and the attempt's running /
// requested execution counts, kept only when sent. the node's current `attempt_id` too (the Time Machine
// confirmation's basis), kept only when sent. `node_running` (the card's running lock), kept only when sent.
// (B-2): `approval_wait_reason`, kept only when sent.
function toNodeRun(raw: Raw | null | undefined): FlowCanvasNodeRun | null {
  if (!raw || typeof raw !== 'object') return null
  const running = count(raw.running_execution_count)
  const requested = count(raw.requested_execution_count)
  return {
    status: str(raw.status),
    openedAt: str(raw.opened_at),
    finishedAt: str(raw.finished_at),
    resultDocId: str(raw.result_doc_id),
    dispatchErrorCode: str(raw.dispatch?.error_code),
    // the failed AI call's short cause (`provider_capacity`, `provider_failed`, ...), kept only when sent.
    ...(str(raw.dispatch?.error_detail) ? { dispatchErrorDetail: str(raw.dispatch?.error_detail) } : {}),
    // the refused card AI's reason (`owner_no_project_access`, ...), kept only when sent.
    ...(str(raw.dispatch?.start_failure?.reason) ? { startRefusalReason: str(raw.dispatch?.start_failure?.reason) } : {}),
    ...(typeof raw.awaiting_approval === 'boolean' ? { awaitingApproval: raw.awaiting_approval } : {}),
    ...('stage' in raw ? { stage: str(raw.stage) } : {}),
    ...('instruction_doc_id' in raw ? { instructionDocId: str(raw.instruction_doc_id) } : {}),
    ...('integration_status' in raw ? { integrationStatus: str(raw.integration_status) } : {}),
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
    ...('uncarried_changes' in raw ? { uncarriedChanges: toUncarriedChanges(raw.uncarried_changes) } : {}),
    ...toRoleRunFields(raw),
    ...('intervention' in raw ? { intervention: raw.intervention ?? null } : {}),
    ...('gate' in raw ? { gate: toRunGateState(raw.gate) } : {}),
  }
}

/** A count the server sent as a whole number of zero or more; null otherwise. */
const count = (value: unknown): number | null => (typeof value === 'number' && Number.isInteger(value) && value >= 0 ? value : null)

/** the server's `uncarried_changes` -> UncarriedChanges, or null (none, or not its shape). */
export function toUncarriedChanges(raw: unknown): UncarriedChanges | null {
  if (!raw || typeof raw !== 'object') return null
  const value = raw as Raw
  const attempts = count(value.attempts)
  if (!attempts) return null
  return { attempts, files: count(value.files) ?? 0, unknown: value.unknown === true }
}

// the card's document lines (`card_documents`), in the server's order.
// `has_body` and the history counts (`review_count`, `rejection_count`,
// `history_count`), kept only when sent — a line from an older server says nothing about them.
export function toCardDocument(line: Raw): FlowCanvasCardDocument {
  const reviewCount = count(line.review_count)
  const rejectionCount = count(line.rejection_count)
  const historyCount = count(line.history_count)
  return {
    slot: String(line.slot),
    docType: str(line.doc_type),
    author: str(line.author),
    docId: str(line.doc_id),
    title: str(line.title),
    status: str(line.status),
    docReviewStatus: str(line.doc_review_status),
    ...(typeof line.has_body === 'boolean' ? { hasBody: line.has_body } : {}),
    ...(typeof line.instruction_omitted === 'boolean' ? { instructionOmitted: line.instruction_omitted } : {}),
    ...(typeof line.body_state === 'string' || line.body_state === null ? { bodyState: line.body_state } : {}),
    ...(reviewCount !== null ? { reviewCount } : {}),
    ...(rejectionCount !== null ? { rejectionCount } : {}),
    ...(historyCount !== null ? { historyCount } : {}),
  }
}

export function toCardDocuments(raw: unknown): FlowCanvasCardDocument[] {
  if (!Array.isArray(raw)) return []
  return raw
    .filter((line): line is Raw => !!line && typeof line === 'object' && typeof line.slot === 'string')
    .map(toCardDocument)
}

// the top-level `run` block — its status keeps the run lock while the run read is
// pending or failed. A block without a run id and status is no run. Its `last_event_seq`, kept only when sent.
// and the run band's facts of the same read, each kept only when sent.
function toRun(raw: Raw | null | undefined): FlowCanvasRun | null {
  if (!raw || typeof raw.run_id !== 'string' || typeof raw.status !== 'string') return null
  const lastEventSeq = count(raw.last_event_seq)
  return {
    runId: raw.run_id,
    status: raw.status,
    revisionNo: num(raw.revision_no),
    ...(lastEventSeq !== null ? { lastEventSeq } : {}),
    ...toRunBand(raw),
  }
}

function toRunBand(raw: Raw): Partial<FlowCanvasRun> {
  const running = count(raw.running_execution_count)
  const requested = count(raw.requested_execution_count)
  const pending = count(raw.pending_propagation_count)
  return {
    ...('mode' in raw ? { mode: str(raw.mode) } : {}),
    ...('idle_reason' in raw ? { idleReason: str(raw.idle_reason) } : {}),
    ...(running !== null ? { runningExecutionCount: running } : {}),
    ...(requested !== null ? { requestedExecutionCount: requested } : {}),
    ...('execution_limit' in raw ? { executionLimit: num(raw.execution_limit) } : {}),
    ...(pending !== null ? { pendingPropagationCount: pending } : {}),
    ...(Array.isArray(raw.pending_node_keys)
      ? { pendingNodeKeys: raw.pending_node_keys.filter((key: unknown): key is string => typeof key === 'string') }
      : {}),
    // (W1): the same read's automatic Q&A responder fact, kept only when sent.
    ...(typeof raw.qa_responding === 'boolean' ? { qaResponding: raw.qa_responding } : {}),
  }
}

/** a card's `line` block -> FlowCanvasNodeLine, or null (no line, or malformed). */
export function toNodeLine(raw: unknown): FlowCanvasNodeLine | null {
  const value = raw as Raw | null
  const lineNo = count(value?.line_no)
  if (!value || typeof value !== 'object' || !lineNo) return null
  return { lineNo, suffix: str(value.suffix), head: value.head === true, pinned: value.pinned === true }
}

/** the top-level `lines` block -> FlowCanvasLines, or null (none drawn, or malformed). */
export function toLines(raw: unknown): FlowCanvasLines | null {
  const value = raw as Raw | null
  if (!value || typeof value !== 'object' || !Array.isArray(value.lines)) return null
  const lines: FlowCanvasLine[] = value.lines
    .filter((line: unknown): line is Raw => !!line && typeof line === 'object' && !!count((line as Raw).line_no))
    .map((line: Raw) => ({
      lineNo: count(line.line_no)!,
      suffix: str(line.suffix),
      headNodeKey: str(line.head_node_key),
      pinned: line.pinned === true,
      edgeIds: Array.isArray(line.edge_ids) ? line.edge_ids.filter((id: unknown): id is string => typeof id === 'string') : [],
      branch: str(line.branch),
    }))
  const mainlines = Array.isArray(value.mainlines)
    ? value.mainlines
      .filter((m: unknown): m is Raw => !!m && typeof (m as Raw).source === 'string' && typeof (m as Raw).target === 'string')
      .map((m: Raw) => ({ source: m.source as string, target: m.target as string }))
    : []
  const violations = Array.isArray(value.violations)
    ? value.violations
      .filter((v: unknown): v is Raw => !!v && typeof (v as Raw).node_key === 'string')
      .map((v: Raw) => ({
        nodeKey: v.node_key as string,
        lines: Array.isArray(v.lines) ? v.lines.filter((n: unknown): n is number => typeof n === 'number') : [],
      }))
    : []
  return { flowBranch: str(value.flow_branch) || null, lines, mainlines, violations }
}

function toView(raw: Raw | null | undefined): FlowCanvasView | null {
  if (!raw || typeof raw.mode !== 'string') return null
  return { mode: raw.mode, revisionNo: num(raw.revision_no), draftVersion: num(raw.draft_version) }
}

function toGraphBlock(raw: Raw | null | undefined): FlowCanvasGraphBlock {
  const draft = raw?.draft
  const binding = raw?.root_binding
  return {
    draft: draft && typeof draft === 'object' && num(draft.draft_version) !== null
      ? {
          draftVersion: num(draft.draft_version)!,
          baseRevisionNo: num(draft.base_revision_no),
          updatedAt: str(draft.updated_at),
          updatedBy: str(draft.updated_by),
          confirmable: draft.confirmable === true,
          blockedReason: str(draft.blocked_reason),
        }
      : null,
    latestRevisionNo: num(raw?.latest_revision_no),
    rootBinding: binding && typeof binding.node_key === 'string'
      ? { nodeKey: binding.node_key, docId: str(binding.doc_id), boundAtRevisionNo: num(binding.bound_at_revision_no) }
      : null,
  }
}

/** The Canvas a save names (`canvas`): a subflow's node key, or `main`; nothing when the caller named none. */
export function canvasName(subflowKey: string | null | undefined): { canvas?: string } {
  return subflowKey === undefined ? {} : { canvas: subflowKey ?? 'main' }
}

/** `cards` / `done` / `state` of a subflow -> FlowSubflowProgress, or null (not a subflow, or an older answer). */
export function toSubflowProgress(raw: Raw | null | undefined): FlowSubflowProgress | null {
  const cards = count(raw?.cards)
  if (!raw || cards === null) return null
  return { cards, done: Math.min(cards, count(raw.done) ?? 0), state: str(raw.state) ?? 'waiting' }
}

function toSubflow(raw: Raw | null | undefined): FlowCanvasSubflow | null {
  const nodeKey = str(raw?.node_key)
  if (!raw || !nodeKey) return null
  return {
    nodeKey,
    cardRef: toCardRef(raw.card_ref),
    title: str(raw.title) ?? '',
    startNodeKey: str(raw.start_node_key),
    endNodeKey: str(raw.end_node_key),
    ...(toSubflowProgress(raw) ?? { cards: 0, done: 0, state: 'waiting' }),
  }
}

function toNode(raw: Raw): FlowCanvasNode {
  const position = raw.position ?? {}
  const subflow = raw.kind === 'subflow' ? toSubflowProgress(raw) : null
  const nodeRun = toNodeRun(raw.node_run)
  const displayDocType = str(raw.display_doc_type)
  return {
    nodeKey: String(raw.node_key),
    identitySource: String(raw.identity_source ?? ''),
    origin: String(raw.origin ?? ''),
    kind: String(raw.kind ?? 'unknown'),
    docType: str(raw.doc_type),
    ...(displayDocType ? { displayDocType } : {}),
    title: str(raw.title) ?? '',
    state: str(raw.state),
    position: { x: num(position.x) ?? 0, y: num(position.y) ?? 0, source: String(position.source ?? 'auto') },
    editable: { move: raw.editable?.move === true, structure: raw.editable?.structure === true },
    document: toDocument(raw.document),
    slot: toSlot(raw.slot),
    graphNode: toGraphNode(raw.graph_node),
    // Only a Graph node with a run carries it (the field stays absent elsewhere, as before 0048).
    ...(nodeRun ? { nodeRun } : {}),
    // Only a Graph / draft node carries its card lines (absent on document and sequence nodes).
    ...(Array.isArray(raw.card_documents) ? { cardDocuments: toCardDocuments(raw.card_documents) } : {}),
    ...(subflow ? { subflow } : {}),
    // kept only when sent (an older server sends none: no title edit, no version compare).
    ...('title_state' in raw ? { titleState: toTitleState(raw.title_state) } : {}),
    // the card's display ids, kept only when sent (null = no number yet).
    ...('card_ref' in raw ? { cardRef: toCardRef(raw.card_ref) } : {}),
    // the card's line, kept only when sent.
    ...('line' in raw ? { line: toNodeLine(raw.line) } : {}),
    // A command card's summary, kept only when sent (null: the server could not read it).
    ...('commands' in raw ? { commands: toCommandsSummary(raw.commands) } : {}),
  }
}

/** `commands` of a command card -> FlowCardCommandsSummary, or null (not readable, or malformed). */
export function toCommandsSummary(raw: unknown): FlowCardCommandsSummary | null {
  const value = raw as Raw | null
  if (!value || typeof value !== 'object') return null
  const last = value.last_run as Raw | null | undefined
  return {
    count: count(value.count) ?? 0,
    first: str(value.first),
    lastRun: last && typeof last === 'object'
      ? {
          runNo: count(last.run_no) ?? 0,
          status: String(last.status ?? ''),
          total: count(last.total) ?? 0,
          succeeded: count(last.succeeded) ?? 0,
          stoppedAt: count(last.stopped_at),
          current: count(last.current),
          startedAt: str(last.started_at),
          finishedAt: str(last.finished_at),
        }
      : null,
  }
}

/** `card_ref` -> FlowCardRef, or null (no number yet, or malformed). */
export function toCardRef(raw: unknown): FlowCardRef | null {
  const value = raw as Raw | null
  if (!value || typeof value !== 'object') return null
  const cardNo = count(value.card_no)
  const local = str(value.local)
  const short = str(value.short)
  const full = str(value.full)
  if (!cardNo || !local || !short || !full) return null
  return { cardNo, local, short, moduleRef: str(value.module_ref), full }
}

/** `title_state` -> one bundle, or null (not a title node, or malformed). */
export function toTitleState(raw: unknown): FlowCanvasTitleState | null {
  const value = raw as Raw | null
  const version = count(value?.version)
  if (!value || typeof value !== 'object' || version === null) return null
  return { title: str(value.title), titleSource: str(value.title_source), version }
}

function toEdge(raw: Raw): FlowCanvasEdge {
  return {
    edgeId: String(raw.edge_id),
    edgeClass: String(raw.edge_class ?? 'execution'),
    origin: String(raw.origin ?? ''),
    source: String(raw.source),
    target: String(raw.target),
    relation: str(raw.relation),
    editable: raw.editable === true,
    // the line the execution arrow carries, kept only when sent.
    ...('line_no' in raw ? { lineNo: num(raw.line_no) } : {}),
    ...(typeof raw.continues_line === 'boolean' ? { continuesLine: raw.continues_line } : {}),
  }
}

function toExternal(raw: Raw): FlowCanvasExternalRelation {
  return {
    nodeKey: String(raw.node_key),
    relation: String(raw.relation ?? ''),
    otherDocId: String(raw.other_doc_id ?? ''),
    otherFlowId: str(raw.other_flow_id),
    otherTitle: str(raw.other_title),
  }
}

export function toOwnership(raw: Raw | null | undefined): FlowCanvasOwnership {
  return {
    state: String(raw?.state ?? 'unassigned'),
    sequenceRootDocId: str(raw?.sequence_root_doc_id),
    graphRevisionNo: num(raw?.graph_revision_no),
    assignedAt: str(raw?.assigned_at),
  }
}

export function toFlowCanvas(raw: Raw): FlowCanvas {
  const ownership = raw.ownership ?? {}
  const identity = raw.identity ?? {}
  const collapsed = raw.collapsed ?? {}
  const subflow = toSubflow(raw.subflow)
  return {
    flowId: String(raw.flow_id),
    projectId: str(raw.project_id),
    ownership: toOwnership(ownership),
    projection: String(raw.projection ?? ''),
    nodes: Array.isArray(raw.nodes) ? raw.nodes.map(toNode) : [],
    edges: Array.isArray(raw.edges) ? raw.edges.map(toEdge) : [],
    externalRelations: Array.isArray(raw.external_relations) ? raw.external_relations.map(toExternal) : [],
    viewport: toViewport(raw.viewport),
    identity: {
      sequenceTag: str(identity.sequence_tag),
      rematched: identity.rematched === true,
      retiredNodeKeys: Array.isArray(identity.retired_node_keys) ? identity.retired_node_keys.map(String) : [],
    },
    collapsed: {
      applied: Array.isArray(collapsed.applied) ? collapsed.applied.map(String) : [],
      ignoredKeys: Array.isArray(collapsed.ignored_keys) ? collapsed.ignored_keys.map(String) : [],
      hiddenCounts: collapsed.hidden_counts && typeof collapsed.hidden_counts === 'object' ? { ...collapsed.hidden_counts } : {},
    },
    view: toView(raw.view),
    graph: toGraphBlock(raw.graph),
    // Absent from an older server's answer: the Canvas then says nothing about the run.
    ...('run' in raw ? { run: toRun(raw.run) } : {}),
    // the lines of the drawn definition, kept only when sent.
    ...('lines' in raw ? { lines: toLines(raw.lines) } : {}),
    ...(subflow ? { subflow } : {}),
  }
}

// Same shape as api.ts: a displayable message, with the transport error kept as `cause`.
// and its HTTP status / network failure (`status` / `network`), so the Designer tells a
// refused Flow (403 / 404) apart from a passing failure.
export function wrapError(error: unknown, fallback: string): Error {
  const { status, network } = normalizeApiError(error)
  const wrapped = new Error(extractApiErrorMessage(error, fallback)) as Error & { cause?: unknown; status: number | null; network: boolean }
  wrapped.cause = error
  wrapped.status = status
  wrapped.network = network
  return wrapped
}

/** DELETE /api/v1/documents/{docId} - an orphan empty document card's Delete. A refusal rejects with the server's message. */
export async function deleteFlowDocument(docId: string): Promise<void> {
  try {
    await deleteRequest(`/api/v1/documents/${encodeURIComponent(docId)}`)
  } catch (error) {
    throw wrapError(error, 'Failed to delete the document.')
  }
}

const canvasPath = (flowId: string) => `/api/v1/flows/${encodeURIComponent(flowId)}/canvas`

export { CANVAS_CLIENT_ID, canvasHeaders } from '@shared/canvasClient'

// a Canvas write of this tab that got no answer (timeout, dropped connection) may still be
// stored by the server later. Its change event then carries this tab's id and would be dropped as already applied
// (flowCanvasEvents), so the Flow stayed as the re-read after the failure showed it — without the card that write
// stored — until a reload. Each such write is kept by what it stores — a draft save by the draft version it makes,
// a layout save by the cards it moves — until the own change event of exactly that write arrives (that event is
// read again) or a later answered draft save of the Flow makes it moot. An own event of anything else (a title, a
// layout while a draft is still open, an older draft version) is dropped as before and settles nothing, so several
// lost writes of one Flow and events arriving in any order each get their own read.
export type UnansweredCanvasWrite =
  | { readonly kind: 'draft'; readonly draftVersion: number }
  | { readonly kind: 'layout'; readonly nodeKeys: readonly string[] }
const unansweredWrites = new Map<string, UnansweredCanvasWrite[]>()
/** A write of this tab to `flowId`'s Canvas got no answer: the server may still store it. */
export function markUnansweredCanvasWrite(flowId: string, write: UnansweredCanvasWrite): void {
  unansweredWrites.set(flowId, [...(unansweredWrites.get(flowId) ?? []), write])
}
/** The writes of `flowId` still waiting for their own change event (for tests and diagnostics). */
export function unansweredCanvasWrites(flowId: string): readonly UnansweredCanvasWrite[] {
  return unansweredWrites.get(flowId) ?? []
}
function keepUnanswered(flowId: string, writes: UnansweredCanvasWrite[]): void {
  if (writes.length) unansweredWrites.set(flowId, writes)
  else unansweredWrites.delete(flowId)
}
/**
 * An own change event of `flowId` (its `reason`, `draft_version`, `node_keys`): true when it is the commit of a
 * write that got no answer — then the Flow is read again and that write (with the drafts it makes moot) is settled.
 */
export function settleUnansweredCanvasWrite(flowId: string, event: Raw): boolean {
  const writes = unansweredWrites.get(flowId)
  if (!writes?.length) return false
  if (event.reason === 'draft') {
    const version = num(event.draft_version)
    // A stored draft version v: every lost draft save making v or an older version has landed or can no longer.
    const rest = writes.filter((w) => w.kind !== 'draft' || (version !== null && w.draftVersion > version))
    if (rest.length === writes.length) return false
    keepUnanswered(flowId, rest)
    return true
  }
  if (event.reason === 'layout') {
    const moved = new Set(Array.isArray(event.node_keys) ? event.node_keys.filter((k: unknown) => typeof k === 'string') : [])
    const at = writes.findIndex((w) => w.kind === 'layout' && (moved.size === 0 || w.nodeKeys.some((k) => moved.has(k))))
    if (at < 0) return false
    keepUnanswered(flowId, writes.filter((_, i) => i !== at))
    return true
  }
  return false
}
/** A draft save of `flowId` was answered with `draftVersion`: a lost save making that version or an older one can no longer land. */
export function answeredCanvasDraft(flowId: string, draftVersion: number): void {
  const writes = unansweredWrites.get(flowId)
  if (writes) keepUnanswered(flowId, writes.filter((w) => w.kind !== 'draft' || w.draftVersion > draftVersion))
}

/**
 * GET /api/v1/flows/{flowId}/canvas — the Flow's Canvas graph. `view` (`draft` | `revision`)
 * picks the Graph definition of a Graph Flow; omitted, the server picks (P0008 §3). `collapse`:
 * the collapse groups (P0008 §2.5, e.g. `conversation`) whose free documents the server leaves out. `subflow`: the
 * inside of that subflow card instead of the main Canvas (404 `subflow_not_found` when it is gone).
 */
export async function fetchFlowCanvas(
  flowId: string, view?: string, collapse: readonly string[] = [], subflow?: string | null,
): Promise<FlowCanvas> {
  const params: Record<string, string> = {}
  if (view) params.view = view
  if (collapse.length) params.collapse = collapse.join(',')
  if (subflow) params.subflow = subflow
  try {
    const response = await getRequest<Raw>(canvasPath(flowId), params, canvasHeaders())
    return toFlowCanvas(response.data ?? {})
  } catch (error) {
    throw wrapError(error, 'Failed to load the flow canvas.')
  }
}

/** a refused title save — the server's `error.code` / `params`, its sentence. */
export class FlowNodeTitleError extends Error {
  readonly code: string | null
  readonly params: Record<string, unknown>
  readonly status: number | null

  constructor(message: string, code: string | null, params: Record<string, unknown>, status: number | null) {
    super(message)
    this.name = 'FlowNodeTitleError'
    this.code = code
    this.params = params
    this.status = status
  }
}

/**
 * PUT /api/v1/flows/{flowId}/graph/nodes/{nodeKey}/title — the title only (no
 * version: the server never refuses on one). Resolves the saved `title_state`; a refusal rejects with FlowNodeTitleError.
 */
export async function nodeTitleSave(flowId: string, nodeKey: string, title: string): Promise<FlowCanvasTitleState> {
  const path = `/api/v1/flows/${encodeURIComponent(flowId)}/graph/nodes/${encodeURIComponent(nodeKey)}/title`
  let data: Raw
  try {
    data = (await putRequest<Raw>(path, { title }, canvasHeaders())).data ?? {}
  } catch (error) {
    const response = (error as { response?: { status?: number; data?: Raw } } | null)?.response
    const envelope = response?.data?.error
    const message = str(envelope?.message) || wrapError(error, 'Failed to save the card title.').message
    const params = envelope?.params && typeof envelope.params === 'object' ? { ...envelope.params } : {}
    const refusal = new FlowNodeTitleError(message, str(envelope?.code), params, num(response?.status))
    ;(refusal as Error & { cause?: unknown }).cause = error
    throw refusal
  }
  const state = toTitleState(data.title_state)
  if (!state) throw new FlowNodeTitleError('Failed to save the card title.', null, {}, null)
  return state
}

/** PUT /api/v1/flows/{flowId}/canvas/layout — moved node positions and / or the viewport. */
export async function saveFlowCanvasLayout(flowId: string, input: FlowCanvasLayoutInput): Promise<FlowCanvasLayoutResult> {
  try {
    const response = await putRequest<Raw>(`${canvasPath(flowId)}/layout`, {
      positions: input.positions.map((p) => ({ node_key: p.nodeKey, x: p.x, y: p.y })),
      viewport: input.viewport
        ? {
            x: input.viewport.x, y: input.viewport.y, zoom: input.viewport.zoom,
            ...(input.viewport.width && input.viewport.width > 0 ? { width: input.viewport.width } : {}),
          }
        : null,
      ...canvasName(input.subflowKey),
    }, canvasHeaders())
    const data = response.data ?? {}
    return {
      savedPositions: Number(data.saved_positions) || 0,
      viewportSaved: data.viewport_saved === true,
      ignored: Array.isArray(data.ignored)
        ? data.ignored.map((item: Raw) => ({ nodeKey: String(item.node_key), reason: String(item.reason ?? '') }))
        : [],
    }
  } catch (error) {
    const wrapped = wrapError(error, 'Failed to save the flow canvas layout.') as Error & { network?: boolean }
    // Only moved cards make the server announce the layout (a viewport alone is not an event).
    if (wrapped.network && input.positions.length) {
      markUnansweredCanvasWrite(flowId, { kind: 'layout', nodeKeys: input.positions.map((p) => p.nodeKey) })
    }
    throw wrapped
  }
}

function toRoleSubmission(raw: Raw | null | undefined): RoleSubmission | null {
  return raw ? { docId: str(raw.doc_id), revisionNo: num(raw.revision_no), rejectionCount: num(raw.rejection_count) } : null
}
export function toRoleRunFields(raw: Raw): RoleRunFields {
  return {
    ...('wait_reason' in raw ? { waitReason: raw.wait_reason ? {
      code: String(raw.wait_reason.code ?? ''), role: str(raw.wait_reason.role), stage: str(raw.wait_reason.stage), seq: num(raw.wait_reason.seq), detail: str(raw.wait_reason.detail),
    } : null } : {}),
    ...('approval_wait_submission' in raw ? { approvalWaitSubmission: toRoleSubmission(raw.approval_wait_submission) } : {}),
    ...('stage_assignments' in raw ? { stageAssignments: Array.isArray(raw.stage_assignments) ? raw.stage_assignments.map((item: Raw) => ({
      stage: str(item.stage), seq: num(item.seq), current: item.current === true, role: str(item.role), actor: str(item.actor), actorReason: str(item.actor_reason),
      providerId: str(item.provider_id), providerName: str(item.provider_name), roleValue: toAiRoleValue(item.role_value), source: str(item.source), cause: str(item.cause),
      plan: item.plan ? { instructionType: str(item.plan.instruction_type), resultType: str(item.plan.result_type) } : null,
      reusedDocId: str(item.reused_doc_id), reviewRounds: num(item.review_rounds), reworkProviderId: str(item.rework_provider_id),
      author: str(item.author), authorProviderId: str(item.author_provider_id), basis: toRoleSubmission(item.basis), decidedAt: str(item.decided_at),
      stageState: str(item.stage_state), failCause: str(item.fail_cause), verdict: str(item.verdict), intent: item.intent ? { kind: str(item.intent.kind), execId: str(item.intent.exec_id) } : null,
    })) : null } : {}),
  }
}

export function toQuestionWait(value: unknown) {
  if (!Array.isArray(value)) return []
  return value.filter((item): item is Raw => !!item && typeof item === 'object' && typeof item.seq === 'number')
    .map(item => ({ seq: item.seq as number, state: str(item.state) ?? 'pending', code: str(item.code), message: str(item.message) }))
}

/** a node run's `question_state` — `ai_answering` / `awaiting_human`, else null. */
/**
 * a node run's `report_policy` — the report section's policy rejections of its attempt and
 * the "방침 미충족" mark. Null when not an object or it records nothing; a malformed reason row is skipped.
 */
export function toReportPolicy(value: unknown): ReportPolicyRecord | null {
  if (!value || typeof value !== 'object') return null
  const raw = value as Raw
  const rejections = typeof raw.rejections === 'number' && Number.isInteger(raw.rejections) && raw.rejections >= 0 ? raw.rejections : 0
  const reasons = (Array.isArray(raw.reasons) ? raw.reasons : [])
    .filter((row): row is Raw => !!row && typeof row === 'object' && typeof (row as Raw).reason === 'string')
    .map((row) => ({
      reason: String(row.reason),
      doc_id: typeof row.doc_id === 'string' ? row.doc_id : null,
      seq: typeof row.seq === 'number' && Number.isInteger(row.seq) ? row.seq : null,
    }))
  const unmet = raw.unmet === true
  const limit = typeof raw.limit === 'number' && Number.isInteger(raw.limit) ? raw.limit : null
  if (!rejections && !unmet) return null
  return { rejections, reasons, unmet, limit }
}

/** a node run's `raised_questions` — the questions of all the card's attempts on any document of the Flow; a malformed row is skipped. */
export function toRaisedQuestions(value: unknown): FlowRaisedQuestion[] {
  if (!Array.isArray(value)) return []
  return value
    .filter((item): item is Raw => !!item && typeof item === 'object' && typeof item.item_id === 'number' && typeof item.doc_id === 'string')
    .map((item) => ({ itemId: item.item_id as number, docId: item.doc_id as string, docType: str(item.doc_type) }))
}

export function toQuestionState(value: unknown): FlowQuestionState | null {
  return value === 'ai_answering' || value === 'awaiting_human' ? value : null
}
