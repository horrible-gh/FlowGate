import { describe, expect, it } from 'vitest'
import { closeMergeWindow, mergeWindows, openMergeWindow } from '@/features/designer/inspector/features/merge/mergeWindows'
import { MERGE_CONFLICT_RUN, mergeQ, mergeSelection, mergeTarget, mountMergeFrame, mountMergeHost } from '@testkit/seed/features/designer/inspector/features/merge/mergeScreen'
import { mergeCard, mergeRefusal, mergeReply, mergeServer } from '@testkit/seed/features/designer/inspector/features/merge/mergeServer'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'

const panel = () => document.querySelector<HTMLElement>('.ui-modeless-panel')!
const windowCount = () => document.querySelectorAll('[data-test="merge-window"]').length
const screenOfWindow = () => document.querySelector('[data-test="merge-window"]')?.getAttribute('data-screen')
const button = (name: string) => panel().querySelector<HTMLButtonElement>(`[data-test="${name}"]`)
const errorOfWindow = () => document.querySelector('[data-test="merge-error"]')?.textContent?.trim()
/** What the server offers on the conflict of a chat or pull card put into the source again. */
const SOURCE_CARD_ACTIONS = ['ai_resolve', 'pick', 'discard_rerun', 'give_up']
const mouse = (target: EventTarget, type: string, x = 0, y = 0) => target.dispatchEvent(new MouseEvent(type, { bubbles: true, clientX: x, clientY: y }))

describe('the persistent merge windows', () => {
  it('drags, resizes, minimizes, restores and closes on Escape', async () => {
    const card = mergeCard()
    mergeServer(card, [mergeReply()])
    await mountMergeHost()
    const target = mergeTarget(card, { integrationStatus: 'conflict' })
    openMergeWindow(() => target)
    await waitUntil(() => windowCount() === 1)
    await settle()
    const leftBefore = panel().style.left
    mouse(panel().querySelector('.ui-modeless-titlebar')!, 'mousedown', 20, 90)
    mouse(document, 'mousemove', 60, 110)
    mouse(document, 'mouseup')
    await settle()
    expect(panel().style.left).not.toBe(leftBefore)
    const widthBefore = parseFloat(panel().style.width)
    mouse(panel().querySelector('.ui-modeless-resize-handle')!, 'mousedown', 560, 400)
    mouse(document, 'mousemove', 600, 440)
    mouse(document, 'mouseup')
    await settle()
    expect(parseFloat(panel().style.width)).toBe(widthBefore + 40)
    panel().querySelector<HTMLButtonElement>('[data-modeless-action="minimize"]')!.click()
    await settle()
    expect(panel().classList.contains('is-minimized')).toBe(true)
    openMergeWindow(() => target)
    await settle()
    expect(panel().classList.contains('is-minimized')).toBe(false)
    panel().dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
    await settle()
    expect(windowCount()).toBe(0)
    expect(mergeWindows).toHaveLength(0)
  })

  it('keeps one window per card, restores and raises it, and keeps a finished merge across selection changes until it is closed', async () => {
    fakeClock()
    const card = mergeCard()
    const server = mergeServer(card, [mergeReply()])
    await mountMergeHost()
    const frame = await mountMergeFrame(card, { integrationStatus: 'conflict' })
    let target = mergeTarget(card, MERGE_CONFLICT_RUN)
    openMergeWindow(() => target)
    await waitUntil(() => windowCount() === 1)
    expect(windowCount()).toBe(1)
    panel().querySelector<HTMLButtonElement>('[data-modeless-action="minimize"]')!.click()
    await settle()
    expect(panel().classList.contains('is-minimized')).toBe(true)
    openMergeWindow(() => target)
    await settle()
    expect(mergeWindows).toHaveLength(1)
    expect(panel().classList.contains('is-minimized')).toBe(false)
    expect(mergeWindows[0].raise).toBe(1)
    await frame.setProps({ selection: mergeSelection(card, null, 'another') })
    expect(windowCount()).toBe(1)
    server.readWith(mergeReply({ state: 'hidden', integration_status: 'integrated', actions: [] }))
    target = mergeTarget(card, { integrationStatus: 'integrated' })
    openMergeWindow(() => target)
    await frame.setProps({ selection: mergeSelection(card, { integrationStatus: 'integrated' }) })
    await waitUntil(() => screenOfWindow() === 'merged')
    expect(screenOfWindow()).toBe('merged')
    expect(mergeQ(frame, 'merge-row').exists()).toBe(true)
    // The old Canvas status must not bring back a finished row once the window is closed.
    await frame.setProps({ selection: mergeSelection(card, { integrationStatus: 'conflict' }) })
    closeMergeWindow(mergeWindows[0].key)
    await settle()
    expect(mergeQ(frame, 'merge-row').exists()).toBe(false)
  })

  it('offers to give up only where the server does: the conflict of a chat or pull card', async () => {
    const work = mergeCard()
    const chat = mergeCard()
    mergeServer(work, [mergeReply()])
    mergeServer(chat, [mergeReply({ actions: SOURCE_CARD_ACTIONS })])
    await mountMergeHost()

    openMergeWindow(() => mergeTarget(work, MERGE_CONFLICT_RUN))
    await waitUntil(() => screenOfWindow() === 'needs_choice')
    expect(button('merge-discard')).not.toBeNull()
    expect(button('merge-give-up')).toBeNull()
    closeMergeWindow(mergeWindows[0].key)
    await settle()

    openMergeWindow(() => mergeTarget(chat, MERGE_CONFLICT_RUN))
    await waitUntil(() => screenOfWindow() === 'needs_choice')
    expect(button('merge-give-up')?.textContent?.trim()).toBe('그만두기')
  })

  it('closes on a conflict given up without showing it as merged', async () => {
    const card = mergeCard()
    const server = mergeServer(card, [mergeReply({ actions: SOURCE_CARD_ACTIONS })],
      [mergeReply({ state: 'hidden', attempt_id: null, integration_status: null, files: [], session: null, actions: [] })])
    await mountMergeHost()
    openMergeWindow(() => mergeTarget(card, MERGE_CONFLICT_RUN))
    await waitUntil(() => button('merge-give-up') !== null)

    button('merge-give-up')!.click()
    await waitUntil(() => windowCount() === 0)

    expect(server.actions()).toEqual([{ action: 'give_up', expected_attempt_id: 'att_4' }])
    expect(mergeWindows).toHaveLength(0)
  })

  it.each([
    ['give_up_refused', 'refused', '그 사이 소스가 바뀌어 그만둘 수 없습니다.'],
    ['pick_unavailable', 'gone', '이 파일은 고른 쪽에서 삭제되어 고를 수 없습니다. AI에게 맡겨 주세요.'],
    ['some_new_code', 'some_new_code', '처리하지 못했습니다.'],
  ])('keeps the window open on the refusal %s and names no internal code', async (code, message, shown) => {
    const card = mergeCard()
    mergeServer(card, [mergeReply({ actions: SOURCE_CARD_ACTIONS })], [mergeRefusal(code, message)])
    await mountMergeHost()
    openMergeWindow(() => mergeTarget(card, MERGE_CONFLICT_RUN))
    await waitUntil(() => button('merge-give-up') !== null)

    button('merge-give-up')!.click()
    await waitUntil(() => !!errorOfWindow())

    expect(errorOfWindow()).toBe(shown)
    expect(screenOfWindow()).toBe('needs_choice')
  })
})
