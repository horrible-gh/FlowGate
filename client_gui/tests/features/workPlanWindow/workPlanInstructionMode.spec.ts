import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { closeAllWorkPlanEditWindows } from '@/features/workPlanWindow'
import { httpError } from '@testkit/network/httpErrors'
import { serveDeploy, type DeployServer } from '@testkit/seed/features/workPlanWindow/omitDeployHost'
import {
  box, card, click, mountWindows, open, q, resetWindows, row, servePlan, text, type PlanServer, type SavedPlan,
} from '@testkit/seed/features/workPlanWindow/planEditHost'
import { planBody, planReadAnswer } from '@testkit/seed/features/workPlanWindow/workPlanWindowData'
import { settle } from '@testkit/time/settle'

// The work plan edit window's reversible instruction configuration (omit / use), the preserved document data it must
// keep, and the design stages that own an instruction row of their own.
let plan: PlanServer
let deploy: DeployServer

beforeEach(async () => {
  resetWindows()
  plan = servePlan()
  deploy = serveDeploy()
  await mountWindows()
})

afterEach(resetWindows)

const stepOf = (payload: SavedPlan, key: string) => payload.body.steps.find((step: any) => step.key === key)
const mode = (id: string) => q('wp-edit-instruction-mode', card(id)!) as HTMLInputElement

async function toggle(id: string, on: boolean) {
  const input = mode(id)
  input.checked = on
  input.dispatchEvent(new Event('change', { bubbles: true }))
  await settle(2)
}

describe('ordinary instruction configuration', () => {
  it('ON/OFF is a saved reversible choice, preserving content, attachments, IDs and report settings', async () => {
    const original = planBody() as any
    plan.persist = true
    plan.answer = planReadAnswer({ body: original, step_execution_status: [] })
    await open()
    expect(mode('c_t1').checked).toBe(false)
    await toggle('c_t1', true)
    expect(row('c_t1|main')).toBeNull()
    expect(row('c_t1|result')).not.toBeNull()
    expect(text(q('wp-edit-step-totals'))).toContain('7')
    expect(plan.saves()).toEqual([])
    expect(deploy.posts()).toEqual([])
    await click(q('wp-edit-save'))
    const saved = plan.saves()[0].body.steps
    expect(saved.find((step: any) => step.key === 'T#1')).toEqual({ ...original.steps[1], instruction_mode: 'omit' })
    expect(saved.find((step: any) => step.key === 'TR#1')).toEqual(original.steps[2])
    resetWindows()
    await open()
    expect(mode('c_t1').checked).toBe(true)
    expect(row('c_t1|main')).toBeNull()
    await toggle('c_t1', false)
    expect(row('c_t1|main')).not.toBeNull()
    expect(q('wp-edit-step-instruction', row('c_t1|main')!)).not.toBeNull()
    await click(q('wp-edit-save'))
    expect(stepOf(plan.saves()[1], 'T#1')).toEqual({ ...original.steps[1], instruction_mode: 'use' })
    expect(deploy.posts()).toEqual([])
  })

  it('new unsaved cards can configure omission before their first save', async () => {
    await open()
    await click(q('wp-edit-quantity-inc', box('N')!))
    const added = [...document.querySelectorAll<HTMLElement>('[data-test="wp-edit-card"]')].at(-1)!
    await toggle(added.dataset.card!, true)
    expect(added.querySelectorAll('[data-test="wp-edit-step"]')).toHaveLength(1)
    await click(q('wp-edit-save'))
    const instruction = plan.saves()[0].body.steps.find((step: any) => step.type === 'N')
    expect(instruction.instruction_mode).toBe('omit')
    expect(instruction.pre_instruction_text).toBeNull()
  })

  it('started and read-only cards do not allow omission edits', async () => {
    plan.answer = planReadAnswer({ step_execution_status: [{ card_id: 'c_t1', step_key: 'T#1', started: true }] })
    await open()
    expect(mode('c_t1').disabled).toBe(true)
    await toggle('c_t1', true)
    expect(row('c_t1|main')).not.toBeNull()
    resetWindows()
    await open({ external: () => 'read_only' })
    expect(mode('c_t2').disabled).toBe(true)
  })

  it('a save the server refuses because the card started meanwhile names the card and keeps the edit', async () => {
    // The read said not started; the card ran in the Graph before the save (server: instruction_mode_started).
    plan.failNextSave(httpError(422, {
      code: 'wp_validation_failed', message: '저장할 수 없습니다.',
      errors: [{ loc: 'steps[2].instruction_mode', key: 'T#1', code: 'instruction_mode_started', params: { value: 'c_t1', field: 'steps[2].instruction_mode' }, msg: 'server text' }],
    }))
    await open()
    await toggle('c_t1', true)
    await click(q('wp-edit-save'))
    expect(plan.saves()).toHaveLength(1)
    // The omitted instruction row is not drawn, so its error is listed on top.
    const [shown] = [...document.querySelectorAll('[data-test="wp-edit-hidden-error"]')].map((node) => text(node))
    expect(shown).toContain('이미 실행을 시작한 카드(card_id c_t1)는 지시서 생략 설정을 바꿀 수 없습니다.')
    expect(mode('c_t1').checked).toBe(true)
    expect(deploy.posts()).toEqual([])
  })

  it('a design instruction is a separate row and opens its preserved pre-instruction in the DS editor', async () => {
    const body = planBody() as any
    body.steps[0].pre_instruction_text = '기존 설계지시'
    body.steps[0].pre_instruction_attachment = { original_filename: 'design.txt' }
    plan.answer = planReadAnswer({ body })
    await open()
    const design = card('c_d1')!
    expect(text(design)).toContain('설계 지시')
    expect(text(design)).toContain('설계서')
    await click(q('wp-edit-card-toggle', design))
    await click(q('wp-edit-step-edit', row('c_d1|main')!))
    expect(text(q('wp-step-heading'))).toContain('설계 지시')
    expect((q('wp-step-text') as HTMLTextAreaElement).value).toBe('기존 설계지시')
    expect(text(q('wp-step-file-name'))).toBe('design.txt')
    expect(plan.saves()).toEqual([])
  })
})

