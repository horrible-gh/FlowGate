import { describe, expect, it } from 'vitest'
import {
  applyDefaults, applyQuantity, bodyOf, canMoveCardBy, draftOf, editBodyOf, moveCard, planQuantity, providerOptions, quantityBoxes, rowsOf,
  setStepNote, setStepProvider, stepPlace, toWorkPlanEditView, totalsOf, unassignedSteps,
} from '@/features/workPlanWindow/workPlanEditModel'
import { STARTED, baseSteps, draft, keys, pairs, providerName } from '@testkit/seed/features/workPlanWindow/modelDraft'
import { PLAN_DOC, planBody, planReadAnswer } from '@testkit/seed/features/workPlanWindow/workPlanWindowData'

// The rules of the work plan edit model, checked against what the server's save takes: the body goes back whole, a
// quantity change edits that type's cards in place and renumbers them, started cards stay pinned, and [apply to all]
// copies only the default AI and note.

describe('read view', () => {
  it('reads lock, limits, choices, registered AIs and started cards; the body stays whole', () => {
    const view = toWorkPlanEditView(planReadAnswer())
    expect(view.docId).toBe(PLAN_DOC)
    expect(view.revisionNo).toBe(2)
    expect(view.editable).toBe(true)
    expect(view.editLockedReason).toBeNull()
    expect(view.noteMaxChars).toBe(200)
    expect(view.reviewCountChoices).toEqual([0, 1, 2, 3, -1])
    expect(view.registered?.map((provider) => provider.id)).toEqual(['aip_opus', 'aip_sonnet'])
    expect([...view.startedCardIds]).toEqual(['c_d1'])
    expect(view.body.x_origin_note).toEqual({ kept: true })
    expect(view.body.wp_version).toBe(2)
  })

  it('a locked answer keeps its reason; an answer without editable is editable (the server decides)', () => {
    const locked = toWorkPlanEditView(planReadAnswer({ editable: false, edit_locked_reason: 'final_approved' }))
    expect(locked.editable).toBe(false)
    expect(locked.editLockedReason).toBe('final_approved')
    const old = toWorkPlanEditView({ ...planReadAnswer(), editable: undefined })
    expect(old.editable).toBe(true)
    expect(toWorkPlanEditView({ body: {} }).reviewCountChoices).toEqual([0])
  })
})

describe('the body goes back whole', () => {
  it('an untouched draft sends the same body (every field and extension kept)', () => {
    expect(bodyOf(draft())).toEqual(editBodyOf(planBody()))
    expect(bodyOf(draft())).toEqual(planBody())
  })

  it('cards: a set is one card, a sheet one card; ids are the card ids', () => {
    const d = draft()
    expect(d.cards.map((card) => [card.id, card.steps.map((step) => step.key)])).toEqual([
      ['c_d1', ['D#1']],
      ['c_t1', ['T#1', 'TR#1']],
      ['c_t2', ['T#2', 'TR#2']],
      ['c_ts1', ['TS#1', 'TSR#1']],
    ])
    expect(rowsOf(d).map((item) => item.rowId)).toEqual([
      'c_d1|main', 'c_t1|main', 'c_t1|result', 'c_t2|main', 'c_t2|result', 'c_ts1|main', 'c_ts1|result',
    ])
  })

  it('totals and unassigned follow the draft', () => {
    const d = draft()
    expect(totalsOf(d)).toEqual({ designSheets: 1, workSets: 3, steps: 7 })
    // TR#2 has no AI; TSR#1 is the server's.
    expect(unassignedSteps(d)).toBe(2)
  })

  it('quantity boxes: the counted types in body order, then known types it does not count — DS / T2 not drawn', () => {
    const body = editBodyOf({ ...planBody(), counted_types: ['T', 'D'], quantities: { T: { unit: 'set', count: 2 }, D: { unit: 'sheet', count: 1 } } })
    expect(quantityBoxes(body).map((box) => `${box.type}:${box.count}`)).toEqual(['T:2', 'D:1', 'P:0', 'L:0', 'DB:0', 'N:0', 'TS:0'])
  })

  it('the place of a Step: n/total sheets, n sheet, n-th set', () => {
    const d = draft()
    expect(stepPlace(d.body, d.cards[0].steps[0])).toMatchObject({ key: 'sheet', n: 1 })
    expect(stepPlace(d.body, d.cards[2].steps[1])).toMatchObject({ key: 'set', n: 2 })
  })
})

