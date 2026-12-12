import { describe, expect, it } from 'vitest'
import { settle } from '@testkit/time/settle'
import { listButton, mountStrip, placeTabs, tabOf } from '@testkit/seed/features/designer/center/flowTabStripFixtures'

const TABS = [{ flowId: 'a', name: 'A' }, { flowId: 'b', name: 'B' }, { flowId: 'c', name: 'C' }]
const mountMarks = (props: Record<string, unknown>) => mountStrip({ tabs: TABS, activeFlowId: 'a', ...props })

describe('Flow tab merge conflict', () => {
  it('marks active and inactive tabs, keeps the mark on activation, and clears on resolution', async () => {
    const w = await mountMarks({ conflicts: { a: true, b: true } })
    for (const id of ['a', 'b']) {
      expect(tabOf(w, id).get('[data-test="designer-flow-tab-conflict"]').attributes('title')).toBe('병합 충돌')
    }
    expect(tabOf(w, 'c').find('[data-test="designer-flow-tab-conflict"]').exists()).toBe(false)
    await w.setProps({ activeFlowId: 'b' })
    expect(tabOf(w, 'b').find('[data-test="designer-flow-tab-conflict"]').exists()).toBe(true)
    await w.setProps({ conflicts: { a: true, b: false } })
    expect(tabOf(w, 'b').find('[data-test="designer-flow-tab-conflict"]').exists()).toBe(false)
    expect(tabOf(w, 'a').find('[data-test="designer-flow-tab-conflict"]').exists()).toBe(true)
  })
})

describe('archived Flow tab', () => {
  it('is dimmed with the archive icon and its "Archived" tooltip; the active one too', async () => {
    const w = await mountMarks({ archived: { a: true, b: true, c: false } })
    for (const id of ['a', 'b']) {
      const tab = tabOf(w, id)
      expect(tab.classes()).toContain('is-archived')
      const icon = tab.get('[data-test="designer-flow-tab-archived"]')
      expect(icon.attributes('title')).toBe('아카이브됨')
      expect(icon.find('svg[data-icon="archive"]').exists()).toBe(true)
    }
    expect(tabOf(w, 'a').classes()).toContain('is-active')
    expect(tabOf(w, 'c').classes()).not.toContain('is-archived')
    expect(tabOf(w, 'c').find('[data-test="designer-flow-tab-archived"]').exists()).toBe(false)
    // The tab still closes / activates as before.
    expect(tabOf(w, 'b').find('[data-test="designer-flow-tab-close"]').exists()).toBe(true)
  })

  it('returns to normal when restored (no reload)', async () => {
    const w = await mountMarks({ archived: { b: true } })
    await w.setProps({ archived: { b: false } })
    expect(tabOf(w, 'b').classes()).not.toContain('is-archived')
    expect(tabOf(w, 'b').find('[data-test="designer-flow-tab-archived"]').exists()).toBe(false)
  })
})

describe('ended run mark', () => {
  it.each([
    ['success', 'completed', '실행 완료', 'circle[fill="none"]'],
    ['warning', 'needs_intervention', '개입 필요', 'circle[fill="currentColor"]'],
    ['danger', 'error', '오류로 멈춤', 'circle[fill="currentColor"]'],
    ['neutral', 'stopped', '중지됨', 'circle[fill="none"]'],
  ])('%s (%s) shows its icon and result name', async (tone, reason, label, glyph) => {
    const w = await mountMarks({ runEnds: { b: { tone, reason } } })
    const mark = tabOf(w, 'b').get('[data-test="designer-flow-tab-run-end"]')
    expect(mark.classes()).toContain(`is-${tone}`)
    expect(mark.attributes('title')).toBe(label)
    expect(mark.find(glyph).exists()).toBe(true)
  })

  it('gives way to a running mark and names an unknown reason "Run ended"', async () => {
    const w = await mountMarks({ runEnds: { b: { tone: 'neutral', reason: 'whatever' } } })
    expect(tabOf(w, 'b').get('[data-test="designer-flow-tab-run-end"]').attributes('title')).toBe('실행 끝남')
    await w.setProps({ runStates: { b: 'running' } })
    expect(tabOf(w, 'b').find('[data-test="designer-flow-tab-run-end"]').exists()).toBe(false)
    expect(tabOf(w, 'b').find('[data-test="designer-flow-tab-run"]').exists()).toBe(true)
  })
})

describe('ended chat mark', () => {
  it('keeps the bubble with a blue (done) or orange (failed) dot, and yields to an answering chat', async () => {
    const w = await mountMarks({ chatEnds: { b: 'done', c: 'failed' } })
    const done = tabOf(w, 'b').get('[data-test="designer-flow-tab-chat-end"]')
    expect(done.classes()).toContain('is-done')
    expect(done.attributes('title')).toBe('채팅 답변이 끝났습니다')
    expect(done.find('svg.chat-bubble-icon').exists()).toBe(true)
    const failed = tabOf(w, 'c').get('[data-test="designer-flow-tab-chat-end"]')
    expect(failed.classes()).toContain('is-failed')
    expect(failed.attributes('title')).toBe('채팅 답변이 끝나지 못했습니다')
    await w.setProps({ chatStates: { b: true } })
    expect(tabOf(w, 'b').find('[data-test="designer-flow-tab-chat-end"]').exists()).toBe(false)
    expect(tabOf(w, 'b').find('[data-test="designer-flow-tab-chat"]').exists()).toBe(true)
  })
})

describe('overflowing tabs', () => {
  it('puts a dot on the list button while a hidden tab holds an ended mark, and shows the marks in the list', async () => {
    const w = await mountMarks({ runEnds: { c: { tone: 'success', reason: 'completed' } }, chatEnds: { c: 'done' }, archived: { b: true } })
    await placeTabs(w, ['a', 'b', 'c'], ['a', 'b'])
    const button = listButton(w)
    expect(button.attributes('data-has-mark')).toBe('true')
    expect(button.classes()).toContain('has-mark')
    await button.trigger('click')
    await settle(2)
    const item = document.querySelector('[data-test="designer-flow-tab-list-item"][data-flow-id="c"]')!
    expect(item.querySelector('[data-test="designer-flow-tab-list-run-end"]')?.getAttribute('data-tone')).toBe('success')
    expect(item.querySelector('[data-test="designer-flow-tab-list-chat-end"]')?.getAttribute('data-chat-end')).toBe('done')
    const archivedItem = document.querySelector('[data-test="designer-flow-tab-list-item"][data-flow-id="b"]')!
    expect(archivedItem.classList.contains('is-archived')).toBe(true)
  })

  it('has no dot when the marked tab is in view', async () => {
    const w = await mountMarks({ chatEnds: { b: 'done' } })
    await placeTabs(w, ['a', 'b', 'c'], ['a', 'b'])
    expect(listButton(w).attributes('data-has-mark')).toBeUndefined()
  })
})
