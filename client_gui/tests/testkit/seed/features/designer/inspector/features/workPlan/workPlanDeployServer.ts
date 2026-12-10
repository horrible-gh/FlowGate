// A work plan deploy server of the Inspector: the status read, the preview and the execution of one plan, and the requests they got.
import type { InspectorTarget } from '@/features/designer/inspector/inspectorTarget'
import { apiFake, type RecordedRequest, type Reply } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import { withFacts } from '@testkit/seed/features/designer/inspector/features/cardTargets'
import { SELECTIONS, targetOf } from '@testkit/seed/features/designer/inspector/inspectorSelections'

export const DEPLOY_DOC = 'flowgate.v02.0074.0005-WP'
export const DEPLOY_FLOW = 'flowgate.v02.0074'
export const DEPLOY_PATH = `/api/v1/documents/${encodeURIComponent(DEPLOY_DOC)}/work-plan/deploy`
export const DEPLOY_PREVIEW_PATH = `${DEPLOY_PATH}/preview`

/** The target of the plan card of a Graph Flow, with any field replaced by `over`. */
export function deployTarget(over: Partial<InspectorTarget> = {}): InspectorTarget {
  return withFacts(targetOf(SELECTIONS.graph), 'WP', { docId: DEPLOY_DOC, cardKind: 'plan', ownership: 'graph', readOnly: null, editLock: null, ...over })
}

/** The status read of a plan that is not deployed yet and has two cards to deploy. */
export function deployStatusBody(over: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    ok: true,
    doc_id: DEPLOY_DOC,
    flow_id: DEPLOY_FLOW,
    wp_node_key: 'gn_wp',
    ownership: 'graph',
    wp_revision_no: 4,
    deployable: true,
    reason: null,
    deployed_count: 0,
    target_count: 2,
    missing_count: 2,
    orphan_count: 0,
    mismatch_count: 0,
    cards: [],
    modes: { first: true, add: false, cleanup: false },
    ...over,
  }
}

/** One card row of a preview or an execution; a card to create has no node key yet. */
export function deployCardRow(cardId: string, result: string, over: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    card_id: cardId,
    doc_type: 'T',
    node_key: result === 'create' ? null : `gn_${cardId}`,
    result,
    reason: null,
    instruction: null,
    instruction_reason: null,
    settings_skipped: [],
    ...over,
  }
}

/** The answer of an execution that created the two cards. */
export function deployExecuteBody(mode: string, over: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    ok: true,
    doc_id: DEPLOY_DOC,
    mode,
    cards: [deployCardRow('c_t1', 'create', { node_key: 'gn_a' }), deployCardRow('c_t2', 'create', { node_key: 'gn_b' })],
    counts: { deployed_count: 2, target_count: 2, missing_count: 0, orphan_count: 0, mismatch_count: 0 },
    no_change: false,
    draft_version: 12,
    created_node_keys: ['gn_a', 'gn_b'],
    removed_node_keys: [],
    key_map: { c_t1: 'gn_a', c_t2: 'gn_b' },
    ...over,
  }
}

export interface DeployServer {
  /** The body every status read answers; replace it to change the next reads. */
  status: Record<string, unknown>
  /** The reply of a status read (the `status` body by default). */
  statusReply: () => Reply
  /** The reply to a preview request, given its body. */
  previewReply: (body: Record<string, unknown>) => Reply
  /** The reply to an execution request, given its body. */
  executeReply: (body: Record<string, unknown>) => Reply
  /** A preview answer of `mode`; each one made is numbered: digest `sha-<n>` and draft version `10 + n`. */
  preview: (mode: string, over?: Record<string, unknown>) => Record<string, unknown>
  statusReads: () => RecordedRequest[]
  /** The bodies of the preview requests, in order. */
  previews: () => Record<string, unknown>[]
  /** The bodies of the execution requests, in order. */
  executions: () => Record<string, unknown>[]
  /** The status read answers 500 from now on. */
  failStatusReads: () => void
}

const bodyOf = (request: RecordedRequest) => request.body as Record<string, unknown>

/** Answer the three deploy routes of any plan: a deployable first deployment of two cards unless a spec changes the replies. */
export function deployServer(): DeployServer {
  let made = 0
  const server: DeployServer = {
    status: deployStatusBody(),
    statusReply: () => apiFake.ok(JSON.parse(JSON.stringify(server.status))),
    previewReply: (body) => apiFake.ok(server.preview(String(body.mode))),
    executeReply: (body) => apiFake.ok(deployExecuteBody(String(body.mode))),
    preview: (mode, over = {}) => {
      made += 1
      return {
        ok: true,
        doc_id: DEPLOY_DOC,
        mode,
        flow_id: DEPLOY_FLOW,
        wp_node_key: 'gn_wp',
        cards: [deployCardRow('c_t1', 'create'), deployCardRow('c_t2', 'create')],
        blockers: [],
        writes: true,
        no_change: false,
        executable: true,
        counts: { deployed_count: 0, target_count: 2, missing_count: 2, orphan_count: 0, mismatch_count: 0 },
        baseline: { wp_revision_no: 4, plan_digest: `sha-${made}`, draft_version: 10 + made, base_revision_no: 3, remove_node_keys: [] },
        ...over,
      }
    },
    statusReads: () => statusRoute.requests,
    previews: () => previewRoute.requests.map(bodyOf),
    executions: () => executeRoute.requests.map(bodyOf),
    failStatusReads: () => {
      server.statusReply = () => httpError(500, { ok: false, code: 'internal_error' })
    },
  }
  const statusRoute = apiFake.on('GET /api/v1/documents/:doc/work-plan/deploy', () => server.statusReply())
  const previewRoute = apiFake.on('POST /api/v1/documents/:doc/work-plan/deploy/preview', (request) => server.previewReply(bodyOf(request)))
  const executeRoute = apiFake.on('POST /api/v1/documents/:doc/work-plan/deploy', (request) => server.executeReply(bodyOf(request)))
  return server
}