describe('card-owned instruction and design stages', () => {
  async function change(id: string, value: string, root: ParentNode = document.body) {
    const input = q(id, root) as HTMLInputElement
    input.value = value
    input.dispatchEvent(new Event(input.tagName === 'SELECT' ? 'change' : 'input', { bubbles: true }))
    await settle(2)
  }

  it.each(['D', 'P', 'L', 'DB'])('%s independently edits AI, review, note and both pencils, saves and reopens', async (type) => {
    const body = planBody() as any
    body.quantities = { ...body.quantities, D: { unit: 'sheet', count: 0 }, [type]: { unit: 'sheet', count: 1 } }
    if (!body.counted_types.includes(type)) body.counted_types.push(type)
    body.steps[0] = { ...body.steps[0], type, key: `${type}#1`, pre_instruction_text: 'legacy shared input', pre_instruction_attachment: { original_filename: 'design.txt' } }
    plan.persist = true
    plan.answer = planReadAnswer({ body, step_execution_status: [] })
    await open()
    await click(q('wp-edit-card-toggle', card('c_d1')!))
    const instruction = row('c_d1|main')!
    const design = row('c_d1|result')!
    expect(text(q('wp-edit-step-type', instruction))).toContain('설계 지시')
    expect(text(q('wp-edit-step-type', design))).toContain('설계서')
    for (const current of [instruction, design]) {
      for (const id of ['wp-edit-step-provider', 'wp-edit-step-review', 'wp-edit-step-note', 'wp-edit-step-edit']) expect(q(id, current)).not.toBeNull()
    }
    // The obsolete one-click approval/deploy shortcut is no longer drawn; both pencils remain.
    expect(q('wp-edit-step-omit', instruction)).toBeNull()
    expect(q('wp-edit-step-omit', design)).toBeNull()
    const provider = q('wp-edit-step-provider', instruction) as HTMLSelectElement
    const chosen = [...provider.options].find((option) => option.value && option.value !== provider.value)!.value
    await change('wp-edit-step-provider', chosen, instruction)
    await change('wp-edit-step-note', 'instruction note', instruction)
    await click(q('wp-edit-step-review', instruction))
    await change('wp-edit-review-count', '2')
    await change('wp-edit-review-ai', chosen)
    await click(q('wp-edit-review-done'))
    await click(q('wp-edit-step-edit', instruction))
    expect(text(q('wp-step-heading'))).toContain('설계 지시')
    await change('wp-step-text', 'independent instruction')
    await click(q('wp-step-save'))
    await click(q('wp-edit-step-edit', design))
    expect(text(q('wp-step-heading'))).toContain('설계서')
    expect((q('wp-step-text') as HTMLTextAreaElement).value).toBe('legacy shared input')
    expect(text(q('wp-step-file-name'))).toBe('design.txt')
    await change('wp-step-text', 'independent design editing text')
    await click(q('wp-step-save'))
    await toggle('c_d1', true)
    expect(row('c_d1|main')).toBeNull()
    expect(q('wp-edit-step-edit', row('c_d1|result')!)).not.toBeNull()
    await click(q('wp-edit-save'))
    const storedInstruction = stepOf(plan.saves()[0], `DS${type}#1`)
    const storedDesign = stepOf(plan.saves()[0], `${type}#1`)
    expect(storedInstruction).toMatchObject({
      pair_role: 'instruction', provider_id: chosen, review_count: 2, reviewer_provider_id: chosen, note: 'instruction note',
      pre_instruction_text: 'independent instruction', instruction_mode: 'omit', card_id: 'c_d1',
    })
    expect(storedDesign).toMatchObject({ ...body.steps[0], pair_role: 'result', pair_key: `DS${type}#1`, pre_instruction_text: 'independent design editing text', origin: 'human' })
    expect(storedDesign.instruction_mode).toBeUndefined()
    // Close the parent without clearing the registered Step window host.
    closeAllWorkPlanEditWindows()
    await open()
    expect(mode('c_d1').checked).toBe(true)
    await toggle('c_d1', false)
    await click(q('wp-edit-card-toggle', card('c_d1')!))
    expect((q('wp-edit-step-provider', row('c_d1|main')!) as HTMLSelectElement).value).toBe(chosen)
    expect(text(q('wp-edit-step-review', row('c_d1|main')!))).toContain('2')
    await click(q('wp-edit-step-edit', row('c_d1|result')!))
    expect((q('wp-step-text') as HTMLTextAreaElement).value).toBe('independent design editing text')
  })

  it('started design cards keep both stages and refuse omission edits', async () => {
    plan.answer = planReadAnswer({ step_execution_status: [{ card_id: 'c_d1', step_key: 'D#1', started: true }] })
    await open()
    expect(mode('c_d1').disabled).toBe(true)
    await toggle('c_d1', true)
    expect(row('c_d1|main')).not.toBeNull()
    expect(row('c_d1|result')).not.toBeNull()
  })
})
