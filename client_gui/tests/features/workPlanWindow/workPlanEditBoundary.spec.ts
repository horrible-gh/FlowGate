import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import {
  closeAllWorkPlanEditWindows, setWorkPlanStepEditHandler, workPlanEditWindowList,
  type WorkPlanStepEditSession, type WorkPlanStepEditTarget,
} from '@/features/workPlanWindow'
import { pairedDesignBody } from '@/features/workPlanWindow/workPlanEditModel'
import { httpError } from '@testkit/network/httpErrors'
import {
  PLAN_DOC, PLAN_FLOW, box, click, confirmButtons, documentChanged, mountWindows, open, q, qa, resetWindows, row, servePlan, text, typeInto,
  type PlanServer,
} from '@testkit/seed/features/workPlanWindow/planEditHost'
import { planBody, planReadAnswer } from '@testkit/seed/features/workPlanWindow/workPlanWindowData'
import { settle } from '@testkit/time/settle'

// The work plan edit window against what is around it: the locks that come from the server, the opener and the Flow's AI
// run, closing with edits, changes made elsewhere, an empty or unreadable plan, and the Step window it hands a row to.
let server: PlanServer

beforeEach(async () => {
  resetWindows()
  server = servePlan()
  await mountWindows()
})

afterEach(resetWindows)

describe('work plan edit window locks', () => {
  it('locks every control when the server’s verdict is final approval', async () => {
    server.answer = planReadAnswer({ editable: false, edit_locked_reason: 'final_approved' })
    await open()
    expect(q('wp-edit-lock')?.dataset.reason).toBe('final_approved')
    expect((q('wp-edit-quantity-inc', box('T')!) as HTMLButtonElement).disabled).toBe(true)
    expect((q('wp-edit-step-provider', row('c_t1|main')!) as HTMLSelectElement).disabled).toBe(true)
    expect((q('wp-edit-step-note', row('c_t1|main')!) as HTMLInputElement).disabled).toBe(true)
    expect((q('wp-edit-apply-defaults') as HTMLButtonElement).disabled).toBe(true)
    expect((q('wp-edit-card-down', document.body.querySelector('[data-card="c_t1"]')!) as HTMLButtonElement).disabled).toBe(true)
    await click(q('wp-edit-quantity-inc', box('T')!))
    expect(box('T')?.dataset.count).toBe('2')
    expect((q('wp-edit-save') as HTMLButtonElement).disabled).toBe(true)
  })

  it('locks on the opener’s read-only state and run lock, and on the Flow’s AI run', async () => {
    let external: 'read_only' | 'run_locked' | null = 'run_locked'
    await open({ external: () => external })
    expect(q('wp-edit-lock')?.dataset.reason).toBe('run_locked')
    closeAllWorkPlanEditWindows()
    await settle(2)
    external = null
    server.active = { active: true, run_id: 'run_x', status: 'running', doc_ref: PLAN_DOC }
    await open({ external: () => external })
    expect(q('wp-edit-lock')?.dataset.reason).toBe('ai_running')
    expect((q('wp-edit-step-provider', row('c_t1|main')!) as HTMLSelectElement).disabled).toBe(true)
  })
})

describe('work plan edit window closing and external changes', () => {
  it('asks first when closing with unsaved edits: keep editing, or discard and close', async () => {
    await open()
    await typeInto(q('wp-edit-step-note', row('c_d1|main')!), '변경')
    await click(q('wp-edit-close'))
    expect(text(document.body.querySelector('.ui-confirm-title'))).toBe('저장하지 않은 변경을 버리고 닫을까요?')
    await click(confirmButtons()[0])
    expect(workPlanEditWindowList()).toHaveLength(1)
    await click(q('wp-edit-close'))
    await click(confirmButtons()[1])
    expect(workPlanEditWindowList()).toHaveLength(0)
    expect(server.saves()).toEqual([])
  })

  it('takes a plan changed elsewhere when clean, and keeps the edits and says a newer revision exists when dirty', async () => {
    await open()
    server.answer = planReadAnswer({ revision_no: 3, body: { ...planBody(), defaults: { provider_id: null, note: '바뀜' } } })
    await documentChanged()
    // no r{n} shown; revision 3 is the base of the save below.
    expect(q('wp-edit-revision')).toBeNull()
    expect((q('wp-edit-default-note') as HTMLInputElement).value).toBe('바뀜')

    await typeInto(q('wp-edit-step-note', row('c_d1|main')!), '내 변경')
    server.answer = planReadAnswer({ revision_no: 4 })
    await documentChanged()
    expect(q('wp-edit-revision')).toBeNull()
    expect(text(q('wp-edit-external'))).toContain('r4')
    expect((q('wp-edit-step-note', row('c_d1|main')!) as HTMLInputElement).value).toBe('내 변경')
    await click(q('wp-edit-save'))
    expect(server.lastSave().base_revision_no).toBe(3)
  })

  it('ignores another document’s change', async () => {
    await open()
    await documentChanged(`${PLAN_FLOW}.0001-R`)
    expect(server.reads()).toHaveLength(1)
  })
})

