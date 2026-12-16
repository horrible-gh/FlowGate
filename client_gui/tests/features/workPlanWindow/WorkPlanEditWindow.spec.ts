import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { emitAiProvidersChanged } from '@shared/aiProvidersChanged'
import { setWorkPlanEditWindowMinimized, workPlanEditWindowList, workPlanGroupOf } from '@/features/workPlanWindow'
import { pairedDesignBody } from '@/features/workPlanWindow/workPlanEditModel'
import { apiFake } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import {
  PLAN_DOC, PLAN_FLOW, WP_PATH, box, click, confirmButtons, mountWindows, open, pick, q, qa, resetWindows, row, servePlan, text, typeInto,
  type PlanServer,
} from '@testkit/seed/features/workPlanWindow/planEditHost'
import { planBody, planReadAnswer } from '@testkit/seed/features/workPlanWindow/workPlanWindowData'
import { settle } from '@testkit/time/settle'

// The work plan edit window (opened through the document windows): what it reads when it opens, how it behaves as a
// modeless window, how edits stay in its draft until the one [저장], and what a save may answer.
let server: PlanServer

beforeEach(async () => {
  resetWindows()
  server = servePlan()
  await mountWindows()
})

afterEach(resetWindows)

describe('work plan edit window AI list', () => {
  it('updates choices while keeping the unsaved note and base revision', async () => {
    await open()
    await typeInto(q('wp-edit-step-note', row('c_t2|result')!), 'unsaved note')
    server.answer = { ...server.answer, revision_no: 99, registered_providers: [{ id: 'new', name: 'New AI' }] }
    emitAiProvidersChanged()
    await settle(2)
    const select = q('wp-edit-step-provider', row('c_t2|main')!) as HTMLSelectElement
    expect([...select.options].map((option) => option.textContent)).toContain('New AI')
    expect((q('wp-edit-step-note', row('c_t2|result')!) as HTMLInputElement).value).toBe('unsaved note')
    expect(q('wp-edit-dirty')).not.toBeNull()
    await click(q('wp-edit-save'))
    expect(server.lastSave().base_revision_no).toBe(2)
    expect(server.lastSave().body.steps.find((step: any) => step.key === 'TR#2').note).toBe('unsaved note')
  })
})

describe('work plan edit window opening', () => {
  it('reads the plan once and the Flow’s AI run, and draws quantities, cards and rows', async () => {
    await open()
    expect(server.reads()).toHaveLength(1)
    expect(server.activeReads().map((request) => request.query)).toContainEqual({ group_id: PLAN_FLOW })
    expect(q('wp-edit-window')?.dataset.doc).toBe(PLAN_DOC)
    expect(text(q('wp-edit-heading'))).toContain('작업계획')
    // no totals and no r{n} in the title bar; revision 2 is the save's base (below).
    expect(q('wp-edit-revision')).toBeNull()
    expect(q('wp-edit-title-totals')).toBeNull()
    expect(box('T')?.dataset.count).toBe('2')
    expect(box('D')?.dataset.count).toBe('1')
    expect(qa('wp-edit-card').map((card) => card.dataset.card)).toEqual(['c_d1', 'c_t1', 'c_t2', 'c_ts1'])
    expect(qa('wp-edit-step').map((item) => item.dataset.step)).toEqual(['DSD#1', 'D#1', 'T#1', 'TR#1', 'T#2', 'TR#2', 'TS#1', 'TSR#1'])
    expect(text(q('wp-edit-step-type', row('c_t1|main')!))).toContain('지시서')
    expect(text(q('wp-edit-step-review-summary', row('c_t1|main')!))).toBe('1회 · Sonnet')
    expect(q('wp-edit-step-instruction', row('c_t1|main')!)).not.toBeNull()
    expect(text(q('wp-edit-step-server', row('c_ts1|result')!))).toBe('서버가 만듭니다')
    expect(text(q('wp-edit-unassigned'))).toBe('담당 AI 미지정 2개')
    expect((q('wp-edit-save') as HTMLButtonElement).disabled).toBe(true)
    expect(workPlanGroupOf(PLAN_DOC)).toBe(PLAN_FLOW)
  })

  it('keeps an AI that is no longer registered visible on the row that uses it, marked', async () => {
    await open()
    const select = q('wp-edit-step-provider', row('c_t2|main')!) as HTMLSelectElement
    expect(select.value).toBe('aip_old')
    expect([...select.options].map((option) => option.textContent)).toEqual(['담당 미지정', 'Opus', 'Sonnet', 'Old AI (사용 불가)'])
  })

  it('brings the same window back on a second open (one per document); minimize and close follow the registry', async () => {
    await open()
    setWorkPlanEditWindowMinimized(PLAN_DOC, true)
    await settle(2)
    expect(workPlanEditWindowList()[0].minimized).toBe(true)
    await open()
    expect(workPlanEditWindowList()).toHaveLength(1)
    expect(workPlanEditWindowList()[0].minimized).toBe(false)
    expect(server.reads()).toHaveLength(1)
    await click(q('wp-edit-close'))
    expect(workPlanEditWindowList()).toHaveLength(0)
    expect(q('wp-edit-window')).toBeNull()
  })
})

