import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { closeAllWorkPlanEditWindows, setWorkPlanEditWindowMinimized, workPlanEditWindowList } from '@/features/workPlanWindow'
import { pairedDesignBody } from '@/features/workPlanWindow/workPlanEditModel'
import {
  PLAN_DOC, box, card, click, confirmButtons, documentChanged, mountWindows, open, pick, q, qa, resetWindows, row, servePlan, text,
  type PlanServer,
} from '@testkit/seed/features/workPlanWindow/planEditHost'
import { planBody, planReadAnswer } from '@testkit/seed/features/workPlanWindow/workPlanWindowData'
import { settle } from '@testkit/time/settle'

// The review popover of a row: its button shows the value and opens a popover (on <body>, above the window) with the review
// count, the reviewer and [완료]; a change is that row's in the draft only and goes with [저장].
let server: PlanServer

beforeEach(async () => {
  resetWindows()
  server = servePlan()
  await mountWindows()
})

afterEach(resetWindows)

const button = (rowId: string) => q('wp-edit-step-review', row(rowId)!) as HTMLButtonElement
const summary = (rowId: string) => text(q('wp-edit-step-review-summary', row(rowId)!))
const popover = () => q('wp-edit-review-popover')
const countSelect = () => q('wp-edit-review-count', popover()!) as HTMLSelectElement
const aiSelect = () => q('wp-edit-review-ai', popover()!) as HTMLSelectElement
const press = (node: Element) => node.dispatchEvent(new Event('pointerdown', { bubbles: true }))
async function escape(node: Element): Promise<void> {
  node.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }))
  await settle(2)
}

