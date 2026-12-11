import { describe, expect, it } from 'vitest'
import { bodyOf, draftOf, editBodyOf, rowOf, setStepNote, stepHasInstruction, type WorkPlanDraft } from '@/features/workPlanWindow/workPlanEditModel'
import { readWorkPlanJson, workPlanJsonFileName, workPlanJsonText } from '@/features/workPlanWindow/workPlanJson'
import { PLAN_DOC, hiddenPlanBody, hiddenSteps, planBody } from '@testkit/seed/features/workPlanWindow/workPlanWindowData'

// The plan as JSON, on the client only: the export is the body the save sends, reading it back gives the same body, and a
// JSON the client can tell is wrong is refused with why while the draft stays as it was.
const draftFrom = (body: Record<string, unknown> = hiddenPlanBody()): WorkPlanDraft => draftOf(editBodyOf(body))
const NONE: ReadonlySet<string> = new Set()
/** The fixture's started card (the read answer's step_execution_status). */
const STARTED: ReadonlySet<string> = new Set(['c_d1'])

/** hiddenPlanBody as JSON, changed by `change`. Steps in order: DS#1 D#1 T step 1 TR#1 T2#1 TR2#1 T step 2 TR#2 TS#1 TSR#1. */
function json(change?: (body: Record<string, any>) => void): string {
  const body = hiddenPlanBody() as Record<string, any>
  change?.(body)
  return JSON.stringify(body)
}

function codes(text: string, current: WorkPlanDraft = draftFrom(), started: ReadonlySet<string> = NONE): string[] {
  const read = readWorkPlanJson(text, current, started)
  return read.ok ? [] : read.issues.map((issue) => issue.code)
}

