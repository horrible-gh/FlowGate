import { describe, expect, it } from 'vitest'
import type { VueWrapper } from '@vue/test-utils'
import { elementSize } from '@testkit/browser/elementSize'
import {
  listButton, listItems, mountStrip, setStripWidths,
} from '@testkit/seed/features/designer/center/flowTabStripFixtures'
import { settle } from '@testkit/time/settle'

const TABS = [{ flowId: 'a', name: '서버' }, { flowId: 'b', name: '디자이너 관리' }, { flowId: 'c', name: '채팅' }]

const mountConflicts = (props: Record<string, unknown>, locale: 'ko' | 'en' | 'ja' = 'ko') =>
  mountStrip({ tabs: TABS, activeFlowId: 'a', runStates: { c: 'running' }, ...props }, locale)

const tabMark = (w: VueWrapper, id: string) =>
  w.get(`[data-test="designer-flow-tab"][data-flow-id="${id}"]`).find('[data-test="designer-flow-tab-conflict"]')

/** Puts tab `id` outside the strip's view and lets the strip measure again. */
async function hideTab(w: VueWrapper, id: string): Promise<void> {
  const strip = w.get('[data-test="designer-flow-tabs"]').element as HTMLElement
  elementSize(strip, { width: 300, height: 36, scrollWidth: 900 })
  elementSize(w.get(`[data-test="designer-flow-tab"][data-flow-id="${id}"]`).element as HTMLElement, { left: 420, width: 140, height: 36 })
  strip.dispatchEvent(new Event('scroll'))
  await settle(2)
}

describe('flow tab conflict and AI resolving marks', () => {
  it('shows Merge conflict for a conflict and AI resolving · n/m while an AI resolves it, in the same 14px mark', async () => {
    const w = await mountConflicts({ conflicts: { a: true, b: { state: 'conflict' }, c: { state: 'resolving', done: 1, total: 46 } } })
    for (const id of ['a', 'b']) {
      expect(tabMark(w, id).attributes('title')).toBe('병합 충돌')
      expect(tabMark(w, id).attributes('aria-label')).toBe('병합 충돌')
      expect(tabMark(w, id).attributes('data-conflict-state')).toBe('conflict')
      expect(tabMark(w, id).classes()).not.toContain('is-resolving')
    }
    expect(tabMark(w, 'c').attributes('title')).toBe('AI 해결 중 · 1/46')
    expect(tabMark(w, 'c').attributes('aria-label')).toBe('AI 해결 중 · 1/46')
    expect(tabMark(w, 'c').attributes('data-conflict-state')).toBe('resolving')
    expect(tabMark(w, 'c').classes()).toEqual(expect.arrayContaining(['flow-tab-conflict', 'is-resolving']))
    // The same glyph in both states.
    expect(tabMark(w, 'c').find('svg path').attributes('d')).toBe(tabMark(w, 'a').find('svg path').attributes('d'))
  })

  it('follows the state: conflict → AI resolving (count moving) → conflict again (stopped) → gone (resolved)', async () => {
    const w = await mountConflicts({ conflicts: { b: true } })
    expect(tabMark(w, 'b').attributes('title')).toBe('병합 충돌')
    await w.setProps({ conflicts: { b: { state: 'resolving', done: 0, total: 46 } } })
    expect(tabMark(w, 'b').attributes('title')).toBe('AI 해결 중 · 0/46')
    await w.setProps({ conflicts: { b: { state: 'resolving', done: 12, total: 46 } } })
    expect(tabMark(w, 'b').attributes('title')).toBe('AI 해결 중 · 12/46')
    await w.setProps({ conflicts: { b: { state: 'conflict' } } })
    expect(tabMark(w, 'b').attributes('title')).toBe('병합 충돌')
    expect(tabMark(w, 'b').classes()).not.toContain('is-resolving')
    await w.setProps({ conflicts: {} })
    expect(tabMark(w, 'b').exists()).toBe(false)
  })

  it('says AI resolving without numbers while the server gave no count', async () => {
    const w = await mountConflicts({ conflicts: { b: { state: 'resolving', done: null, total: null }, c: { state: 'resolving', done: 0, total: 0 } } })
    expect(tabMark(w, 'b').attributes('title')).toBe('AI 해결 중')
    expect(tabMark(w, 'c').attributes('title')).toBe('AI 해결 중')
  })

  it.each([
    ['ko', '병합 충돌', 'AI 해결 중 · 3/7'],
    ['en', 'Merge conflict', 'AI resolving · 3/7'],
    ['ja', 'マージ競合', 'AIが解決中 · 3/7'],
  ] as const)('has both tooltips in %s', async (locale, conflict, resolving) => {
    const w = await mountConflicts({ conflicts: { b: true, c: { state: 'resolving', done: 3, total: 7 } } }, locale)
    expect(tabMark(w, 'b').attributes('title')).toBe(conflict)
    expect(tabMark(w, 'c').attributes('title')).toBe(resolving)
  })

  it.each([
    ['a conflict', true],
    ['an AI resolving it', { state: 'resolving', done: 1, total: 46 }],
  ] as const)('puts the dot on the list button for a hidden tab with %s, and the same mark in the list', async (_name, mark) => {
    const w = await mountConflicts({ conflicts: { c: mark } })
    await setStripWidths(w, 900, 300)
    expect(listButton(w).attributes('data-has-mark')).toBeUndefined()
    const shownTitle = tabMark(w, 'c').attributes('title')
    expect(shownTitle).toBe(mark === true ? '병합 충돌' : 'AI 해결 중 · 1/46')
    await hideTab(w, 'c')
    expect(listButton(w).attributes('data-has-mark')).toBe('true')
    expect(listButton(w).attributes('aria-label')).toBe('열린 플로우 목록 — 가려진 탭에 확인할 표시가 있습니다')
    await listButton(w).trigger('click')
    await settle(2)
    const inList = listItems()[2].querySelector<HTMLElement>('[data-test="designer-flow-tab-list-conflict"]')
    expect(inList).not.toBeNull()
    expect(inList!.getAttribute('title')).toBe(shownTitle)
    expect(inList!.classList.contains('is-resolving')).toBe(mark !== true)
    expect(listItems()[0].querySelector('[data-test="designer-flow-tab-list-conflict"]')).toBeNull()
    // The mark gone (resolved): the dot goes too.
    await w.setProps({ conflicts: {} })
    await settle(2)
    expect(listButton(w).attributes('data-has-mark')).toBeUndefined()
  })

  it('keeps the tab name beside run, conflict and chat marks together', async () => {
    const w = await mountConflicts({ runStates: { b: 'running' }, chatStates: { b: true }, conflicts: { b: { state: 'resolving', done: 1, total: 46 } } })
    const button = w.get('[data-test="designer-flow-tab"][data-flow-id="b"] [data-test="designer-flow-tab-button"]')
    expect(button.find('.flow-tab-run').exists()).toBe(true)
    expect(button.find('.flow-tab-conflict.is-resolving').exists()).toBe(true)
    expect(button.find('.flow-tab-chat').exists()).toBe(true)
    expect(button.text()).toBe('디자이너 관리')
  })
})
