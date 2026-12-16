import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { workPlanStepDirty, workPlanStepWindowList } from '@/features/workPlanWindow/workPlanStepEditWindows'
import {
  child, confirm, fill, inputValue, mountEditWindows, openStep, pencil, refresh, serveSteps, win, type StepServer,
} from '@testkit/seed/features/workPlanWindow/stepWindowHost'
import { click, pick, q, resetWindows, row } from '@testkit/seed/features/workPlanWindow/planEditHost'
import { settle } from '@testkit/time/settle'

// The review popover of the work plan edit window next to its Step windows: the review is the plan's, never the Step window's.
let server: StepServer

beforeEach(async () => {
  resetWindows()
  server = serveSteps()
  await mountEditWindows()
})

afterEach(resetWindows)

const stepOf = (key: string) => server.saved().steps.find((step: any) => step.key === key)
const popover = () => q('wp-edit-review-popover')

async function review(id: string, count: string, reviewer?: string) {
  await click(q('wp-edit-step-review', row(id)!))
  await pick(q('wp-edit-review-count', popover()!), count)
  if (reviewer !== undefined) await pick(q('wp-edit-review-ai', popover()!), reviewer)
  await click(q('wp-edit-review-done', popover()!))
}

describe('the review popover and the Step window', () => {
  it('a reviewer picked in the review popover stays visible, marked, once it leaves the registered providers', async () => {
    await openStep(server)
    await click(q('wp-edit-step-review', row('c_t1|main')!))
    await pick(q('wp-edit-review-ai', popover()!), 'aip_opus')
    server.answer = { ...server.answer, registered_providers: [] }
    await refresh()
    const picker = q('wp-edit-review-ai', popover()!)
    expect(inputValue(picker)).toBe('aip_opus')
    expect(picker!.textContent).toContain('aip_opus (사용 불가)')
  })

  it('a review set while the Step window is dirty survives its save: no conflict, the review is not written back', async () => {
    await openStep(server)
    await fill(q('wp-step-text', child()), 'child text')
    await review('c_t1|main', '3', 'aip_opus')
    expect(popover()).toBeNull()
    expect(win().draft).toEqual({ preInstructionText: 'child text', preInstructionAttachment: win().baseline.preInstructionAttachment })
    await click(q('wp-step-save', child()))
    expect(workPlanStepWindowList()).toHaveLength(0)
    await click(q('wp-edit-save'))
    expect(server.saves()).toHaveLength(1)
    expect(stepOf('T#1')).toMatchObject({ key: 'T#1', review_count: 3, reviewer_provider_id: 'aip_opus', reviewer_provider_display_name: 'Opus', pre_instruction_text: 'child text' })
  })

  it('cancelling the Step window keeps the popover review and drops only the child text', async () => {
    await openStep(server)
    await fill(q('wp-step-text', child()), 'discard me')
    await review('c_t1|main', '0')
    await click(q('wp-step-cancel', child()))
    await confirm()
    expect(workPlanStepWindowList()).toHaveLength(0)
    expect(q('wp-edit-step-review-summary', row('c_t1|main')!)!.textContent).toBe('검수 없음')
    await click(q('wp-edit-save'))
    expect(stepOf('T#1')).toMatchObject({ review_count: 0, reviewer_provider_id: null, reviewer_provider_display_name: null, pre_instruction_text: '사전 지시' })
  })

  it('a clean Step window stays clean when the review changes; saving it applies nothing and the review stays', async () => {
    await openStep(server, 'c_t2|main')
    await review('c_t2|main', '2', 'aip_sonnet')
    expect(workPlanStepDirty(win())).toBe(false)
    await click(q('wp-step-save', child()))
    expect(win()).toBeUndefined()
    await pencil('c_t2|main')
    expect(win().draft.preInstructionText).toBeNull()
    await click(q('wp-step-cancel', child()))
    await click(q('wp-edit-save'))
    expect(stepOf('T#2')).toMatchObject({ key: 'T#2', review_count: 2, reviewer_provider_id: 'aip_sonnet', pre_instruction_text: null })
  })

  it('Esc in the Step window stays the Step window’s: it asks about its unsaved text, the popover behind takes neither the key nor the focus', async () => {
    await openStep(server)
    await fill(q('wp-step-text', child()), 'child text')
    const reviewButton = q('wp-edit-step-review', row('c_t1|main')!)!
    const before = q('wp-edit-step-review-summary', row('c_t1|main')!)!.textContent
    await click(reviewButton)
    expect(popover()).not.toBeNull()
    // An Esc in the other window (the popover still open).
    const esc = new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true })
    q('wp-step-text', child())!.dispatchEvent(esc)
    await settle(2)
    expect(esc.defaultPrevented).toBe(false)
    expect(document.body.querySelector('.ui-confirm-title')).not.toBeNull()
    expect(workPlanStepWindowList()).toHaveLength(1)
    expect(popover()).toBeNull()
    expect(document.activeElement).not.toBe(reviewButton)
    await confirm(false)
    expect(workPlanStepWindowList()).toHaveLength(1)
    expect(win().draft.preInstructionText).toBe('child text')

    // Tab to the other window: the popover closes, the focus stays where it went; that window's Esc is its own.
    await click(reviewButton)
    expect(popover()).not.toBeNull()
    const field = q('wp-step-text', child())!
    field.focus()
    await settle(2)
    expect(popover()).toBeNull()
    expect(document.activeElement).toBe(field)
    field.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }))
    await settle(2)
    expect(document.body.querySelector('.ui-confirm-title')).not.toBeNull()
    await confirm()
    expect(workPlanStepWindowList()).toHaveLength(0)
    // The plan window and its review are untouched.
    expect(q('wp-edit-step-review-summary', row('c_t1|main')!)!.textContent).toBe(before)
  })

  it('a result row’s review is set in the popover while its Step window is open; that window applies nothing', async () => {
    await openStep(server, 'c_t1|result')
    await review('c_t1|result', '-1', 'aip_sonnet')
    await click(q('wp-step-save', child()))
    await click(q('wp-edit-save'))
    expect(stepOf('TR#1')).toMatchObject({ key: 'TR#1', review_count: -1, reviewer_provider_id: 'aip_sonnet', pre_instruction_text: null, pre_instruction_attachment: null })
  })
})
