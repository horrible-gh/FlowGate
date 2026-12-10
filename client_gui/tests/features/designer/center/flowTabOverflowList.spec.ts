import { describe, expect, it } from 'vitest'
import { scrollIntoViewCapture } from '@testkit/browser/scrollIntoViewCapture'
import { settle } from '@testkit/time/settle'
import {
  listButton, listItems, mountStrip, setStripWidths,
} from '@testkit/seed/features/designer/center/flowTabStripFixtures'

const TABS = [{ flowId: 'a', name: '서버' }, { flowId: 'b', name: '디자이너 관리' }, { flowId: 'c', name: '채팅' }]

const mountOverflow = (props: Record<string, unknown> = {}) =>
  mountStrip({ tabs: TABS, activeFlowId: 'a', runStates: { c: 'running' }, ...props })

describe('flow tab strip overflow', () => {
  it('shows the list button only while the tabs overflow, outside the tablist', async () => {
    const w = await mountOverflow()
    await setStripWidths(w, 300, 760)
    expect(listButton(w).exists()).toBe(false)
    await setStripWidths(w, 900, 760)
    const button = listButton(w)
    expect(button.exists()).toBe(true)
    expect(button.attributes('aria-label')).toBe('열린 플로우 목록')
    expect(button.attributes('aria-haspopup')).toBe('menu')
    expect(w.get('[data-test="designer-flow-tabs"]').find('[data-test="designer-flow-tab-list-button"]').exists()).toBe(false)
    // Tabs that fit the whole bar hide it again (the button's own width never keeps it shown).
    await setStripWidths(w, 740, 760)
    expect(listButton(w).exists()).toBe(false)
  })

  it('lists every open Flow in tab order, marks the active one and activates the picked one', async () => {
    const w = await mountOverflow()
    await setStripWidths(w, 900, 300)
    await listButton(w).trigger('click')
    await settle(2)
    expect(document.body.querySelector('[data-test="designer-flow-tab-list"]')?.textContent).toContain('열린 플로우 3개')
    const items = listItems()
    expect(items.map((item) => item.dataset.flowId)).toEqual(['a', 'b', 'c'])
    expect(items.map((item) => item.getAttribute('aria-checked'))).toEqual(['true', 'false', 'false'])
    expect(items[2].querySelector('.flow-tab-run.is-running')).not.toBeNull()
    expect(document.activeElement).toBe(items[0])
    items[0].dispatchEvent(new KeyboardEvent('keydown', { key: 'End', bubbles: true }))
    expect(document.activeElement).toBe(items[2])
    items[2].dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true }))
    expect(document.activeElement).toBe(items[0])
    items[1].click()
    await settle()
    expect(w.emitted('activate')).toEqual([['b']])
    expect(listItems()).toHaveLength(0)
  })

  it.each([0, 2])('closes before a capture handler stops propagation (button %s), preserving the outside action', async (button) => {
    const w = await mountOverflow()
    await setStripWidths(w, 900, 300)
    await listButton(w).trigger('click')
    expect(listItems()).toHaveLength(3)
    const card = document.createElement('button')
    document.body.appendChild(card)
    let selected = false
    card.addEventListener('pointerdown', (event) => {
      selected = true
      event.stopImmediatePropagation()
    }, true)
    const event = new MouseEvent('pointerdown', { button, bubbles: true, cancelable: true })
    card.dispatchEvent(event)
    await settle()
    expect(listItems()).toHaveLength(0)
    expect(selected).toBe(true)
    expect(event.defaultPrevented).toBe(false)
  })

  it('does not close on a trigger pointerdown or reopen on its following click', async () => {
    const w = await mountOverflow()
    await setStripWidths(w, 900, 300)
    await listButton(w).trigger('click')
    await listButton(w).trigger('pointerdown')
    expect(listItems()).toHaveLength(3)
    await listButton(w).trigger('click')
    expect(listItems()).toHaveLength(0)
  })

  it('keeps menu pointerdown inside and activates the selected flow on click', async () => {
    const w = await mountOverflow()
    await setStripWidths(w, 900, 300)
    await listButton(w).trigger('click')
    const item = listItems()[1]
    item.dispatchEvent(new MouseEvent('pointerdown', { bubbles: true }))
    await settle()
    expect(listItems()).toHaveLength(3)
    item.click()
    await settle()
    expect(w.emitted('activate')).toEqual([['b']])
    expect(listItems()).toHaveLength(0)
  })

  it('closes an open list when the tabs stop overflowing', async () => {
    const w = await mountOverflow()
    await setStripWidths(w, 900, 300)
    await listButton(w).trigger('click')
    await settle()
    expect(listItems()).toHaveLength(3)
    await setStripWidths(w, 200, 300)
    expect(listButton(w).exists()).toBe(false)
    expect(listItems()).toHaveLength(0)
  })

  it('turns a vertical wheel into a sideways scroll only while overflowing', async () => {
    const w = await mountOverflow()
    const strip = w.get('[data-test="designer-flow-tabs"]').element as HTMLElement
    let left = 0
    Object.defineProperty(strip, 'scrollLeft', { configurable: true, get: () => left, set: (v: number) => { left = v } })
    await setStripWidths(w, 300, 760)
    strip.dispatchEvent(new WheelEvent('wheel', { deltaY: 100, bubbles: true, cancelable: true }))
    expect(left).toBe(0)
    await setStripWidths(w, 900, 300)
    const event = new WheelEvent('wheel', { deltaY: 100, bubbles: true, cancelable: true })
    strip.dispatchEvent(event)
    expect(left).toBe(100)
    expect(event.defaultPrevented).toBe(true)
  })

  it('scrolls the whole active tab (with its ×) into view, not only its name button, while overflowing', async () => {
    const scroll = scrollIntoViewCapture()
    const w = await mountOverflow()
    await setStripWidths(w, 900, 300)
    scroll.calls.length = 0
    await w.setProps({ activeFlowId: 'c' })
    await settle(2)
    const tab = w.get('[data-test="designer-flow-tab"][data-flow-id="c"]').element
    const button = tab.querySelector('[data-test="designer-flow-tab-button"]')
    const close = tab.querySelector('[data-test="designer-flow-tab-close"]')
    expect(close).not.toBeNull()
    expect(scroll.calls.length).toBeGreaterThan(0)
    const last = scroll.calls.at(-1)!
    expect(last.element).toBe(tab)
    expect(last.element).not.toBe(button)
    expect(last.element.contains(close)).toBe(true)
    expect(last.options).toEqual({ block: 'nearest', inline: 'nearest' })
  })
})
