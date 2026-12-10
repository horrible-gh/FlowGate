import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { uploadWorkPlanStepFile, saveWorkPlanStep, setWorkPlanStepValue, workPlanStepWindowList } from '@/features/workPlanWindow/workPlanStepEditWindows'
import { drag } from '@testkit/seed/components/ui/mouseDrag'
import {
  child, chooseFile, confirm, disabled, fill, inputValue, mountEditWindows, openStep, pencil, serveSteps, win, type StepServer,
} from '@testkit/seed/features/workPlanWindow/stepWindowHost'
import { click, pick, q, resetWindows, row } from '@testkit/seed/features/workPlanWindow/planEditHost'
import { settle } from '@testkit/time/settle'

// The Step window of the work plan edit window: its own draft, its own modeless panel, and what it hands back to the plan.
let server: StepServer

beforeEach(async () => {
  resetWindows()
  server = serveSteps()
  await mountEditWindows()
})

afterEach(resetWindows)

const stepOf = (key: string) => server.saved().steps.find((step: any) => step.key === key)

describe('separate draft and modeless window', () => {
  it('the compact editor keeps unsaved text and attachment edits through review changes', async () => {
    await openStep(server)
    expect(q('wp-step-status', child())!.textContent).toBe('변경 없음')
    await fill(q('wp-step-text', child()), 'compact draft')
    expect(q('wp-step-status', child())!.textContent).toBe('미저장')
    await chooseFile('compact.txt')
    await click(q('wp-edit-step-review', row('c_t1|main')!))
    await pick(q('wp-edit-review-count'), '3')
    await click(q('wp-edit-review-done'))
    await click(q('wp-step-save', child()))
    expect(server.saves()).toEqual([])
    await click(q('wp-edit-save'))
    expect(stepOf('T#1')).toMatchObject({ review_count: 3, pre_instruction_text: 'compact draft', pre_instruction_attachment: { original_filename: 'compact.txt' } })
  })

  it('pencil opens a sibling shell; moving/resizing it leaves the parent in place', async () => {
    await openStep(server)
    const parent = q('wp-edit-window')!.closest<HTMLElement>('.ui-modeless-panel')!
    const panel = child().closest<HTMLElement>('.ui-modeless-panel')!
    expect(parent.contains(child())).toBe(false)
    expect(document.querySelectorAll('.ui-modeless-panel')).toHaveLength(2)
    expect(document.querySelector('.ui-modal-backdrop')).toBeNull()
    const before = parent.style.cssText
    const left = panel.style.left
    drag(panel.querySelector('.ui-modeless-titlebar')!, { x: 300, y: 200 }, { x: 330, y: 220 })
    await settle(2)
    expect(panel.style.left).not.toBe(left)
    const width = panel.style.width
    drag(panel.querySelector('.ui-modeless-resize-handle')!, { x: 500, y: 400 }, { x: 550, y: 450 })
    await settle(2)
    expect(panel.style.width).not.toBe(width)
    expect(parent.style.cssText).toBe(before)
  })

  it('reopening restores and raises the same child with its unsaved draft', async () => {
    await openStep(server)
    await fill(q('wp-step-text', child()), 'keep this')
    const id = win().id
    const panel = child().closest('.ui-modeless-panel')!
    await click(panel.querySelector<HTMLElement>('[data-modeless-action="minimize"]'))
    expect(win().minimized).toBe(true)
    await pencil('c_t1|main')
    expect(workPlanStepWindowList()).toHaveLength(1)
    expect(win().id).toBe(id)
    expect(win().minimized).toBe(false)
    expect(inputValue(q('wp-step-text', child()))).toBe('keep this')
  })

  it('child Save changes only its row; parent and another child keep their own edits until parent PUT', async () => {
    await openStep(server)
    await fill(q('wp-edit-step-note', row('c_d1|main')!), 'parent note')
    await fill(q('wp-step-text', child()), 'first child')
    await pencil('c_t2|main')
    await fill(q('wp-step-text', child(1)), 'second child')
    expect(disabled(q('wp-edit-save'))).toBe(true)
    await click(q('wp-step-save', child()))
    expect(server.saves()).toEqual([])
    expect(workPlanStepWindowList()).toHaveLength(1)
    expect(inputValue(q('wp-step-text', child()))).toBe('second child')
    expect(inputValue(q('wp-edit-step-note', row('c_d1|main')!))).toBe('parent note')
    expect(disabled(q('wp-edit-save'))).toBe(true)
    await click(q('wp-step-save', child()))
    await click(q('wp-edit-save'))
    expect(server.saves()).toHaveLength(1)
    expect(stepOf('T#1').pre_instruction_text).toBe('first child')
    expect(stepOf('T#2').pre_instruction_text).toBe('second child')
    expect(stepOf('DSD#1').note).toBe('parent note')
    expect(server.saved().x_origin_note).toEqual({ kept: true })
    expect(stepOf('TR#1').pre_instruction_text).toBeNull()
  })

  it.each(['cancel', 'close', 'escape'])('%s asks before discarding; reopening uses the parent baseline', async (how) => {
    await openStep(server)
    await fill(q('wp-step-text', child()), 'discard')
    if (how === 'cancel') await click(q('wp-step-cancel', child()))
    else if (how === 'close') await click(child().closest('.ui-modeless-panel')!.querySelector<HTMLElement>('[data-modeless-action="close"]'))
    else {
      child().closest('.ui-modeless-panel')!.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
      await settle(2)
    }
    await confirm(false)
    expect(win().draft.preInstructionText).toBe('discard')
    await click(q('wp-step-cancel', child()))
    await confirm()
    expect(workPlanStepWindowList()).toHaveLength(0)
    expect(q('wp-edit-dirty')).toBeNull()
    await pencil('c_t1|main')
    expect(inputValue(q('wp-step-text', child()))).toBe('사전 지시')
    expect(server.saves()).toEqual([])
  })

  it('no review controls; the title names the card and document, never the Step key; a result step changes nothing', async () => {
    await openStep(server)
    const panel = () => child().closest<HTMLElement>('.ui-modeless-panel')!
    expect(q('wp-step-review', child())).toBeNull()
    expect(q('wp-step-reviewer', child())).toBeNull()
    expect(child().querySelectorAll('select')).toHaveLength(0)
    expect(q('wp-step-title', panel())!.textContent).toContain('작업 1 · 지시서')
    expect(q('wp-step-title', panel())!.textContent).toContain('단계 편집')
    expect(q('wp-step-heading', child())!.textContent).toContain('지시서')
    expect(q('wp-step-heading', child())!.textContent).toContain('3번째 단계')
    expect(q('wp-step-heading', child())!.textContent).not.toContain('작업 1')
    expect(panel().textContent).not.toMatch(/T#1|TR#1|검수/)
    await click(q('wp-step-cancel', child()))
    await pencil('c_t1|result')
    expect(q('wp-step-heading', child())!.textContent).toContain('레포트')
    expect(q('wp-step-heading', child())!.textContent).toContain('4번째 단계')
    expect(panel().textContent).not.toMatch(/T#1|TR#1|검수/)
    expect(q('wp-step-text', child())).toBeNull()
    expect(q('wp-step-file', child())).toBeNull()
    expect(q('wp-step-result', child())).toBeTruthy()
    setWorkPlanStepValue(win(), 'preInstructionText', 'forbidden')
    await uploadWorkPlanStepFile(win(), new File(['x'], 'no.txt'))
    expect(win().draft.preInstructionText).toBeNull()
    expect(server.uploads()).toEqual([])
    await click(q('wp-step-save', child()))
    expect(workPlanStepWindowList()).toHaveLength(0)
    expect(q('wp-edit-dirty')).toBeNull()
    expect(server.saves()).toEqual([])
  })

  it('checks Unicode code points at the exact text limit without silently truncating', async () => {
    server.answer.limits.pre_instruction_text_max_chars = 2
    await openStep(server)
    await fill(q('wp-step-text', child()), '😀😀')
    expect(q('wp-step-counter', child())!.textContent).toContain('2 / 2')
    expect(disabled(q('wp-step-save', child()))).toBe(false)
    await fill(q('wp-step-text', child()), '😀😀가')
    expect(disabled(q('wp-step-save', child()))).toBe(true)
    expect(saveWorkPlanStep(win())).toBe(false)
    expect(win().draft.preInstructionText).toBe('😀😀가')
    await fill(q('wp-step-text', child()), '😀가')
    await click(q('wp-step-save', child()))
    await click(q('wp-edit-save'))
    expect(stepOf('T#1').pre_instruction_text).toBe('😀가')
  })

  it('parent close confirms child-only edits and disposes child sessions', async () => {
    await openStep(server)
    const session = win().session
    await fill(q('wp-step-text', child()), 'child only')
    await click(q('wp-edit-close'))
    await confirm(false)
    expect(workPlanStepWindowList()).toHaveLength(1)
    await click(q('wp-edit-close'))
    await confirm()
    expect(workPlanStepWindowList()).toHaveLength(0)
    expect(session.alive()).toBe(false)
    expect(server.saves()).toEqual([])
  })
})
