// A server for the Inspector work plan summary: plan reads that refuse, wait or follow a changing plan, and the quiet reads around the plan line.
import { getRetryDelayMs } from '@shared/api'
import { fixedRandom } from '@testkit/browser/fixedRandom'
import { apiFake, type Hold, type RecordedRequest, type Reply } from '@testkit/network/apiFake'
import { httpError, notFound } from '@testkit/network/httpErrors'
import {
  OTHER_WP_DOC,
  PLAN_FLOWS,
  WP_DOC,
  planSteps,
  stepRow,
  workPlanDocument,
} from '@testkit/seed/features/designer/inspector/features/workPlan/workPlanInspectorData'
import { answerReadsNotFound } from '@testkit/seed/features/designer/inspector/silentReads'
import type { FakeClock } from '@testkit/time/fakeClock'

export const PLAN_ROUTE = 'GET /api/v1/documents/:doc/work-plan'
export const DEPLOY_STATUS_ROUTE = 'GET /api/v1/documents/:doc/work-plan/deploy'
/** The Flow of the plan documents and of the shared sequence Flow the plan nodes sit in. */
export const PLAN_FLOW_ID = PLAN_FLOWS.sequence.flowId
/** A task document of the plan's Flow that is not the plan. */
export const NEW_TASK_DOC = 'flowgate.v02.0048.0040-T'

/** What the server keeps of one plan document. */
export interface PlanState {
  revision: number
  steps: Record<string, unknown>[]
  /** The cards the workflow already started. */
  started: string[]
  editable: boolean
  lockedReason: string | null
  /** The stored plan cannot be read as a table (409 wp_unreadable). */
  unreadable: boolean
  /** Fields of the read answer that replace the generated ones. */
  fields: Record<string, unknown>
}

export interface PlanServer {
  plans: Map<string, PlanState>
  plan(docId?: string): PlanState
  /** Every plan read fails with this reply until `refuseNone`; the random part of the read retries is pinned at 0. */
  refuse(reply: Reply): void
  refuseNone(): void
  /** The next read of the document waits; the returned function answers it with the plan as it is then. */
  holdNextRead(docId: string): () => void
  /** The plan reads sent so far, of one document or of every one. */
  planReads(docId?: string): RecordedRequest[]
  deployReads(): RecordedRequest[]
  /** Every request that is not a read (a save would be one). */
  writes(): RecordedRequest[]
}

const docIdOf = (request: RecordedRequest): string => decodeURIComponent(request.path.split('/')[4] ?? '')

const documentRow = (docId: string): Record<string, unknown> => ({
  doc_id: docId,
  project_id: 'flowgate',
  group_id: docId.split('.').slice(0, 3).join('.'),
  type_code: docId.split('-').pop(),
  title: docId,
  status: 'open',
  doc_review_status: 'approved',
  group_disposed: false,
  is_editable: true,
})

const deployStatusBody = (docId: string): Record<string, unknown> => ({
  doc_id: docId,
  flow_id: PLAN_FLOW_ID,
  wp_node_key: 'gn_wp',
  ownership: 'graph',
  wp_revision_no: 3,
  deployable: true,
  reason: null,
  deployed_count: 0,
  target_count: 2,
  missing_count: 2,
  orphan_count: 0,
  mismatch_count: 0,
  cards: [],
  modes: { first: true, add: false, cleanup: false },
})

/**
 * Answer the plan read of two plan documents (the plan on show: revision 3, a design sheet started; the other: one
 * unassigned design sheet) and the reads around the plan line (the document, the AI run, the deploy status, the questions);
 * any other read is not found.
 */
export function planServer(): PlanServer {
  answerReadsNotFound()
  const plans = new Map<string, PlanState>([
    [WP_DOC, { revision: 3, steps: planSteps(), started: ['D#1'], editable: true, lockedReason: null, unreadable: false, fields: {} }],
    [OTHER_WP_DOC, { revision: 0, steps: [stepRow('D', 1)], started: [], editable: true, lockedReason: null, unreadable: false, fields: {} }],
  ])
  const holds = new Map<string, Hold>()
  let refusal: Reply | null = null

  function answerOf(docId: string): Reply {
    const state = plans.get(docId)
    if (!state) return notFound(`Document not found: ${docId}`)
    if (state.unreadable) {
      return httpError(409, { code: 'wp_unreadable', message: 'm', reason: 'not_json', detail: null, revision_no: state.revision, revisions: [] })
    }
    return apiFake.ok(
      workPlanDocument(
        {
          doc_id: docId,
          revision_no: state.revision,
          steps: state.steps,
          editable: state.editable,
          edit_locked_reason: state.lockedReason,
          doc_review_status: state.editable ? 'pending_review' : 'approved',
          ...state.fields,
        },
        state.started,
      ),
    )
  }

  const planRoute = apiFake.on(PLAN_ROUTE, (request) => {
    const docId = docIdOf(request)
    const held = holds.get(docId)
    if (held) {
      holds.delete(docId)
      return held.reply
    }
    return refusal ?? answerOf(docId)
  })
  const deployRoute = apiFake.on(DEPLOY_STATUS_ROUTE, (request) => apiFake.ok(deployStatusBody(docIdOf(request))))
  apiFake.on('GET /api/v1/documents/:doc', (request) => apiFake.ok(documentRow(docIdOf(request))))
  apiFake.on('GET /api/v1/ai-invoke/active', apiFake.ok({ active: false }))
  apiFake.on('GET /api/v1/q/:doc', (request) => apiFake.ok({ ok: true, qa: { doc_id: docIdOf(request), status: null, items: [] } }))

  return {
    plans,
    plan: (docId = WP_DOC) => plans.get(docId)!,
    refuse(reply) {
      fixedRandom(0)
      refusal = reply
    },
    refuseNone() {
      refusal = null
    },
    holdNextRead(docId) {
      const held = apiFake.hold()
      holds.set(docId, held)
      return () => held.release(answerOf(docId))
    },
    planReads: (docId) => planRoute.requests.filter((request) => docId === undefined || docIdOf(request) === docId),
    deployReads: () => deployRoute.requests,
    writes: () => apiFake.requests.filter((request) => request.method !== 'GET'),
  }
}

/**
 * Move the clock through the waits of a read that found no connection: the shared API sends it again after each of them
 * (the random part is pinned at 0 by `refuse`). The attempts below are the API's own count of sends again.
 */
export async function passReadRetries(clock: FakeClock): Promise<void> {
  const waits = [0, 1, 2, 3, 4].map((attempt) => getRetryDelayMs(attempt))
  await clock.advance(waits.reduce((total, ms) => total + ms, 0))
}
