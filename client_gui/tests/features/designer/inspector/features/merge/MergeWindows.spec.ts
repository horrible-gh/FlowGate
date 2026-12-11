import { describe, expect, it } from 'vitest'
import { closeMergeWindow, mergeWindows, openMergeWindow } from '@/features/designer/inspector/features/merge/mergeWindows'
import { MERGE_CONFLICT_RUN, mergeQ, mergeSelection, mergeTarget, mountMergeFrame, mountMergeHost } from '@testkit/seed/features/designer/inspector/features/merge/mergeScreen'
import { mergeCard, mergeReply, mergeServer } from '@testkit/seed/features/designer/inspector/features/merge/mergeServer'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'

const panel = () => document.querySelector<HTMLElement>('.ui-modeless-panel')!
const windowCount = () => document.querySelectorAll('[data-test="merge-window"]').length
const screenOfWindow = () => document.querySelector('[data-test="merge-window"]')?.getAttribute('data-screen')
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
})
