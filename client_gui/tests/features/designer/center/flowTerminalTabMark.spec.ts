import { describe, expect, it } from 'vitest'
import { settle } from '@testkit/time/settle'
import {
  listItems, mountStrip, setStripWidths,
} from '@testkit/seed/features/designer/center/flowTabStripFixtures'

const TABS = [{ flowId: 'a', name: '서버' }, { flowId: 'b', name: '화면' }, { flowId: 'c', name: '채팅' }]

describe('Flow tab terminal mark', () => {
  it('shows `>_` before the name of a Flow with an open terminal, next to the chat bubble when both apply', async () => {
    const w = await mountStrip({ tabs: TABS, activeFlowId: 'a', terminalStates: { b: true, c: true }, chatStates: { c: true } })
    const marks = w.findAll('[data-test="designer-flow-tab-terminal"]')
    expect(marks).toHaveLength(2)
    expect(marks[0].text()).toBe('>_')
    expect(marks[0].attributes('aria-label')).toBe('터미널 열림')
    // Both marks show on the tab that has both (the chat bubble keeps its place right after `>_`).
    const chat = w.get('[data-test="designer-flow-tab-chat"]').element
    expect(chat.previousElementSibling).toBe(marks[1].element)
  })

  it('goes away when the terminal closes', async () => {
    const w = await mountStrip({ tabs: TABS, activeFlowId: 'a', terminalStates: { a: true } })
    expect(w.find('[data-test="designer-flow-tab-terminal"]').exists()).toBe(true)
    await w.setProps({ terminalStates: {} })
    expect(w.find('[data-test="designer-flow-tab-terminal"]').exists()).toBe(false)
  })

  it('is in the tab list too, without a notice dot on the list button', async () => {
    const w = await mountStrip({ tabs: TABS, activeFlowId: 'a', terminalStates: { c: true } })
    await setStripWidths(w, 900, 300)
    const listButton = w.get('[data-test="designer-flow-tab-list-button"]')
    expect(listButton.attributes('data-has-mark')).toBeUndefined()
    expect(listButton.classes()).not.toContain('has-mark')
    await listButton.trigger('click')
    await settle(2)
    const items = listItems()
    expect(items.map(item => !!item.querySelector('[data-test="designer-flow-tab-list-terminal"]'))).toEqual([false, false, true])
  })
})
