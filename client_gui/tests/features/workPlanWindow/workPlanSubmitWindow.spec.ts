import { reactive } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { WorkPlanRunCard } from '@/features/workPlanWindow/workPlanEditModel'
import { apiFake } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import { serveDeploy } from '@testkit/seed/features/workPlanWindow/omitDeployHost'
import {
  PLAN_DOC, PLAN_FLOW, card, click, mountWindows, open, q, resetWindows, row, servePlan, typeInto, type PlanServer,
} from '@testkit/seed/features/workPlanWindow/planEditHost'
import { planReadAnswer } from '@testkit/seed/features/workPlanWindow/workPlanWindowData'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

// The work plan window of a WP card a person writes while its Flow runs, opened the way the card's 「작업계획」 line opens it
// (the Flow's verdict as `external`, the card as `card`, the Flow told through `submitted`): the person edits, saves and
// [Submit]s it; the card's own running execution locks it, the Flow's AI run on another document does not; a rejected plan's
// [Submit] is mark_revised; an ownership conflict locks it; a plan whose card is not waiting on it stays read only.
const SUBMIT_ROUTE = 'POST /api/v1/flows/:flow/nodes/:node/slots/:slot/document'
const REVISED_ROUTE = 'POST /api/v1/documents/:doc/review_transitions/mark_revised'
const SUBMIT_PATH = `/api/v1/flows/${encodeURIComponent(PLAN_FLOW)}/nodes/gn_wp/slots/plan/document`
const REVISED_PATH = `/api/v1/documents/${encodeURIComponent(PLAN_DOC)}/review_transitions/mark_revised`
const SUBMITTED = { flow_id: PLAN_FLOW, node_key: 'gn_wp', slot: 'plan', doc_type: 'WP', doc_id: PLAN_DOC, bound_as_result: true, line: null }

let plan: PlanServer
let runCard: WorkPlanRunCard
let submitted = vi.fn()

beforeEach(async () => {
  resetWindows()
  plan = servePlan()
  serveDeploy()
  plan.persist = true
  plan.answer = planReadAnswer({ status: 'draft', doc_review_status: null })
  runCard = reactive<WorkPlanRunCard>({ flowId: PLAN_FLOW, nodeKey: 'gn_wp', status: 'open', resultDocId: null, runningExecutionCount: 0, lineDocId: PLAN_DOC, conflict: false })
  submitted = vi.fn()
  apiFake.on(SUBMIT_ROUTE, () => {
    plan.answer = { ...plan.answer, status: 'open', doc_review_status: 'pending_review' }
    return apiFake.ok(SUBMITTED)
  })
  apiFake.on(REVISED_ROUTE, () => {
    plan.answer = { ...plan.answer, doc_review_status: 'pending_review' }
    return apiFake.ok({ document: { doc_id: PLAN_DOC, type_code: 'WP', doc_review_status: 'pending_review' } })
  })
  await mountWindows()
})

afterEach(resetWindows)

const disabled = (node: HTMLElement | null) => (node as HTMLButtonElement | HTMLInputElement).disabled
const note = () => q('wp-edit-step-note', row('c_t2|main')!)
const posts = () => apiFake.requests.filter((request) => request.method === 'POST').map((request) => [request.path, request.body])
/** The card line's opener: the revision view of a running Flow (read only) and the card reader. */
const openFromCard = () => open({ external: () => 'read_only', card: () => runCard, submitted })

