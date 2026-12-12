// Serves a work plan to the edit window opened through DocumentWindows and drives that window through its screen.
import type { VueWrapper } from '@vue/test-utils'
import { DocumentWindows, closeAllDocumentAiWindows } from '@/features/documentWindow'
import { closeAllWorkPlanEditWindows, openWorkPlanEditWindow, setWorkPlanStepEditHandler } from '@/features/workPlanWindow'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake, type RecordedRequest, type Reply } from '@testkit/network/apiFake'
import { PLAN_DOC, PLAN_FLOW, planReadAnswer } from '@testkit/seed/features/workPlanWindow/workPlanWindowData'
import { settle } from '@testkit/time/settle'

export const WP_PATH = `/api/v1/documents/${encodeURIComponent(PLAN_DOC)}/work-plan`
export const READ_ROUTE = 'GET /api/v1/documents/:doc/work-plan'
export const SAVE_ROUTE = 'PUT /api/v1/documents/:doc/work-plan'
export const ACTIVE_PATH = '/api/v1/ai-invoke/active'

export interface SavedPlan {
  base_revision_no: number
  body: Record<string, any>
  capability_warning_acks?: string[]
}

export interface PlanServer {
  /** The plan read answer; change it to change what the next read says. */
  answer: Record<string, unknown>
  /** The Flow's AI run as `GET /api/v1/ai-invoke/active` answers it. */
  active: Record<string, unknown>
  /** The status the run `run_x` reports. */
  runStatus: string
  /** When set, an accepted save becomes the plan the next read answers. */
  persist: boolean
  /** While set, the plan read answers this instead of the plan. */
  readReply: Reply | null
  /** The next save is answered with `reply`; the saves after it are accepted again. */
  failNextSave(reply: Reply): void
  /** The plan reads wait until the returned function is called, with the plan as it is now. */
  holdReads(): () => void
  reads(): RecordedRequest[]
  activeReads(): RecordedRequest[]
  saves(): SavedPlan[]
  lastSave(): SavedPlan
}

const clone = <T>(value: T): T => JSON.parse(JSON.stringify(value))

/** The server's save: the body as sent, new cards named, the revision bumped. */
export function savedAnswer(payload: { base_revision_no: number; body: Record<string, any> }, reviewStatus: unknown): Record<string, unknown> {
  const body = clone(payload.body)
  for (const step of body.steps) if (!step.card_id) step.card_id = `c_new_${step.pair_role === 'result' ? step.pair_key : step.key}`
  return { ok: true, doc_id: PLAN_DOC, revision_no: payload.base_revision_no + 1, title: '작업계획 (저장됨)', doc_review_status: reviewStatus, body, warnings: [] }
}

export const DEPLOY_STATUS_ROUTE = 'GET /api/v1/documents/:doc/work-plan/deploy'

/** The deploy status every plan read is followed by: a card plan on a Flow that can deploy, nothing deployed yet. */
export function serveDeployStatus(): void {
  apiFake.on(DEPLOY_STATUS_ROUTE, () => apiFake.ok({
    ok: true, doc_id: PLAN_DOC, flow_id: PLAN_FLOW, wp_node_key: 'gn_wp', ownership: 'graph', wp_revision_no: 2, deployable: true, reason: null,
    deployed_count: 0, target_count: 4, missing_count: 4, orphan_count: 0, mismatch_count: 0, cards: [], modes: { first: true, add: false, cleanup: false },
  }))
}

