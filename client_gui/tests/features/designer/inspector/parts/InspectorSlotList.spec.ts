import { describe, expect, it } from 'vitest'
import InspectorSlotList from '@/features/designer/inspector/parts/InspectorSlotList.vue'
import { mountApp } from '@testkit/mount/mountApp'

const mountList = async (slots: Record<string, unknown>[]) => (await mountApp(InspectorSlotList, { props: { slots } })).wrapper

describe('InspectorSlotList nav button', () => {
  it('puts the shrinking nav button before the document icon and still emits both events', async () => {
    const line = { name: '확인 결과', kind: 'result', nav: { label: 'Git 패널 열기' }, open: 'enabled' }
    const w = await mountList([line])
    const buttons = w.get('[data-test="inspector-slot-buttons"]')
    const nav = buttons.get('[data-test="inspector-slot-nav"]')
    expect(nav.classes()).toContain('inspector-slot-nav')
    expect(nav.text()).toBe('Git 패널 열기 ↗')
    const order = Array.from(buttons.element.children)
    expect(order.indexOf(nav.element)).toBeLessThan(order.indexOf(buttons.get('[data-test="inspector-slot-open"]').element))
    await nav.trigger('click')
    await buttons.get('[data-test="inspector-slot-open"]').trigger('click')
    expect(w.emitted('nav')).toHaveLength(1)
    expect(w.emitted('open')).toHaveLength(1)
  })
})

describe('InspectorSlotList history button', () => {
  it('comes before the document icon on a line that opens and emits history with the line', async () => {
    const line = { name: '레포트', id: 'doc-tr', open: 'enabled' }
    const w = await mountList([line])
    const buttons = w.get('[data-test="inspector-slot-buttons"]')
    const history = buttons.get('[data-test="inspector-slot-history"]')
    expect([history.attributes('data-icon'), history.attributes('title'), history.text()]).toEqual(['history', '검수·반려 이력', ''])
    expect(history.find('svg').exists()).toBe(true)
    const order = Array.from(buttons.element.children)
    expect(order.indexOf(history.element)).toBeLessThan(order.indexOf(buttons.get('[data-test="inspector-slot-open"]').element))
    await history.trigger('click')
    expect(w.emitted('history')).toEqual([[line]])
    expect(w.emitted('open')).toBeUndefined()
  })

  it('shows the entry count the line knows and leaves the button out when the line says so or cannot open', async () => {
    const counted = await mountList([{ name: '레포트', id: 'doc-tr', open: 'enabled', historyCount: 3 }])
    const history = counted.get('[data-test="inspector-slot-history"]')
    expect(history.get('[data-test="inspector-history-count"]').text()).toBe('3')
    expect(history.attributes('title')).toBe('검수·반려 이력 3건')
    // A rejection merged into its review is one entry: the count is the server's, not the sum of the two numbers.
    const merged = await mountList([{ name: '레포트', id: 'doc-tr', open: 'enabled', historyCount: 1, historyDetail: { reviews: 1, rejections: 1 } }])
    expect(merged.get('[data-test="inspector-slot-history"]').attributes('title')).toBe('검수·반려 이력 1건 (AI 검수 1 · 반려 1)')
    for (const line of [
      { name: '레포트', id: 'doc-tr', open: 'enabled', history: false },
      { name: '레포트', id: null, open: 'enabled' },
      { name: '레포트', id: 'doc-tr', open: 'disabled' },
      { name: '레포트', empty: true },
    ]) {
      const w = await mountList([line])
      expect(w.find('[data-test="inspector-slot"]').exists()).toBe(true)
      expect(w.find('[data-test="inspector-slot-history"]').exists()).toBe(false)
    }
  })
})
