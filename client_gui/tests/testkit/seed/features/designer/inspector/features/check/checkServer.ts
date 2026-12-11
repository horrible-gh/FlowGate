// The check card's server: the AC review states, the Git state and AI activity of its group, and the final approval, answered as the v0.1 API answers them.
import { apiFake, type Hold, type RecordedRequest, type Reply } from '@testkit/network/apiFake'
import { answerReadsNotFound } from '@testkit/seed/features/designer/inspector/silentReads'
import { PROJECT_ID, SEQUENCE_GRAPH, SEQUENCE_TASK_NODE, selectionOf, targetOf } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import type { FlowGraph, FlowGraphNode, FlowGraphSelection } from '@/features/designer/center/graph/flowGraph'
import type { InspectorTarget } from '@/features/designer/inspector/inspectorTarget'

export const FLOW = 'test2.default.0034'
export const AC_DOC = `${FLOW}.0006-AC`
export const OTHER_AC_DOC = 'test2.default.0016.0004-AC'
/** A Flow other than the AC's. */
export const OTHER_FLOW = 'test2.default.0035'

const MERGE_COMMIT = 'abcdef0123456789'
const APPROVE_PATH = '/api/v1/documents/review_transitions/approve'
const ACTIVE_PATH = '/api/v1/ai-invoke/active'

export const AC_NODE: FlowGraphNode = {
  id: `doc:${AC_DOC}`,
  kind: 'approval',
  title: 'Final Approval',
  state: 'in_progress',
  docType: 'AC',
  x: 520,
  y: 0,
  document: {
    docId: AC_DOC,
    typeCode: 'AC',
    seq: 6,
    title: 'Final Approval',
    docReviewStatus: 'pending_review',
    status: 'draft',
    supersedes: [],
  },
  slot: null,
  nodeRun: null,
}

export const AC_GRAPH: FlowGraph = { ...SEQUENCE_GRAPH, flowId: FLOW, nodes: [SEQUENCE_TASK_NODE, AC_NODE] }

export const acSelection = (fields: Partial<FlowGraph> = {}, node: FlowGraphNode = AC_NODE): FlowGraphSelection =>
  selectionOf({ ...AC_GRAPH, ...fields, nodes: [SEQUENCE_TASK_NODE, node] }, node.id, PROJECT_ID)

export const acTarget = (fields: Partial<InspectorTarget> = {}): InspectorTarget => ({ ...targetOf(acSelection()), ...fields })

/** The group's Git state while its AC still waits: the server offers merge, merge_only and wait. */
export function finalizeState(fields: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    group_id: FLOW,
    branch: 'test2_default_0034',
    base_branch: 'main',
    work_base_ref: 'main',
    default_target: 'main',
    status: 'awaiting_choice',
    default_action: 'merge',
    choices: ['merge', 'merge_only', 'wait'],
    aux_choices: ['push'],
    ahead_count: 2,
    behind_count: 0,
    merge_id: null,
    merge_commit: null,
    approval_pending: false,
    approval_in_flight: false,
    approval_job: null,
    ...fields,
  }
}

/** The group's Git state when there is nothing to reflect. */
export const NONE_STATE = {
  group_id: FLOW,
  branch: null,
  base_branch: null,
  status: 'none',
  default_action: null,
  choices: [],
  aux_choices: [],
  action_axes: null,
  ahead_count: null,
  behind_count: null,
  work_base_ref: null,
  merge_id: null,
  approval_in_flight: false,
  approval_job: null,
}

/** A document as the server answers its read. */
export function docRow(docId: string, status: string, disposed = false) {
  return {
    doc_id: docId,
    project_id: 'test2',
    group_id: docId.split('.').slice(0, 3).join('.'),
    type_code: 'AC',
    seq: 6,
    title: 'Final Approval',
    status: 'draft',
    doc_review_status: status,
    group_disposed: disposed,
  }
}

/** The final approval answer when Git ran: approved, with the Git result. */
export const executedBody = (docId: string, git: Record<string, unknown>) => ({
  ok: true,
  git: { ok: true, terminal: true, result: git },
  approval: { approved: true, document_status: 'approved', root_status: 'wf_done', stage: 'complete', deferred: false },
  job: { job_id: 'job_1', status: 'succeeded' },
  document: docRow(docId, 'approved'),
})

/** The final approval answer when a job finishes it later. */
export const queuedBody = (jobId: string) => ({
  ok: true,
  response_status: 'queued',
  git: { ok: true, terminal: false, queued: true },
  approval: {
    approved: false,
    document_status: 'pending_review',
    root_status: 'wf_in_progress',
    deferred: true,
    stage: 'queued',
    job_id: jobId,
    blocker: { domain: 'merge_target' },
  },
  job: { job_id: jobId, status: 'blocked', stage: 'freeze_wait' },
})

/** The final approval answer when Git went to a conflict review. */
export const handedOffBody = (files: string[]) => ({
  ok: true,
  git: { ok: true, terminal: false, deferred: true, result: { status: 'conflict', merge_id: 12, conflict_files: files } },
  approval: { approved: false, document_status: 'pending_review', root_status: 'wf_in_progress', stage: 'git_finalize', deferred: true, merge_id: 12 },
  job: { job_id: 'job_3', status: 'succeeded' },
})