describe('work plan edit window as a modeless window', () => {
  it('has no backdrop; the titlebar minimizes (the registry hears it) and drags the window', async () => {
    await open()
    const panel = document.body.querySelector<HTMLElement>('.ui-modeless-panel')!
    expect(document.body.querySelector('.ui-modal-overlay')).toBeNull()
    const titlebar = panel.querySelector<HTMLElement>('.ui-modeless-titlebar')!
    const left = parseInt(panel.style.left, 10)
    titlebar.dispatchEvent(new MouseEvent('mousedown', { bubbles: true, clientX: 300, clientY: 120 }))
    document.dispatchEvent(new MouseEvent('mousemove', { bubbles: true, clientX: 340, clientY: 150 }))
    document.dispatchEvent(new MouseEvent('mouseup', { bubbles: true }))
    await settle(2)
    expect(parseInt(panel.style.left, 10)).toBe(left + 40)
    await click(panel.querySelector<HTMLElement>('[data-modeless-action="minimize"]'))
    expect(workPlanEditWindowList()[0].minimized).toBe(true)
    expect((panel.querySelector('.ui-modeless-body') as HTMLElement).style.display).toBe('none')
    await click(panel.querySelector<HTMLElement>('[data-modeless-action="restore"]'))
    expect(workPlanEditWindowList()[0].minimized).toBe(false)
  })

  it('closes with × of the titlebar like [Close] (asks first when dirty)', async () => {
    await open()
    await typeInto(q('wp-edit-step-note', row('c_d1|main')!), '변경')
    await click(document.body.querySelector<HTMLElement>('.ui-modeless-panel [data-modeless-action="close"]'))
    expect(text(document.body.querySelector('.ui-confirm-title'))).toBe('저장하지 않은 변경을 버리고 닫을까요?')
    await click(confirmButtons()[1])
    expect(workPlanEditWindowList()).toHaveLength(0)
  })
})

