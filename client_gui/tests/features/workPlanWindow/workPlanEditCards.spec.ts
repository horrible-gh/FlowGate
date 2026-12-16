import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { setWorkPlanStepEditHandler, type WorkPlanStepEditTarget } from '@/features/workPlanWindow'
import { httpError } from '@testkit/network/httpErrors'
import {
  card, click, mountWindows, open, q, qa, resetWindows, row, servePlan, text, typeInto, box,
  type PlanServer,
} from '@testkit/seed/features/workPlanWindow/planEditHost'
import { hiddenPlanBody, hiddenSteps, planReadAnswer } from '@testkit/seed/features/workPlanWindow/workPlanWindowData'

// The work plan edit window's cards: sections folded by default, the types it does not draw (DS / T2) that every save
// still keeps, and where the totals are shown.
let server: PlanServer

beforeEach(async () => {
  resetWindows()
  server = servePlan()
  await mountWindows()
})

afterEach(resetWindows)

describe('work plan edit window types it does not draw', () => {
  beforeEach(() => {
    server.answer = planReadAnswer({ body: hiddenPlanBody() })
  })

  it('draws no box, card, key or type name of DS / T2, and the summary counts what is drawn', async () => {
    await open()
    expect(box('DS')).toBeNull()
    expect(box('T2')).toBeNull()
    expect(qa('wp-edit-quantity').map((item) => item.dataset.type)).toEqual(['D', 'P', 'L', 'DB', 'N', 'T', 'TS'])
    expect(qa('wp-edit-card').map((item) => item.dataset.card)).toEqual(['c_d1', 'c_t1', 'c_t2', 'c_ts1'])
    expect(qa('wp-edit-step').map((item) => item.dataset.step)).toEqual(['DSD#1', 'D#1', 'T#1', 'TR#1', 'T#2', 'TR#2', 'TS#1', 'TSR#1'])
    expect(text(q('wp-edit-totals'))).toBe('설계 1장 · 업무 3세트')
    expect(text(q('wp-edit-unassigned'))).toBe('담당 AI 미지정 2개')
    expect(text(q('wp-edit-unassigned-hidden'))).toBe('표시하지 않는 단계 2개도 담당 AI가 없습니다')
    const shown = text(q('wp-edit-window')) ?? ''
    for (const hidden of ['DS#1', 'T2#1', 'TR2#1', '설계 지시서', '반영 지시서', '반영안']) expect(shown).not.toContain(hidden)
  })

  it('sends the DS / T2 Steps, quantities and counted_types as read after editing and moving the shown cards', async () => {
    await open()
    await typeInto(q('wp-edit-step-note', row('c_t1|main')!), '보이는 행')
    await click(q('wp-edit-card-up', card('c_t2')!))
    expect(qa('wp-edit-card').map((item) => item.dataset.card)).toEqual(['c_d1', 'c_t2', 'c_t1', 'c_ts1'])
    expect(card('c_t2')?.dataset.expanded).toBe('false')
    await click(q('wp-edit-save'))
    const sent = server.lastSave().body
    expect(sent.steps.map((step: any) => step.card_id)).toEqual(['c_ds1', 'c_d1', 'c_d1', 'c_t2', 'c_t2', 'c_t21', 'c_t21', 'c_t1', 'c_t1', 'c_ts1', 'c_ts1'])
    expect(hiddenSteps(sent)).toEqual(hiddenSteps(hiddenPlanBody()))
    expect(sent.quantities).toEqual(hiddenPlanBody().quantities)
    expect(sent.counted_types).toEqual(hiddenPlanBody().counted_types)
    expect(sent.x_origin_note).toEqual({ kept: true })
    expect(sent.steps.find((step: any) => step.card_id === 'c_t1' && step.pair_role === 'instruction')).toMatchObject({ key: 'T#2', note: '보이는 행' })
    expect(sent.steps.find((step: any) => step.card_id === 'c_t2' && step.pair_role === 'instruction')).toMatchObject({ key: 'T#1', provider_id: 'aip_old' })
  })

  it('does not name a hidden Step in a capability finding or a field error', async () => {
    server.failNextSave(httpError(422, {
      code: 'provider_capability_confirmation_required',
      findings: [{ step_key: 'TR2#1', step_type: 'TR2', provider_id: 'aip_sonnet', provider_name: 'Sonnet', missing_capabilities: ['source_write'] }],
    }))
    await open()
    await typeInto(q('wp-edit-step-note', row('c_d1|main')!), '변경')
    await click(q('wp-edit-save'))
    expect(text(q('wp-edit-capability-item'))).toBe('표시하지 않는 단계 · Sonnet: source_write')
    await click(q('wp-edit-capability-confirm'))
    expect(server.lastSave().capability_warning_acks).toEqual(['TR2#1'])

    server.failNextSave(httpError(422, {
      code: 'validation_failed',
      message: 'invalid',
      errors: [{ loc: 'steps[0].note', key: 'DS#1', code: 'unknown_server_code', params: {}, msg: '숨은 단계 오류' }],
    }))
    await typeInto(q('wp-edit-step-note', row('c_d1|main')!), '다시 변경')
    await click(q('wp-edit-save'))
    expect(q('wp-edit-failure')?.dataset.kind).toBe('validation')
    expect(text(q('wp-edit-hidden-error'))).toBe('표시하지 않는 단계 — 숨은 단계 오류')
    expect(q('wp-edit-top-error')).toBeNull()
    expect(text(q('wp-edit-window'))).not.toContain('DS#1')
  })
})