describe('work plan edit window review popover', () => {
  it('shows each row’s value on its button and opens the popover for that row with the server’s counts and the reviewer picker', async () => {
    await open()
    expect(summary('c_t1|main')).toBe('1회 · Sonnet')
    expect(summary('c_t2|main')).toBe('검수 없음')
    expect(button('c_t1|main').tagName).toBe('BUTTON')
    expect(button('c_t1|main').getAttribute('aria-expanded')).toBe('false')
    expect(q('wp-edit-step-review', row('c_ts1|result')!)?.tagName).toBe('SPAN')
    expect(popover()).toBeNull()

    await click(button('c_t1|main'))
    expect(popover()?.dataset.row).toBe('c_t1|main')
    expect(button('c_t1|main').getAttribute('aria-expanded')).toBe('true')
    expect(text(q('wp-edit-review-context', popover()!))).toBe('작업 1 · 지시서')
    expect([...countSelect().options].map((option) => [option.value, option.textContent])).toEqual([['0', '검수 없음'], ['1', '1회'], ['2', '2회'], ['3', '3회'], ['-1', '승인될 때까지']])
    expect(countSelect().value).toBe('1')
    expect([...aiSelect().options].map((option) => [option.value, option.textContent])).toEqual([['', '프로젝트 기본 검수 AI'], ['aip_opus', 'Opus'], ['aip_sonnet', 'Sonnet']])
    expect(aiSelect().value).toBe('aip_sonnet')
    // no other review control: two Selects and [완료]
    expect(popover()!.querySelectorAll('select')).toHaveLength(2)
    expect(popover()!.querySelectorAll('button')).toHaveLength(1)
    expect(document.activeElement).toBe(countSelect())
    // on <body>, outside the window's scroll area, above the window
    const panel = q('wp-edit-window')!.closest<HTMLElement>('.ui-modeless-panel')!
    expect(popover()!.parentElement).toBe(document.body)
    expect(panel.contains(popover())).toBe(false)
    expect(Number(popover()!.style.zIndex)).toBeGreaterThan(Number(panel.style.zIndex))
    expect(popover()!.style.left).not.toBe('')
    expect(server.saves()).toEqual([])
  })

  it('changes count and reviewer of that row only, clears and disables the reviewer at 0, keeps values over close and reopen, and sends them with [Save]', async () => {
    await open()
    await click(q('wp-edit-card-toggle', card('c_t2')!))
    await click(button('c_t2|main'))
    await pick(countSelect(), '2')
    expect(summary('c_t2|main')).toBe('2회 · 프로젝트 기본 검수 AI')
    expect(q('wp-edit-dirty')).not.toBeNull()
    expect(aiSelect().disabled).toBe(false)
    await pick(aiSelect(), 'aip_opus')
    expect(summary('c_t2|main')).toBe('2회 · Opus')
    expect(summary('c_t1|main')).toBe('1회 · Sonnet')
    await click(q('wp-edit-review-done', popover()!))
    expect(popover()).toBeNull()
    expect(document.activeElement).toBe(button('c_t2|main'))

    await click(button('c_t2|main'))
    expect(countSelect().value).toBe('2')
    expect(aiSelect().value).toBe('aip_opus')
    await pick(countSelect(), '0')
    expect(aiSelect().disabled).toBe(true)
    expect(aiSelect().value).toBe('')
    expect(summary('c_t2|main')).toBe('검수 없음')
    await pick(countSelect(), '-1')
    expect(aiSelect().value).toBe('')
    expect(summary('c_t2|main')).toBe('승인될 때까지 · 프로젝트 기본 검수 AI')
    await pick(aiSelect(), 'aip_sonnet')
    await escape(countSelect())
    expect(popover()).toBeNull()

    await click(q('wp-edit-save'))
    expect(server.saves()).toHaveLength(1)
    const sent = server.lastSave().body.steps
    expect(sent.find((step: any) => step.key === 'T#2')).toMatchObject({ key: 'T#2', review_count: -1, reviewer_provider_id: 'aip_sonnet', reviewer_provider_display_name: 'Sonnet' })
    expect(sent.filter((step: any) => step.key !== 'T#2')).toEqual(pairedDesignBody(planBody() as any).steps.filter((step: any) => step.key !== 'T#2'))
  })

  it('closes on [Done], a press outside and Esc (Esc never closes the window), on the same button, and moves with another row’s button', async () => {
    await open()
    await click(q('wp-edit-card-toggle', card('c_t1')!))
    await click(button('c_t1|main'))
    press(countSelect())
    expect(popover()).not.toBeNull()
    press(document.body)
    await settle(2)
    expect(popover()).toBeNull()

    // Esc with the focus in the popover, and with the focus on the button inside the window
    await click(button('c_t1|main'))
    await escape(countSelect())
    expect(popover()).toBeNull()
    expect(document.activeElement).toBe(button('c_t1|main'))
    await click(button('c_t1|main'))
    await escape(button('c_t1|main'))
    expect(popover()).toBeNull()
    expect(workPlanEditWindowList()).toHaveLength(1)
    expect(document.body.querySelector('.ui-confirm-title')).toBeNull()

    // the same button: a press then a click (a real mouse), or a click alone (the keyboard)
    await click(button('c_t1|main'))
    press(button('c_t1|main'))
    await click(button('c_t1|main'))
    expect(popover()).toBeNull()
    await click(button('c_t1|main'))
    await click(button('c_t1|main'))
    expect(popover()).toBeNull()

    // another row's button moves it there
    await click(button('c_t1|main'))
    press(button('c_t2|main'))
    await click(button('c_t2|main'))
    expect(popover()?.dataset.row).toBe('c_t2|main')
    expect(countSelect().value).toBe('0')
    await click(button('c_t1|result'))
    expect(popover()?.dataset.row).toBe('c_t1|result')
    expect(text(q('wp-edit-review-context', popover()!))).toBe('작업 1 · 레포트')
    expect(qa('wp-edit-review-popover')).toHaveLength(1)
    // with no Esc for it, the window's own Esc still closes the window
    await click(q('wp-edit-review-done', popover()!))
    q('wp-edit-window')!.closest<HTMLElement>('.ui-modeless-panel')!.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
    await settle(2)
    expect(workPlanEditWindowList()).toHaveLength(0)
  })

  it('turns its button off when locked, and turns the Selects off with nothing changed when a lock arrives while it is open', async () => {
    server.answer = planReadAnswer({ editable: false, edit_locked_reason: 'final_approved' })
    await open()
    expect(button('c_t1|main').disabled).toBe(true)
    closeAllWorkPlanEditWindows()
    await settle(2)

    server.answer = planReadAnswer()
    await open()
    await click(button('c_t1|main'))
    server.active = { active: true, run_id: null }
    await documentChanged()
    expect(q('wp-edit-lock')?.dataset.reason).toBe('ai_running')
    expect(countSelect().disabled).toBe(true)
    expect(aiSelect().disabled).toBe(true)
    expect(button('c_t1|main').disabled).toBe(true)
    await pick(countSelect(), '3')
    await pick(aiSelect(), 'aip_opus')
    expect(summary('c_t1|main')).toBe('1회 · Sonnet')
    expect(q('wp-edit-dirty')).toBeNull()
  })

  it('closes with its button hidden, from the keyboard too (no press): its card folding, the window minimizing', async () => {
    await open()
    await click(q('wp-edit-card-toggle', card('c_t1')!))
    await click(q('wp-edit-card-toggle', card('c_t2')!))
    await click(button('c_t1|main'))
    expect(popover()?.dataset.row).toBe('c_t1|main')
    // another card folding keeps it; the focus moving inside the window keeps it
    await click(q('wp-edit-card-toggle', card('c_t2')!))
    expect(card('c_t2')!.dataset.expanded).toBe('false')
    expect(popover()?.dataset.row).toBe('c_t1|main')
    const toggle = q('wp-edit-card-toggle', card('c_t1')!)!
    toggle.focus()
    await settle(2)
    expect(popover()).not.toBeNull()
    // Enter on the header's toggle (a click, no pointerdown): the row is hidden, the popover goes with it
    await click(toggle)
    expect(card('c_t1')!.dataset.expanded).toBe('false')
    expect(popover()).toBeNull()
    expect(button('c_t1|main').getAttribute('aria-expanded')).toBe('false')
    expect(document.activeElement).toBe(toggle)

    // the window's minimize button from the keyboard
    await click(toggle)
    await click(button('c_t1|main'))
    expect(popover()).not.toBeNull()
    const panel = q('wp-edit-window')!.closest<HTMLElement>('.ui-modeless-panel')!
    await click(panel.querySelector<HTMLElement>('[data-modeless-action="minimize"]'))
    expect(workPlanEditWindowList()[0].minimized).toBe(true)
    expect(popover()).toBeNull()
    await click(panel.querySelector<HTMLElement>('[data-modeless-action="restore"]'))
    expect(workPlanEditWindowList()[0].minimized).toBe(false)
    expect(popover()).toBeNull()
    // the registry minimizing it (the window list) does the same
    await click(button('c_t1|main'))
    expect(popover()).not.toBeNull()
    setWorkPlanEditWindowMinimized(PLAN_DOC, true)
    await settle(2)
    expect(popover()).toBeNull()
  })

  it('closes with its row when a quantity decrease removes the card', async () => {
    await open()
    await click(button('c_t2|main'))
    expect(popover()?.dataset.row).toBe('c_t2|main')
    await click(q('wp-edit-quantity-dec', box('T')!))
    await click(confirmButtons()[1])
    expect(row('c_t2|main')).toBeNull()
    expect(popover()).toBeNull()
  })
})