describe('work plan edit window empty, unreadable and missing plans', () => {
  // no sentence for every quantity 0 — the task order section is its header only.
  it('shows no text for a plan with every quantity 0, and raising a quantity adds Steps', async () => {
    const empty = planBody() as Record<string, any>
    for (const quantity of Object.values(empty.quantities) as Array<{ count: number }>) quantity.count = 0
    empty.steps = []
    server.answer = planReadAnswer({ body: empty, step_execution_status: [] })
    await open()
    expect(q('wp-edit-empty')).toBeNull()
    expect(document.body.querySelector('.wpe-table')).toBeNull()
    expect(q('wp-edit-card')).toBeNull()
    expect(text(q('wp-edit-window'))).not.toContain('모든 수량이 0')
    await click(q('wp-edit-quantity-inc', box('N')!))
    expect(qa('wp-edit-step').map((item) => item.dataset.step)).toEqual(['N#1', 'NR#1'])
  })

  it('shows the stored text for 409 wp_unreadable and the missing line with [Read again] for 404', async () => {
    server.readReply = httpError(409, { code: 'wp_unreadable', raw: '{broken', revision_no: 3 })
    await open()
    expect(text(q('wp-edit-raw'))).toBe('{broken')
    closeAllWorkPlanEditWindows()
    await settle(2)
    server.readReply = httpError(404, { detail: 'Document not found' })
    await open()
    expect(q('wp-edit-error')?.dataset.kind).toBe('not_found')
    server.readReply = null
    await click(q('wp-edit-retry'))
    expect(qa('wp-edit-step')).toHaveLength(8)
  })
})

describe('work plan edit window Step window boundary', () => {
  it('disables ✎ with its reason without a Step handler, and never opens a drawer here', async () => {
    setWorkPlanStepEditHandler(null)
    await open()
    const pencil = q('wp-edit-step-edit', row('c_t1|main')!) as HTMLButtonElement
    expect(pencil.disabled).toBe(true)
    expect(pencil.title).toBe('단계 상세 편집 창은 아직 연결되지 않았습니다.')
    expect((q('wp-edit-step-edit', row('c_ts1|result')!) as HTMLButtonElement).title).toBe('서버가 만드는 단계는 편집할 수 없습니다.')
  })

  it('hands the row and a session to the Step handler: apply changes that row only and follows a new card’s id', async () => {
    const opened: Array<{ target: WorkPlanStepEditTarget; session: WorkPlanStepEditSession }> = []
    setWorkPlanStepEditHandler({ open: (target, session) => opened.push({ target, session }) })
    await open()
    await click(q('wp-edit-step-edit', row('c_t1|main')!))
    expect(document.body.querySelectorAll('.ui-modeless-panel')).toHaveLength(1)
    expect(opened).toHaveLength(1)
    const { target, session } = opened[0]
    expect(target).toEqual({ docId: PLAN_DOC, rowId: 'c_t1|main', stepKey: 'T#1', stepNo: 3, type: 'T', pairRole: 'instruction', cardType: 'T', cardUnit: 'set', cardOrdinal: 1 })
    // the session carries no review — the review is the main window's popover's
    expect(session.snapshot()).toEqual({ preInstructionText: '사전 지시', preInstructionAttachment: (planBody().steps as any[])[1].pre_instruction_attachment })
    expect('reviewCountChoices' in session).toBe(false)
    expect('reviewerOptions' in session).toBe(false)
    expect(session.apply({ preInstructionText: '바꾼 지시', preInstructionAttachment: null })).toBe('applied')
    await settle(2)
    expect(text(q('wp-edit-step-review-summary', row('c_t1|main')!))).toBe('1회 · Sonnet')
    expect(q('wp-edit-dirty')).not.toBeNull()
    expect(server.saves()).toEqual([])
    await click(q('wp-edit-save'))
    const sent = server.lastSave().body.steps
    expect(sent.find((step: any) => step.key === 'T#1')).toMatchObject({ review_count: 1, reviewer_provider_id: 'aip_sonnet', reviewer_provider_display_name: 'Sonnet', pre_instruction_text: '바꾼 지시', pre_instruction_attachment: null })
    expect(sent.filter((step: any) => step.key !== 'T#1')).toEqual(pairedDesignBody(planBody() as any).steps.filter((step: any) => step.key !== 'T#1'))

    // a new card's row: the session keeps working after the save names it
    await click(q('wp-edit-quantity-inc', box('N')!))
    const newRow = qa('wp-edit-step').find((item) => item.dataset.step === 'N#1')!
    await click(q('wp-edit-step-edit', newRow))
    const fresh = opened[1].session
    expect(opened[1].target.rowId.startsWith('tmp:')).toBe(true)
    await click(q('wp-edit-save'))
    expect(fresh.target()?.rowId).toBe('c_new_N#1|main')
    expect(fresh.apply({ preInstructionText: '새 카드 지시', preInstructionAttachment: null })).toBe('applied')
    expect(session.locked()).toBe(false)
    await click(q('wp-edit-close'))
    await click(confirmButtons()[1])
    expect(session.alive()).toBe(false)
    expect(session.apply({ preInstructionText: null, preInstructionAttachment: null })).toBe('gone')
  })

  it('tells the Step windows when the parent closes, and asks about their pending edits', async () => {
    const closed: string[] = []
    let pending = true
    setWorkPlanStepEditHandler({ open: () => {}, pending: () => pending, parentClosed: (docId) => closed.push(docId) })
    await open()
    await click(q('wp-edit-close'))
    expect(text(document.body.querySelector('.ui-confirm-message'))).toBe('단계 상세 편집 창에서 아직 반영하지 않은 내용도 함께 사라집니다.')
    pending = false
    await click(confirmButtons()[1])
    expect(closed).toEqual([PLAN_DOC])
  })
})