/** Register the plan read, the save, the deploy status and the Flow's AI run routes. */
export function servePlan(): PlanServer {
  const server: PlanServer = {
    answer: planReadAnswer(),
    active: { active: false },
    runStatus: 'running',
    persist: false,
    readReply: null,
    failNextSave(reply) {
      apiFake.on(SAVE_ROUTE, reply, saveReply)
    },
    holdReads() {
      const held = apiFake.hold()
      const snapshot = clone(server.answer)
      apiFake.on(READ_ROUTE, held.reply)
      return () => {
        apiFake.on(READ_ROUTE, readReply)
        held.release(apiFake.ok(snapshot))
      }
    },
    reads: () => apiFake.requests.filter((request) => request.method === 'GET' && request.path === WP_PATH),
    activeReads: () => apiFake.requests.filter((request) => request.path === ACTIVE_PATH),
    saves: () => apiFake.requests.filter((request) => request.method === 'PUT' && request.path === WP_PATH).map((request) => request.body as SavedPlan),
    lastSave: () => server.saves().at(-1)!,
  }
  const readReply = (): Reply => server.readReply ?? apiFake.ok(clone(server.answer))
  const saveReply = (request: RecordedRequest): Reply => {
    const saved = savedAnswer(request.body as SavedPlan, server.answer.doc_review_status)
    if (server.persist) server.answer = { ...server.answer, ...clone(saved) }
    return apiFake.ok(saved)
  }
  apiFake.on('GET /api/v1/ai-invoke/:run', () => apiFake.ok({ run_id: 'run_x', status: server.runStatus }))
  apiFake.on('GET /api/v1/ai-invoke/active', () => apiFake.ok(server.active))
  apiFake.on(READ_ROUTE, readReply)
  apiFake.on(SAVE_ROUTE, saveReply)
  serveDeployStatus()
  return server
}

/** Mount the host of the document windows (the work plan edit window opens inside it). */
export async function mountWindows(): Promise<VueWrapper> {
  return (await mountApp(DocumentWindows)).wrapper
}

/** Close every window of the registries and forget the Step window handler. */
export function resetWindows(): void {
  closeAllDocumentAiWindows()
  closeAllWorkPlanEditWindows()
  setWorkPlanStepEditHandler(null)
}

export async function open(extra: Partial<Parameters<typeof openWorkPlanEditWindow>[0]> = {}): Promise<void> {
  openWorkPlanEditWindow({ docId: PLAN_DOC, projectId: 'flowgate', title: '작업계획', ...extra })
  await settle(2)
}

export const q = (id: string, root: ParentNode = document.body) => root.querySelector<HTMLElement>(`[data-test="${id}"]`)
export const qa = (id: string, root: ParentNode = document.body) => [...root.querySelectorAll<HTMLElement>(`[data-test="${id}"]`)]
export const text = (node: Element | null | undefined) => node?.textContent?.replace(/\s+/g, ' ').trim() ?? null
export const row = (rowId: string) => document.body.querySelector<HTMLElement>(`[data-test="wp-edit-step"][data-row="${rowId}"]`)
export const box = (type: string) => document.body.querySelector<HTMLElement>(`[data-test="wp-edit-quantity"][data-type="${type}"]`)
export const card = (cardId: string) => document.body.querySelector<HTMLElement>(`[data-test="wp-edit-card"][data-card="${cardId}"]`)

export async function click(node: HTMLElement | null): Promise<void> {
  if (!node) throw new Error('nothing to click')
  node.dispatchEvent(new MouseEvent('click', { bubbles: true }))
  await settle(2)
}

export async function pick(select: HTMLElement | null, value: string): Promise<void> {
  if (!(select instanceof HTMLSelectElement)) throw new Error('no select')
  select.value = value
  select.dispatchEvent(new Event('change', { bubbles: true }))
  await settle(2)
}

export async function typeInto(input: HTMLElement | null, value: string): Promise<void> {
  if (!(input instanceof HTMLInputElement)) throw new Error('no input')
  input.value = value
  input.dispatchEvent(new Event('input', { bubbles: true }))
  await settle(2)
}

/** The buttons of the open confirmation dialog: [cancel, confirm]. */
export const confirmButtons = (): HTMLButtonElement[] => [...document.body.querySelectorAll<HTMLButtonElement>('.ui-confirm-actions button')]

/** Tell the window that the document changed elsewhere. */
export async function documentChanged(docId: string = PLAN_DOC): Promise<void> {
  window.dispatchEvent(new CustomEvent('fg:document_content_changed', { detail: { doc_id: docId } }))
  await settle(2)
}

export { PLAN_DOC, PLAN_FLOW }

export async function typeArea(area: HTMLElement | null, value: string): Promise<void> {
  if (!(area instanceof HTMLTextAreaElement)) throw new Error('no textarea')
  area.value = value
  area.dispatchEvent(new Event('input', { bubbles: true }))
  await settle(2)
}