describe('work plan edit window card sections', () => {
  it('keeps edits attached to the correct card with compact document labels and preserves hidden data', async () => {
    server.answer = planReadAnswer({ body: hiddenPlanBody() })
    await open()
    expect(q('wp-edit-title-totals')).toBeNull()
    expect(text(q('wp-edit-step-totals'))).toBe('카드 4개 · 8단계')
    expect(qa('wp-edit-columns')[0]?.children).toHaveLength(5)
    // every card folded: card headers only, the column titles come with the first open card
    expect(qa('wp-edit-columns')[0]?.style.display).toBe('none')
    await click(q('wp-edit-card-toggle', card('c_t1')!))
    expect(qa('wp-edit-columns')[0]?.style.display).toBe('')
    await click(q('wp-edit-card-toggle', card('c_t2')!))
    await typeInto(q('wp-edit-step-note', row('c_t1|main')!), 'first instruction')
    await typeInto(q('wp-edit-step-note', row('c_t2|result')!), 'second report')
    await click(q('wp-edit-card-up', card('c_t2')!))
    await click(q('wp-edit-save'))
    const sent = server.lastSave().body
    expect(sent.steps.find((step: any) => step.card_id === 'c_t1' && step.pair_role === 'instruction').note).toBe('first instruction')
    expect(sent.steps.find((step: any) => step.card_id === 'c_t2' && step.pair_role === 'result').note).toBe('second report')
    expect(hiddenSteps(sent)).toEqual(hiddenSteps(hiddenPlanBody()))
    expect(sent.counted_types).toEqual(hiddenPlanBody().counted_types)
    expect(sent.quantities).toEqual(hiddenPlanBody().quantities)
  })

  it('folds every card by default and shows the card name, the Palette icon and compact document labels', async () => {
    await open()
    expect(qa('wp-edit-card').every((item) => item.dataset.expanded === 'false')).toBe(true)
    const t1 = card('c_t1')!
    expect(q('wp-edit-card-body', t1)?.style.display).toBe('none')
    expect(text(q('wp-edit-card-name', t1))).toBe('작업 1')
    expect(text(q('wp-edit-card-name', card('c_t2')!))).toBe('작업 2')
    expect(text(q('wp-edit-card-name', card('c_d1')!))).toBe('기본 설계 1')
    expect(text(q('wp-edit-card-name', card('c_ts1')!))).toBe('테스트 1')
    // one item per document; the space between items is the summary's CSS gap, not text
    expect(qa('wp-edit-card-doc', q('wp-edit-card-summary', t1)!).map(text)).toEqual(['지시서', '레포트'])
    expect(qa('wp-edit-card-doc', q('wp-edit-card-summary', card('c_ts1')!)!).map(text)).toEqual(['테스트 시나리오', '테스트 레포트'])
    expect(q('wp-edit-type-icon', q('wp-edit-card-header', t1)!)?.dataset.icon).toBe('pencil')
    expect(q('wp-edit-type-icon', q('wp-edit-card-header', card('c_d1')!)!)?.dataset.icon).toBe('monitor')
    expect(q('wp-edit-type-icon', box('N')!)?.dataset.icon).toBe('search')
    expect(q('wp-edit-type-icon', box('TS')!)?.dataset.icon).toBe('test')
    // the document rows have no move control of their own
    expect(q('wp-edit-card-up', q('wp-edit-card-body', t1)!)).toBeNull()
    expect(qa('wp-edit-card-up', t1)).toHaveLength(1)
  })

  it('unfolds and folds on a header click, never on ▲▼ or the grip, each card on its own', async () => {
    await open()
    const t1 = card('c_t1')!
    await click(q('wp-edit-card-toggle', t1))
    expect(t1.dataset.expanded).toBe('true')
    expect(q('wp-edit-card-toggle', t1)?.getAttribute('aria-expanded')).toBe('true')
    expect(q('wp-edit-card-body', t1)?.style.display).toBe('')
    expect(qa('wp-edit-card-doc', q('wp-edit-card-summary', t1)!).map(text)).toEqual(['지시서', '레포트'])
    expect(card('c_t2')?.dataset.expanded).toBe('false')
    await click(q('wp-edit-card-header', t1))
    expect(t1.dataset.expanded).toBe('false')
    await click(q('wp-edit-card-down', t1))
    expect(qa('wp-edit-card').map((item) => item.dataset.card)).toEqual(['c_d1', 'c_t2', 'c_t1', 'c_ts1'])
    expect(card('c_t1')?.dataset.expanded).toBe('false')
    await click(q('wp-edit-card-handle', card('c_t1')!))
    expect(card('c_t1')?.dataset.expanded).toBe('false')
    await click(q('wp-edit-card-toggle', card('c_ts1')!))
    expect(card('c_ts1')?.dataset.expanded).toBe('true')
    expect(text(q('wp-edit-card-name', card('c_t1')!))).toBe('작업 2')
  })

  it('folds and unfolds while the plan is locked', async () => {
    server.answer = planReadAnswer({ editable: false, edit_locked_reason: 'final_approved' })
    await open()
    expect(q('wp-edit-lock')?.dataset.reason).toBe('final_approved')
    await click(q('wp-edit-card-toggle', card('c_t1')!))
    expect(card('c_t1')?.dataset.expanded).toBe('true')
    expect((q('wp-edit-step-provider', row('c_t1|main')!) as HTMLSelectElement).disabled).toBe(true)
    await click(q('wp-edit-card-toggle', card('c_t1')!))
    expect(card('c_t1')?.dataset.expanded).toBe('false')
  })

  it('counts the shown rows in the Step window’s target and names the card, not the hidden DS before it', async () => {
    const opened: WorkPlanStepEditTarget[] = []
    setWorkPlanStepEditHandler({ open: (target) => opened.push(target) })
    await open()
    await click(q('wp-edit-step-edit', row('c_t1|result')!))
    expect(opened[0]).toMatchObject({ rowId: 'c_t1|result', stepNo: 4, type: 'TR', cardType: 'T', cardUnit: 'set', cardOrdinal: 1 })
  })

  it('opens the card of a save’s field error and marks its header', async () => {
    server.failNextSave(httpError(422, {
      code: 'validation_failed',
      message: 'invalid',
      errors: [{ loc: 'steps[3].note', key: 'T#2', code: 'note_too_long', params: { max: 200 }, msg: 'too long' }],
    }))
    await open()
    await typeInto(q('wp-edit-step-note', row('c_t2|main')!), 'x')
    await click(q('wp-edit-save'))
    expect(card('c_t2')?.dataset.expanded).toBe('true')
    expect(q('wp-edit-card-error', card('c_t2')!)).not.toBeNull()
    expect(card('c_t1')?.dataset.expanded).toBe('false')
    expect(q('wp-edit-card-error', card('c_t1')!)).toBeNull()
  })
})

describe('work plan edit window totals', () => {
  it('shows the totals in one place with no r{n}, while the revision still drives the save', async () => {
    const saved = vi.fn()
    await open({ saved })
    expect(qa('wp-edit-step-totals')).toHaveLength(1)
    expect(q('wp-edit-title-totals')).toBeNull()
    expect(q('wp-edit-revision')).toBeNull()
    expect(text(q('wp-edit-heading'))).not.toMatch(/\br\d+\b/)
    await typeInto(q('wp-edit-step-note', row('c_d1|main')!), '한 번')
    await click(q('wp-edit-save'))
    expect(server.lastSave().base_revision_no).toBe(2)
    expect(saved).toHaveBeenCalledWith(3)
    expect(text(q('wp-edit-heading'))).not.toMatch(/\br\d+\b/)
  })
})