describe('a person’s WP while its Flow runs', () => {
  it('revision view of a running Flow, the card open: edit → [Save] → automatic registration (the card line write, no body) → the Flow is read again', async () => {
    await openFromCard()
    // Not 'read_only' / 'run_locked' any more.
    expect(q('wp-edit-lock')).toBeNull()
    expect(disabled(note())).toBe(false)
    expect(q('wp-edit-submit')).toBeNull()
    await typeInto(note(), '사람이 쓴 작업계획')
    await click(q('wp-edit-save'))
    expect(plan.saves()).toHaveLength(1)
    expect(posts()).toEqual([[SUBMIT_PATH, { content: null }]])
    expect(q('wp-edit-notice')!.dataset.key).toBe('submitted')
    expect(submitted).toHaveBeenCalled()
  })

  it('the card’s own running execution (its review) locks it; the Flow’s AI run on another document does not', async () => {
    plan.active = { active: true, run_id: 'air_other', status: 'running', doc_ref: `${PLAN_FLOW}.0009-T` }
    await openFromCard()
    expect(q('wp-edit-lock')).toBeNull()
    expect(disabled(note())).toBe(false)
    runCard.runningExecutionCount = 1
    await settle(2)
    expect(q('wp-edit-lock')!.dataset.reason).toBe('ai_running')
    expect(disabled(note())).toBe(true)
    expect(disabled(q('wp-edit-save'))).toBe(true)
    await click(q('wp-edit-save'))
    expect(posts()).toEqual([])
  })

  it('a plan whose card waits on nothing (no node run, or done) stays read only in the revision view, with no [Submit]', async () => {
    runCard.status = null
    await openFromCard()
    expect(q('wp-edit-lock')!.dataset.reason).toBe('read_only')
    expect(q('wp-edit-submit')).toBeNull()
    runCard.status = 'done'
    runCard.resultDocId = PLAN_DOC
    await settle(2)
    expect(q('wp-edit-lock')!.dataset.reason).toBe('read_only')
    expect(q('wp-edit-submit')).toBeNull()
  })

  it('an ownership conflict locks the card’s plan too', async () => {
    runCard.conflict = true
    await openFromCard()
    expect(q('wp-edit-lock')!.dataset.reason).toBe('read_only')
    expect(disabled(q('wp-edit-save'))).toBe(true)
  })

  it('a rejected plan of a card in review: edit → [Save] → automatic registration is mark_revised', async () => {
    plan.answer = planReadAnswer({ status: 'open', doc_review_status: 'rejected' })
    runCard.status = 'review'
    runCard.resultDocId = PLAN_DOC
    await openFromCard()
    expect(q('wp-edit-lock')).toBeNull()
    expect(q('wp-edit-submit')).toBeNull()
    await typeInto(note(), '반려 뒤 고침')
    await click(q('wp-edit-save'))
    expect(posts()).toEqual([[REVISED_PATH, {}]])
    expect(q('wp-edit-notice')!.dataset.key).toBe('submitted')
  })

  it('a refused [Submit] says why (Work 0sets: 422 empty_body) and the plan stays editable', async () => {
    apiFake.on(SUBMIT_ROUTE, httpError(422, { ok: false, error: { code: 'invalid_request', message: 'x', params: { errors: [{ field: 'content', reason: 'empty_body' }] } } }))
    await openFromCard()
    await click(q('wp-edit-save'))
    const shown = q('wp-edit-notice')!
    expect(shown.dataset.key).toBe('submit_failed')
    expect(shown.textContent).toContain('작업이 0세트인 작업계획은 제출할 수 없습니다.')
    expect(disabled(note())).toBe(false)
  })

  it('instruction omission remains locked for a started card, while an unstarted card in an editable plan can configure it', async () => {
    plan.answer = planReadAnswer({ status: 'draft', doc_review_status: null, step_execution_status: [{ card_id: 'c_t1', step_key: 'T#1', started: true }] })
    await openFromCard()
    expect(disabled(note())).toBe(false)
    expect(disabled(q('wp-edit-instruction-mode', card('c_t1')!))).toBe(true)
    expect(disabled(q('wp-edit-instruction-mode', card('c_t2')!))).toBe(false)
  })

  it('failed PUT never registers a result and keeps the edits', async () => {
    plan.failNextSave(httpError(409, { detail: 'conflict' }))
    await openFromCard()
    await typeInto(note(), 'keep this edit')
    await click(q('wp-edit-save'))
    expect(posts()).toEqual([])
    expect((note() as HTMLInputElement).value).toBe('keep this edit')
  })

  it('registration failure retries through Save without writing the saved body twice', async () => {
    const clock = fakeClock()
    apiFake.on('GET /auth/connection-check', apiFake.ok({ ok: true }))
    apiFake.on(SUBMIT_ROUTE, httpError(503, {}), () => apiFake.ok(SUBMITTED))
    await openFromCard()
    await typeInto(note(), 'retry saved plan')
    await click(q('wp-edit-save'))
    expect(q('wp-edit-notice')!.dataset.key).toBe('submit_failed')
    expect(disabled(q('wp-edit-save'))).toBe(false)
    await click(q('wp-edit-save'))
    expect(plan.saves()).toHaveLength(1)
    expect(posts()).toEqual([[SUBMIT_PATH, { content: null }], [SUBMIT_PATH, { content: null }]])
    expect(disabled(q('wp-edit-save'))).toBe(true)
    await clock.advance(5000)
    await settle(6)
  })

  it('locks Save during automatic registration and ignores repeated clicks', async () => {
    const held = apiFake.hold()
    apiFake.on(SUBMIT_ROUTE, held.reply)
    await openFromCard()
    await typeInto(note(), 'only once')
    await click(q('wp-edit-save'))
    expect(disabled(q('wp-edit-save'))).toBe(true)
    expect(disabled(note())).toBe(true)
    await click(q('wp-edit-save'))
    expect(plan.saves()).toHaveLength(1)
    expect(posts()).toHaveLength(1)
    held.release(apiFake.ok(SUBMITTED))
    await settle(2)
    expect(q('wp-edit-notice')!.dataset.key).toBe('submitted')
  })

  it('ordinary editing keeps Save as a body update only', async () => {
    await open()
    await typeInto(note(), 'ordinary edit')
    await click(q('wp-edit-save'))
    expect(plan.saves()).toHaveLength(1)
    expect(posts()).toEqual([])
    expect(q('wp-edit-submit')).toBeNull()
  })
})