describe('quantities', () => {
  it('growing appends a new card at the end: no card_id, no AI — never the default AI', () => {
    const d = applyQuantity(draft(), 'T', 3, STARTED)
    const body = bodyOf(d)
    expect(body.quantities.T).toEqual({ unit: 'set', count: 3 })
    expect(keys(d)).toEqual(['D#1', 'T#1', 'TR#1', 'T#2', 'TR#2', 'TS#1', 'TSR#1', 'T#3', 'TR#3'])
    const added = body.steps.slice(-2)
    expect(added.map((step) => [step.card_id ?? null, step.provider_id, step.pair_role, step.pair_key])).toEqual([
      [null, null, 'instruction', 'TR#3'],
      [null, null, 'result', 'T#3'],
    ])
    expect(body.defaults.provider_id).toBe('aip_opus')
    expect(unassignedSteps(d)).toBe(4)
  })

  it('a sheet type that was not counted joins counted_types and quantities', () => {
    const base = draftOf(editBodyOf({ ...planBody(), counted_types: ['D', 'T', 'TS'], quantities: { D: { unit: 'sheet', count: 1 }, T: { unit: 'set', count: 2 }, TS: { unit: 'set', count: 1 } } }))
    const d = applyQuantity(base, 'P', 2, STARTED)
    const body = bodyOf(d)
    expect(body.counted_types).toEqual(['D', 'T', 'TS', 'P'])
    expect(body.quantities.P).toEqual({ unit: 'sheet', count: 2 })
    expect(keys(d).slice(-2)).toEqual(['P#1', 'P#2'])
    expect(body.steps.slice(-2).every((step) => step.pair_role === 'single' && step.pair_key === null)).toBe(true)
  })

  it('a TS set builds its TSR result locked, as the server does', () => {
    const d = applyQuantity(draft(), 'TS', 2, STARTED)
    const last = bodyOf(d).steps.slice(-1)[0]
    expect(last).toMatchObject({ key: 'TSR#2', locked: true, locked_reason: 'server_assembled', origin: 'system' })
  })

  it('shrinking removes the last cards of the type; Steps with values ask first (count)', () => {
    expect(planQuantity(draft(), 'T', 1, STARTED)).toEqual({ status: 'ok', count: 1, valueSteps: 1 })
    expect(planQuantity(draft(), 'T', 0, STARTED)).toEqual({ status: 'ok', count: 0, valueSteps: 3 })
    const d = applyQuantity(draft(), 'T', 1, STARTED)
    expect(keys(d)).toEqual(['D#1', 'T#1', 'TR#1', 'TS#1', 'TSR#1'])
  })

  it('the removed card comes back with its id and values when raised again in the session', () => {
    const shrunk = applyQuantity(draft(), 'T', 0, STARTED)
    expect(keys(shrunk)).toEqual(['D#1', 'TS#1', 'TSR#1'])
    const back = applyQuantity(shrunk, 'T', 2, STARTED)
    expect(bodyOf(back)).toEqual(planBody())
  })

  it('a started card is never removed: a decrease that needs it is blocked', () => {
    expect(planQuantity(draft(), 'D', 0, STARTED).status).toBe('blocked_started')
    expect(applyQuantity(draft(), 'D', 0, STARTED)).toEqual(draft())
    expect(planQuantity(draft(), 'D', 0, new Set()).status).toBe('ok')
  })

  it('clamped to 0..20; the same count is unchanged', () => {
    expect(planQuantity(draft(), 'T', 2, STARTED).status).toBe('unchanged')
    expect(planQuantity(draft(), 'T', 99, STARTED).count).toBe(20)
    expect(planQuantity(draft(), 'N', -3, STARTED).status).toBe('unchanged')
  })
})