export interface CheckServer {
  /** The AC documents by doc_id: the review status and whether the group is disposed. */
  readonly acs: Map<string, { status: string; disposed: boolean }>
  /** The group's Git state, as the finalize read answers it. */
  slot: Record<string, unknown>
  /** Whether an AI run owns the group. */
  running: boolean
  /** The next final approval answers with this reply (a function gets the document id); once. */
  answerNextApproval(answer: Reply | ((docId: string) => Reply)): void
  /** The next document read waits; the returned function answers it with the document as it is then. */
  holdNextDocumentRead(): () => void
  /** The next `times` Git reads fail with this reply. */
  failGitRead(reply: Reply, times?: number): void
  /** The final approval calls, in order. */
  approvals(): RecordedRequest[]
  /** The Git reads of a group (the AC's Flow by default). */
  gitReads(groupId?: string): RecordedRequest[]
  /** The AI activity reads. */
  activityReads(): RecordedRequest[]
  /** The reads of one AC document, or of every document. */
  documentReads(docId?: string): RecordedRequest[]
}

const docIdOf = (request: RecordedRequest): string => decodeURIComponent(request.path.split('/')[4] ?? '')
const isDocumentRead = (request: RecordedRequest): boolean =>
  request.method === 'GET' && request.path.startsWith('/api/v1/documents/') && request.path.split('/').length === 5

/**
 * The check card's server, registered after the quiet reads. A document read answers the status the test set, the Git read
 * answers `slot`, and the final approval changes the AC and the Git state the way the server does.
 */
export function checkServer(): CheckServer {
  answerReadsNotFound()
  const acs = new Map([
    [AC_DOC, { status: 'pending_review', disposed: false }],
    [OTHER_AC_DOC, { status: 'pending_review', disposed: false }],
  ])
  let nextApproval: Reply | ((docId: string) => Reply) | null = null
  let nextDocumentRead: Hold | null = null
  let gitFailure: { reply: Reply; left: number } | null = null
  const documentBody = (docId: string) => {
    const ac = acs.get(docId)
    return docRow(docId, ac?.status ?? 'pending_review', ac?.disposed ?? false)
  }

  const server: CheckServer = {
    acs,
    slot: finalizeState(),
    running: false,
    answerNextApproval(answer) {
      nextApproval = answer
    },
    holdNextDocumentRead() {
      const held = apiFake.hold()
      nextDocumentRead = held
      return () => held.release(apiFake.ok(documentBody(AC_DOC)))
    },
    failGitRead(reply, times = 1) {
      gitFailure = { reply, left: times }
    },
    approvals: () => apiFake.requests.filter((request) => request.method === 'POST' && request.path === APPROVE_PATH),
    gitReads: (groupId = FLOW) =>
      apiFake.requests.filter((request) => request.method === 'GET' && request.path === `/api/v1/groups/${groupId}/git/finalize`),
    activityReads: () => apiFake.requests.filter((request) => request.method === 'GET' && request.path === ACTIVE_PATH),
    documentReads: (docId) =>
      apiFake.requests.filter((request) => isDocumentRead(request) && (docId === undefined || request.path === `/api/v1/documents/${docId}`)),
  }

  apiFake.on('GET /api/v1/documents/:doc', (request) => {
    const held = nextDocumentRead
    if (held) {
      nextDocumentRead = null
      return held.reply
    }
    return apiFake.ok(documentBody(docIdOf(request)))
  })
  apiFake.on('GET /api/v1/groups/:group/git/finalize', () => {
    if (gitFailure && gitFailure.left > 0) {
      gitFailure.left -= 1
      return gitFailure.reply
    }
    return apiFake.ok({ ok: true, state: server.slot })
  })
  apiFake.on('GET /api/v1/ai-invoke/active', (request) =>
    apiFake.ok(
      server.running
        ? { ok: true, active: true, run_id: 'run_1', status: 'running', group_id: request.query.group_id }
        : { ok: true, active: false, group_id: request.query.group_id },
    ),
  )
  apiFake.on('GET /api/v1/q/:doc', (request) => apiFake.ok({ ok: true, qa: { doc_id: docIdOf(request), status: null, items: [] } }))
  apiFake.on(`POST ${APPROVE_PATH}`, (request) => {
    const body = request.body as { doc_id: string; git_action?: string }
    if (nextApproval) {
      const answer = nextApproval
      nextApproval = null
      return typeof answer === 'function' ? answer(body.doc_id) : answer
    }
    const ac = acs.get(body.doc_id)
    if (ac) ac.status = 'approved'
    const action = body.git_action
    if (action === 'merge' || action === 'merge_only') {
      server.slot = finalizeState({ status: 'merged', choices: [], merge_commit: MERGE_COMMIT, ahead_count: 0 })
      return apiFake.ok(
        executedBody(body.doc_id, { action, status: 'merged', merge_commit: MERGE_COMMIT, pushed: action === 'merge', conflict_files: [] }),
      )
    }
    return apiFake.ok({ document: docRow(body.doc_id, 'approved') })
  })
  return server
}
