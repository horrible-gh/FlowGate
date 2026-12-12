// Serves the deploy status, preview and execution of a work plan and reads the 「지시 생략」 buttons of the edit window.
import { apiFake, type RecordedRequest, type Reply } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import { PLAN_DOC, PLAN_FLOW, WP_PATH, q } from '@testkit/seed/features/workPlanWindow/planEditHost'

export const DEPLOY_PATH = `${WP_PATH}/deploy`
export const PREVIEW_PATH = `${DEPLOY_PATH}/preview`
export const STATUS_ROUTE = 'GET /api/v1/documents/:doc/work-plan/deploy'
export const PREVIEW_ROUTE = 'POST /api/v1/documents/:doc/work-plan/deploy/preview'
export const EXECUTE_ROUTE = 'POST /api/v1/documents/:doc/work-plan/deploy'

export interface DeployServer {
  /** The status read answer; null makes the status read fail. */
  status: Record<string, unknown> | null
  /** The answer to a preview, from the request body. */
  preview: (body: any) => Reply
  /** The answer to an execution, from the request body. */
  execute: (body: any) => Reply
  /** A preview answer for the body, numbering its baseline (digest-N, draft version 40 + N). */
  previewOf(body: any, over?: Record<string, unknown>): Record<string, unknown>
  statusReads(): number
  previewBodies(): Array<Record<string, unknown>>
  executeBodies(): Array<Record<string, unknown>>
  /** Every POST the window sent. */
  posts(): RecordedRequest[]
}

export function statusAnswer(over: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    ok: true, doc_id: PLAN_DOC, flow_id: PLAN_FLOW, wp_node_key: 'gn_wp', ownership: 'graph', wp_revision_no: 2, deployable: true, reason: null,
    deployed_count: 0, target_count: 4, missing_count: 4, orphan_count: 0, mismatch_count: 0, cards: [], modes: { first: true, add: false, cleanup: false },
    ...over,
  }
}

export const deployCard = (cardId: string, over: Record<string, unknown> = {}) => ({
  card_id: cardId, doc_type: 'T', node_key: `gn_${cardId}`, result: 'already_deployed', reason: null, instruction: 'instruction_write', instruction_reason: null, settings_skipped: [], ...over,
})

/** An execution answer that reports the given cards. */
export const executed = (cards: unknown[]) => (body: any): Reply => apiFake.ok({
  ok: true, doc_id: PLAN_DOC, mode: body.mode, cards, no_change: false, draft_version: 50, created_node_keys: [], removed_node_keys: [], key_map: {}, counts: {},
})

/** Register the deploy routes (a plan with no deployed card, every preview and execution accepted). */
export function serveDeploy(): DeployServer {
  let previews = 0
  const server: DeployServer = {
    status: statusAnswer(),
    preview: (body) => apiFake.ok(server.previewOf(body)),
    execute: executed([deployCard('c_t2'), deployCard('c_d1', { doc_type: 'D' })]),
    previewOf(body, over = {}) {
      previews += 1
      return {
        ok: true, doc_id: PLAN_DOC, mode: body.mode, cards: [], blockers: [], writes: true, no_change: false, executable: true,
        counts: {}, baseline: { wp_revision_no: body.wp_revision_no, plan_digest: `digest-${previews}`, draft_version: 40 + previews, base_revision_no: 1, remove_node_keys: [] },
        ...over,
      }
    },
    statusReads: () => apiFake.requests.filter((request) => request.method === 'GET' && request.path === DEPLOY_PATH).length,
    previewBodies: () => apiFake.requests.filter((request) => request.path === PREVIEW_PATH).map((request) => request.body as Record<string, unknown>),
    executeBodies: () => apiFake.requests.filter((request) => request.method === 'POST' && request.path === DEPLOY_PATH).map((request) => request.body as Record<string, unknown>),
    posts: () => apiFake.requests.filter((request) => request.method === 'POST'),
  }
  apiFake.on(STATUS_ROUTE, () => (server.status === null ? httpError(500, { ok: false, code: 'internal_error' }) : apiFake.ok(JSON.parse(JSON.stringify(server.status)))))
  apiFake.on(PREVIEW_ROUTE, (request) => server.preview(request.body))
  apiFake.on(EXECUTE_ROUTE, (request) => server.execute(request.body))
  return server
}

// A design card's 「Omit design instruction」 and pre-instruction mark are on its Design instruction row, which edits the same Step (same data-row).
const inRow = (rowId: string, id: string) => document.body.querySelector<HTMLElement>(`[data-row="${rowId}"] [data-test="${id}"]`)
export const omit = (rowId: string) => inRow(rowId, 'wp-edit-step-omit') as HTMLButtonElement | null
export const mark = (rowId: string) => inRow(rowId, 'wp-edit-step-instruction')
export const notice = () => q('wp-edit-notice')
export const sentStep = (payload: { body: Record<string, any> }, key: string) => payload.body.steps.find((step: any) => step.key === key)