describe('work plan JSON', () => {
  it('exports the body the save sends — wp_version, DS / T2, quantities, counted_types, x_* — and reads it back the same', () => {
    const draft = draftFrom()
    const text = workPlanJsonText(draft)
    expect(text.endsWith('}\n')).toBe(true)
    const out = JSON.parse(text)
    expect(out).toEqual(bodyOf(draft))
    expect(out).toEqual(hiddenPlanBody())
    expect(out.wp_version).toBe(2)
    expect(out.counted_types).toEqual(['DS', 'D', 'P', 'L', 'DB', 'N', 'T', 'T2', 'TS'])
    expect(out.quantities.DS).toEqual({ unit: 'sheet', count: 1 })
    expect(out.quantities.T2).toEqual({ unit: 'set', count: 1 })
    expect(hiddenSteps(out)).toEqual(hiddenSteps(hiddenPlanBody()))
    expect(out.x_origin_note).toEqual({ kept: true })
    expect(out.steps[0].x_hidden).toEqual({ kept: true })

    const read = readWorkPlanJson(text, draft, STARTED)
    expect(read.ok).toBe(true)
    if (!read.ok) return
    expect(bodyOf(draftOf(read.body))).toEqual(out)
    const values = (steps: Array<Record<string, unknown>>) =>
      steps.map((step) => [step.key, step.review_count, step.reviewer_provider_id, step.pre_instruction_text, step.pre_instruction_attachment])
    expect(values(read.body.steps)).toEqual(values(hiddenPlanBody().steps as Array<Record<string, unknown>>))
  })

  it('follows the draft in the export (unsaved edits included), and a plan read into another keeps its hidden Steps', () => {
    const edited = setStepNote(draftFrom(), 'c_t2|main', '바꾼 메모')
    expect(JSON.parse(workPlanJsonText(edited)).steps[6].note).toBe('바꾼 메모')

    const read = readWorkPlanJson(workPlanJsonText(draftFrom()), draftFrom(planBody()), NONE)
    expect(read.ok).toBe(true)
    if (read.ok) expect(hiddenSteps(bodyOf(draftOf(read.body)))).toEqual(hiddenSteps(hiddenPlanBody()))
  })

  it.each([
    ['syntax', '{ "wp_version": 2,'],
    ['not_object', '[]'],
    ['not_object', '"plan"'],
    ['missing_field', json((b) => delete b.steps)],
    ['missing_field', json((b) => delete b.defaults)],
    ['field_type', json((b) => (b.quantities = []))],
    ['field_type', json((b) => (b.wp_version = '2'))],
    ['wp_version', json((b) => (b.wp_version = 3))],
    ['unknown_type', json((b) => { b.counted_types.push('X'); b.quantities.X = { unit: 'sheet', count: 0 } })],
    ['quantities_types', json((b) => delete b.quantities.P)],
    ['quantities_types', json((b) => b.counted_types.push('D'))],
    ['quantity', json((b) => (b.quantities.T.count = 21))],
    ['quantity', json((b) => (b.quantities.T.count = 1.5))],
    ['quantity', json((b) => (b.quantities.D.unit = 'set'))],
    ['step', json((b) => delete b.steps[1].key)],
    ['step', json((b) => (b.steps[2].pair_role = 'lead'))],
    ['step', json((b) => (b.steps[9].locked = false))],
    ['step', json((b) => (b.steps[7].key = 'T#2'))],
    ['field_type', json((b) => (b.provider_candidates = [null]))],
    // values the window reads as it draws a row (stepHasInstruction trims the pre-instruction)
    ['step_value', json((b) => (b.steps[2].pre_instruction_text = 123))],
    ['step_value', json((b) => (b.steps[2].pre_instruction_text = { text: '사전 지시' }))],
    ['step_value', json((b) => (b.steps[2].pre_instruction_attachment = 'brief.txt'))],
    ['step_value', json((b) => (b.steps[6].note = 5))],
    ['step_value', json((b) => (b.steps[2].review_count = '2'))],
    ['step_value', json((b) => (b.steps[1].provider_id = { id: 'aip_opus' }))],
    ['step_value', json((b) => (b.steps[1].locked = 'no'))],
    // card ids: the server's format, never a name the window gives a card itself, the same on a set's two Steps
    ['card_id', json((b) => (b.steps[1].card_id = 'retired:c_d1'))],
    ['card_id', json((b) => (b.steps[1].card_id = 'legacy:T#1'))],
    ['card_id', json((b) => (b.steps[1].card_id = 'tmp:1'))],
    ['card_id', json((b) => (b.steps[1].card_id = ''))],
    ['card_id', json((b) => (b.steps[1].card_id = 7))],
    ['card_id', json((b) => (b.steps[3].card_id = 'c_t9'))],
    ['card_id_duplicate', json((b) => { b.steps[6].card_id = 'c_t1'; b.steps[7].card_id = 'c_t1' })],
    ['pair', json((b) => b.steps.splice(3, 1))],
    ['pair', json((b) => (b.steps[3].pair_key = 'T#9'))],
    ['pair', json((b) => (b.steps[1].pair_role = 'instruction'))],
    ['step_count', json((b) => (b.quantities.T.count = 3))],
  ])('refuses %s', (code, text) => {
    expect(codes(text)).toContain(code)
  })

  it('names a type and a Step by place in a refusal, never by a Step key', () => {
    const read = readWorkPlanJson(json((b) => b.steps.splice(3, 1)), draftFrom(), NONE)
    expect(read.ok ? null : read.issues).toEqual([{ code: 'pair', n: 3 }])
    const count = readWorkPlanJson(json((b) => (b.quantities.T.count = 3)), draftFrom(), NONE)
    expect(count.ok ? null : count.issues).toEqual([{ code: 'step_count', type: 'T' }])
  })

  it('refuses a pre-instruction that is a number or an object before the draft, because the row could not be drawn', () => {
    const current = draftFrom()
    const before = JSON.stringify(bodyOf(current))
    for (const value of [123, { text: '사전 지시' }]) {
      const read = readWorkPlanJson(json((b) => (b.steps[2].pre_instruction_text = value)), current, NONE)
      expect(read.ok ? null : read.issues).toEqual([{ code: 'step_value', n: 3 }])
    }
    expect(JSON.stringify(bodyOf(current))).toBe(before)
    // what is taken can be drawn: every row's pre-instruction mark reads without throwing
    const taken = readWorkPlanJson(json((b) => (b.steps[2].pre_instruction_text = null)), current, NONE)
    expect(taken.ok).toBe(true)
    if (taken.ok) expect(() => draftOf(taken.body).cards.flatMap((card) => card.steps).map(stepHasInstruction)).not.toThrow()
  })

  it('refuses two cards sharing a card id because a row would edit another card, and still takes a body without card ids', () => {
    const current = draftFrom()
    const before = JSON.stringify(bodyOf(current))
    const shared = readWorkPlanJson(json((b) => { b.steps[6].card_id = 'c_t1'; b.steps[7].card_id = 'c_t1' }), current, NONE)
    expect(shared.ok ? null : shared.issues).toEqual([{ code: 'card_id_duplicate', n: 7 }])
    const pair = readWorkPlanJson(json((b) => (b.steps[3].card_id = 'c_t2')), current, NONE)
    expect(pair.ok ? null : pair.issues).toEqual([{ code: 'card_id', n: 4 }])
    expect(JSON.stringify(bodyOf(current))).toBe(before)

    // no card ids (a legacy body) or a new card without one: each card keeps a row name of its own
    for (const change of [
      (b: Record<string, any>) => { for (const step of b.steps) delete step.card_id },
      (b: Record<string, any>) => { b.steps[6].card_id = null; b.steps[7].card_id = null },
    ]) {
      const read = readWorkPlanJson(json(change), current, NONE)
      expect(read.ok).toBe(true)
      if (!read.ok) continue
      const draft = draftOf(read.body)
      const ids = draft.cards.map((card) => card.id)
      expect(new Set(ids).size).toBe(ids.length)
      const edited = setStepNote(draft, `${draft.cards[4].id}|main`, '두 번째 작업')
      expect(rowOf(edited, `${draft.cards[2].id}|main`)?.step.note).toBeNull()
      expect(rowOf(edited, `${draft.cards[4].id}|main`)?.step.note).toBe('두 번째 작업')
    }
  })

  it('keeps the started cards as they are and in their order, while cards after them may move', () => {
    // put before the started card
    const moved = json((b) => {
      const [ds, d1, ...rest] = b.steps
      b.steps = [ds, rest[0], rest[1], d1, ...rest.slice(2)]
    })
    expect(codes(moved, draftFrom(), STARTED)).toEqual(['started'])
    // the started D#1 removed
    const removed = json((b) => {
      b.quantities.D.count = 0
      b.steps.splice(1, 1)
    })
    expect(codes(removed, draftFrom(), STARTED)).toEqual(['started'])
    // the started card's id on another type
    const retyped = json((b) => {
      b.quantities.D.count = 0
      b.quantities.P.count = 1
      Object.assign(b.steps[1], { key: 'P#1', type: 'P' })
    })
    expect(codes(retyped, draftFrom(), STARTED)).toEqual(['started'])
    // nothing started: the same moves are the server's to check
    expect(codes(moved, draftFrom(), NONE)).toEqual([])
    // the test set moved before the second work set — after the started cards — is taken
    const after = json((b) => {
      const ts = b.steps.splice(8, 2)
      b.steps.splice(2, 0, ...ts)
    })
    expect(codes(after, draftFrom(), STARTED)).toEqual([])
  })

  it('names the export file after the document', () => {
    expect(workPlanJsonFileName(PLAN_DOC)).toBe('flowgate.v02.0072.0006-WP.json')
    expect(workPlanJsonFileName('a/b c')).toBe('a_b_c.json')
    expect(workPlanJsonFileName('')).toBe('work-plan.json')
  })
})