describe('card moves: started cards pinned', () => {
  it('moves a card and renumbers keys / ordinals / pair keys by order; card ids and values travel', () => {
    const result = moveCard(draft(), 2, 1, STARTED)
    expect(result.status).toBe('moved')
    if (result.status !== 'moved') return
    expect(pairs(result.draft)).toEqual(['D#1>-', 'T#1>TR#1', 'TR#1>T#1', 'T#2>TR#2', 'TR#2>T#2', 'TS#1>TSR#1', 'TSR#1>TS#1'])
    const steps = bodyOf(result.draft).steps
    expect(steps[1]).toMatchObject({ card_id: 'c_t2', provider_id: 'aip_old', ordinal: 1 })
    expect(steps[3]).toMatchObject({ card_id: 'c_t1', review_count: 1, pre_instruction_text: '사전 지시', ordinal: 2 })
  })

  it('a started card does not move and nothing goes in front of it', () => {
    expect(moveCard(draft(), 0, 2, STARTED).status).toBe('started')
    expect(moveCard(draft(), 1, 0, STARTED).status).toBe('before_started')
    expect(canMoveCardBy(draft(), 1, -1, STARTED)).toBe(false)
    expect(canMoveCardBy(draft(), 1, 1, STARTED)).toBe(true)
    expect(canMoveCardBy(draft(), 3, 1, STARTED)).toBe(false)
    expect(canMoveCardBy(draft(), 1, -1, new Set())).toBe(true)
  })
})

describe('per-Step values and defaults', () => {
  it('AI and note of one row only; a locked Step takes neither', () => {
    let d = setStepProvider(draft(), 'c_t1|main', 'aip_sonnet', 'Sonnet')
    d = setStepNote(d, 'c_t2|result', '보고')
    const steps = bodyOf(d).steps
    expect(steps[1]).toMatchObject({ provider_id: 'aip_sonnet', provider_display_name: 'Sonnet', origin: 'human' })
    expect(steps[4]).toMatchObject({ note: '보고' })
    expect(steps.filter((_, index) => index !== 1 && index !== 4)).toEqual(baseSteps().filter((_, index) => index !== 1 && index !== 4))
    const locked = setStepProvider(draft(), 'c_ts1|result', 'aip_opus', 'Opus')
    expect(locked).toEqual(draft())
  })

  it('[apply to all] copies the default AI and note onto every unlocked Step, review and pre-instruction stay', () => {
    const d = applyDefaults(draft(), providerName)
    const steps = bodyOf(d).steps
    for (const step of steps.filter((item) => !item.locked)) expect(step).toMatchObject({ provider_id: 'aip_opus', provider_display_name: 'Opus', note: '기본 메모', origin: 'human' })
    expect(steps[6]).toEqual(baseSteps()[6])
    expect(steps[1]).toMatchObject({ review_count: 1, reviewer_provider_id: 'aip_sonnet', pre_instruction_text: '사전 지시' })
  })

  it('AI options: unassigned first, the registered AIs, then a used AI no longer registered, marked', () => {
    const view = toWorkPlanEditView(planReadAnswer())
    const options = providerOptions(view, ['aip_old', 'aip_opus', null], '담당 미지정', (name) => `${name} (사용 불가)`)
    expect(options).toEqual([
      { value: '', label: '담당 미지정' },
      { value: 'aip_opus', label: 'Opus' },
      { value: 'aip_sonnet', label: 'Sonnet' },
      { value: 'aip_old', label: 'Old AI (사용 불가)' },
    ])
    const old = toWorkPlanEditView({ ...planReadAnswer(), registered_providers: undefined })
    expect(providerOptions(old, [], '-', (name) => name).map((option) => option.value)).toEqual(['', 'aip_old'])
  })
})