describe('work plan edit window editing and the one save', () => {
  it('makes the window dirty on a per-row AI and note and PUTs the whole body with base_revision_no on [Save]', async () => {
    const saved = vi.fn()
    await open({ saved })
    await pick(q('wp-edit-step-provider', row('c_t1|main')!), 'aip_sonnet')
    await typeInto(q('wp-edit-step-note', row('c_t2|result')!), '보고서 메모')
    expect(q('wp-edit-dirty')).not.toBeNull()
    expect(server.saves()).toEqual([])
    await click(q('wp-edit-save'))
    const puts = apiFake.requests.filter((request) => request.method === 'PUT')
    expect(puts).toHaveLength(1)
    expect(puts[0].path).toBe(WP_PATH)
    const payload = server.lastSave()
    expect(payload.base_revision_no).toBe(2)
    expect(payload.capability_warning_acks).toBeUndefined()
    const expected = planBody() as Record<string, any>
    expected.steps[1] = { ...expected.steps[1], provider_id: 'aip_sonnet', provider_display_name: 'Sonnet', origin: 'human' }
    expected.steps[4] = { ...expected.steps[4], note: '보고서 메모', origin: 'human' }
    expect(payload.body).toEqual(pairedDesignBody(expected as any))
    expect(q('wp-edit-dirty')).toBeNull()
    // no r{n} shown; the saved revision 3 reaches the opener and is the next save's base.
    expect(q('wp-edit-revision')).toBeNull()
    expect(saved).toHaveBeenCalledWith(3)
    expect(q('wp-edit-notice')?.dataset.key).toBe('saved_unassigned')
    await typeInto(q('wp-edit-step-note', row('c_d1|main')!), '두 번째 저장')
    await click(q('wp-edit-save'))
    expect(server.saves()).toHaveLength(2)
    expect(server.lastSave().base_revision_no).toBe(3)
  })

  it('gives a new card no AI even with a default AI set, and [Apply all] fills every unlocked Step', async () => {
    await open()
    await click(q('wp-edit-quantity-inc', box('T')!))
    expect(box('T')?.dataset.count).toBe('3')
    expect(qa('wp-edit-step').map((item) => item.dataset.step).slice(-2)).toEqual(['T#3', 'TR#3'])
    const added = qa('wp-edit-step').slice(-2)
    expect(added.map((item) => (q('wp-edit-step-provider', item) as HTMLSelectElement).value)).toEqual(['', ''])
    await click(q('wp-edit-save'))
    const sent = server.lastSave().body.steps.slice(-2)
    expect(sent.map((step: any) => [step.key, step.card_id ?? null, step.provider_id])).toEqual([['T#3', null, null], ['TR#3', null, null]])
    // the server named the new card: its rows follow the new id
    expect(qa('wp-edit-card').map((card) => card.dataset.card).slice(-1)).toEqual(['c_new_T#3'])

    await click(q('wp-edit-apply-defaults'))
    expect(q('wp-edit-notice')?.dataset.key).toBe('applied_defaults')
    await click(q('wp-edit-save'))
    const body = server.lastSave().body
    expect(body.steps.filter((step: any) => !step.locked).every((step: any) => step.provider_id === 'aip_opus' && step.note === '기본 메모')).toBe(true)
    expect(body.steps.find((step: any) => step.key === 'T#1')).toMatchObject({ review_count: 1, pre_instruction_text: '사전 지시' })
  })

  it('moves a card with ▲▼ and renumbers, while a started card cannot move and nothing goes before it', async () => {
    await open()
    const cardOf = (cardId: string) => document.body.querySelector(`[data-test="wp-edit-card"][data-card="${cardId}"]`)!
    const up = (cardId: string) => q('wp-edit-card-up', cardOf(cardId)) as HTMLButtonElement
    const down = (cardId: string) => q('wp-edit-card-down', cardOf(cardId)) as HTMLButtonElement
    expect(up('c_t1').disabled).toBe(true)
    expect(down('c_d1').disabled).toBe(true)
    expect(document.body.querySelector('[data-card="c_d1"]')?.getAttribute('data-started')).toBe('true')
    await click(down('c_t1'))
    expect(qa('wp-edit-card').map((card) => card.dataset.card)).toEqual(['c_d1', 'c_t2', 'c_t1', 'c_ts1'])
    expect(row('c_t1|main')?.dataset.step).toBe('T#2')
    expect(row('c_t2|main')?.dataset.step).toBe('T#1')
    await click(q('wp-edit-save'))
    expect(server.lastSave().body.steps.map((step: any) => `${step.card_id}:${step.key}`)).toEqual([
      'c_d1:DSD#1', 'c_d1:D#1', 'c_t2:T#1', 'c_t2:TR#1', 'c_t1:T#2', 'c_t1:TR#2', 'c_ts1:TS#1', 'c_ts1:TSR#1',
    ])
  })

  it('asks first when a quantity decrease removes Steps with values, and cancel keeps them', async () => {
    await open()
    await click(q('wp-edit-quantity-dec', box('T')!))
    expect(text(document.body.querySelector('.ui-confirm-title'))).toBe('값이 있는 단계 1개가 지워집니다')
    await click(confirmButtons()[0])
    expect(box('T')?.dataset.count).toBe('2')
    expect(q('wp-edit-dirty')).toBeNull()
    await click(q('wp-edit-quantity-dec', box('T')!))
    await click(confirmButtons()[1])
    expect(box('T')?.dataset.count).toBe('1')
    expect(row('c_t2|main')).toBeNull()
    // raised again in the session: the same card with its values
    await click(q('wp-edit-quantity-inc', box('T')!))
    expect((q('wp-edit-step-provider', row('c_t2|main')!) as HTMLSelectElement).value).toBe('aip_old')
  })

  it('refuses with a note a decrease that would need a started card', async () => {
    await open()
    await click(q('wp-edit-quantity-dec', box('D')!))
    expect(q('wp-edit-notice')?.dataset.key).toBe('quantity_blocked_started')
    expect(box('D')?.dataset.count).toBe('1')
    expect(document.body.querySelector('.ui-confirm-title')).toBeNull()
  })
})

