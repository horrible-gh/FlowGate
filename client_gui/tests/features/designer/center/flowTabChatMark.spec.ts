import { describe, expect, it } from 'vitest'
import { mountStrip } from '@testkit/seed/features/designer/center/flowTabStripFixtures'

const bubblePath = (root: Element | null | undefined) => root?.querySelector('svg.chat-bubble-icon path')?.getAttribute('d')

describe('flow tab chat mark', () => {
  it.each([['ko', '채팅 AI 응답 중'], ['en', 'Chat AI responding'], ['ja', 'チャットAI応答中']] as const)('shows the shared bubble at 14px (%s)', async (locale, label) => {
    const w = await mountStrip({
      tabs: [{ flowId: 'a', name: '설정불일치' }, { flowId: 'b', name: '서버' }], activeFlowId: 'a',
      runStates: { a: 'running' }, chatStates: { a: true },
    }, locale)
    const [first, second] = w.findAll('[data-test="designer-flow-tab-button"]')
    const mark = first.get('[data-test="designer-flow-tab-chat"]')
    expect(mark.attributes('role')).toBe('img')
    expect(mark.attributes('aria-label')).toBe(label)
    expect(mark.attributes('title')).toBe(label)
    const svg = mark.get('svg.chat-bubble-icon')
    expect(svg.attributes('width')).toBe('14')
    expect(svg.attributes('height')).toBe('14')
    expect(svg.findAll('circle')).toHaveLength(3)
    expect(svg.get('path').attributes('fill')).toBe('#61c6ff')
    // [run mark][chat mark] name
    const kids = [...first.element.children].map(el => el.getAttribute('data-test'))
    expect(kids.slice(0, 2)).toEqual(['designer-flow-tab-run', 'designer-flow-tab-chat'])
    expect(first.text()).toBe('설정불일치')
    expect(second.find('[data-test="designer-flow-tab-chat"]').exists()).toBe(false)
  })

  it('draws the same bubble as the right dock conversation tab', async () => {
    const w = await mountStrip({ tabs: [{ flowId: 'a', name: 'A' }], activeFlowId: 'a', chatStates: { a: true } })
    expect(bubblePath(w.element.querySelector('[data-test="designer-flow-tab-chat"]')))
      .toBe('M3 2.5h10a1 1 0 0 1 1 1v7a1 1 0 0 1-1 1H7l-4 3v-3a1 1 0 0 1-1-1v-7a1 1 0 0 1 1-1Z')
  })
})