describe('work plan edit window save answers', () => {
  it('shows the 409 conflict banner, and reading again with edits asks first and then takes the server plan', async () => {
    server.failNextSave(httpError(409, { code: 'wp_revision_conflict', message: 'x', updated_by: 'kim', updated_at: '2026-10-19T08:00' }))
    await open()
    await typeInto(q('wp-edit-step-note', row('c_d1|main')!), '내 변경')
    await click(q('wp-edit-save'))
    expect(text(q('wp-edit-conflict'))).toContain('kim')
    expect(q('wp-edit-dirty')).not.toBeNull()
    server.answer = planReadAnswer({ revision_no: 5 })
    await click(q('wp-edit-conflict-reload'))
    expect(text(document.body.querySelector('.ui-confirm-title'))).toBe('저장하지 않은 변경을 버리고 다시 읽을까요?')
    await click(confirmButtons()[1])
    // no r{n} shown; the read revision 5 is the next save's base.
    expect(q('wp-edit-revision')).toBeNull()
    expect(q('wp-edit-dirty')).toBeNull()
    expect(q('wp-edit-conflict')).toBeNull()
    await typeInto(q('wp-edit-step-note', row('c_d1|main')!), '다시 읽은 뒤')
    await click(q('wp-edit-save'))
    expect(server.lastSave().base_revision_no).toBe(5)
  })

  it('shows 422 field errors on their rows (by identity) and on top', async () => {
    server.failNextSave(httpError(422, {
      code: 'validation_failed',
      message: 'invalid',
      errors: [
        { loc: 'steps[3].note', key: 'T#2', code: 'note_too_long', params: { max: 200 }, msg: 'too long' },
        { loc: 'quantities', key: null, code: 'unknown_server_code', params: {}, msg: '서버 메시지' },
      ],
    }))
    await open()
    await typeInto(q('wp-edit-step-note', row('c_t2|main')!), 'x'.repeat(10))
    await click(q('wp-edit-save'))
    expect(q('wp-edit-failure')?.dataset.kind).toBe('validation')
    expect(q('wp-edit-step-errors', row('c_t2|main')!)).not.toBeNull()
    expect(text(q('wp-edit-top-error'))).toBe('서버 메시지')
    expect(q('wp-edit-dirty')).not.toBeNull()
  })

  it('sends the same body with the findings acknowledged when a 422 capability warning is confirmed', async () => {
    server.failNextSave(httpError(422, {
      code: 'provider_capability_confirmation_required',
      findings: [{ step_key: 'T#1', step_type: 'T', provider_id: 'aip_sonnet', provider_name: 'Sonnet', missing_capabilities: ['source_write'] }],
    }))
    await open()
    await pick(q('wp-edit-step-provider', row('c_t1|main')!), 'aip_sonnet')
    await click(q('wp-edit-save'))
    expect(text(q('wp-edit-capability-item'))).toBe('작업 1 · 지시서 · Sonnet: source_write')
    // inputs wait while the confirmation is open
    expect((q('wp-edit-step-provider', row('c_t2|main')!) as HTMLSelectElement).disabled).toBe(true)
    const firstBody = server.lastSave().body
    await click(q('wp-edit-capability-confirm'))
    expect(server.saves()).toHaveLength(2)
    expect(server.lastSave().capability_warning_acks).toEqual(['T#1'])
    expect(server.lastSave().body).toEqual(firstBody)
    expect(q('wp-edit-capability')).toBeNull()
    expect(q('wp-edit-dirty')).toBeNull()
  })

  it('shows the failure line for 423 the AI run and 422 not editable, and the edits stay', async () => {
    server.failNextSave(httpError(423, { detail: { code: 'GROUP_AI_RUN_LOCKED' } }))
    await open()
    await typeInto(q('wp-edit-step-note', row('c_d1|main')!), 'a')
    await click(q('wp-edit-save'))
    expect(q('wp-edit-failure')?.dataset.kind).toBe('ai_running')
    server.failNextSave(httpError(422, { detail: 'Modification not allowed after final approval.' }))
    await click(q('wp-edit-save'))
    expect(q('wp-edit-failure')?.dataset.kind).toBe('not_editable')
    expect(text(q('wp-edit-failure'))).toContain('Modification not allowed after final approval.')
    expect(q('wp-edit-dirty')).not.toBeNull()
  })
})
