import { h } from 'vue'
import { describe, expect, it } from 'vitest'
import Dropdown from '@/components/ui/Dropdown.vue'
import { allocateOverlayZIndex } from '@/core/overlay/zIndex'
import { elementSize } from '@testkit/browser/elementSize'
import { mountApp } from '@testkit/mount/mountApp'
import { settle } from '@testkit/time/settle'

const MENU = '.ui-dropdown-menu'

// The caller wires the scoped `toggle` and `triggerAttrs` onto its own trigger element. The menu is teleported to
// <body>, so it is looked up on the document rather than inside the mounted wrapper.
function mountDropdown(props: { align?: 'start' | 'end' } = {}) {
  return mountApp(Dropdown, {
    props,
    slots: {
      trigger: (scope: { toggle: () => void; triggerAttrs: Record<string, string> }) =>
        h('button', { class: 'trigger', ...scope.triggerAttrs, onClick: scope.toggle }, 'Open'),
      default: () => [
        h('button', { role: 'menuitem', class: 'item-a' }, 'A'),
        h('button', { role: 'menuitem', class: 'item-b' }, 'B'),
      ],
    },
  })
}

function menuZIndex(): number {
  const menu = document.querySelector<HTMLElement>(MENU)
  expect(menu).not.toBeNull()
  return Number(menu!.style.zIndex)
}

describe('Dropdown', () => {
  it('opens the menu on a single trigger click via the scoped toggle and closes on a second click', async () => {
    const { wrapper } = await mountDropdown()

    expect(wrapper.find('.trigger').exists()).toBe(true)
    expect(document.querySelector(MENU)).toBeNull()

    await wrapper.get('.trigger').trigger('click')
    expect(document.querySelector(MENU)).not.toBeNull()
    expect(document.querySelectorAll('.item-a')).toHaveLength(1)

    await wrapper.get('.trigger').trigger('click')
    expect(document.querySelector(MENU)).toBeNull()
  })

  it('closes on outside click', async () => {
    const { wrapper } = await mountDropdown()
    await wrapper.get('.trigger').trigger('click')
    expect(document.querySelector(MENU)).not.toBeNull()

    document.body.dispatchEvent(new MouseEvent('pointerdown', { bubbles: true }))
    await settle()

    expect(document.querySelector(MENU)).toBeNull()
  })

  it('closes on Escape and returns focus to the trigger', async () => {
    const { wrapper } = await mountDropdown()
    await wrapper.get('.trigger').trigger('click')
    expect(document.querySelector(MENU)).not.toBeNull()

    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
    await settle()

    expect(document.querySelector(MENU)).toBeNull()
    expect(document.activeElement).toBe(wrapper.get('.trigger').element)
  })

  it('moves focus into the first menu item on open', async () => {
    const { wrapper } = await mountDropdown()
    await wrapper.get('.trigger').trigger('click')
    await settle()

    expect(document.activeElement?.className).toBe('item-a')
  })

  it('carries no Project, Git or AI menu content of its own, so items come entirely from the slot', async () => {
    const { wrapper } = await mountDropdown()
    expect(wrapper.find('.trigger').exists()).toBe(true)
    expect(Object.keys(wrapper.props())).toEqual(['align'])
  })

  it.each([
    { align: undefined, left: '150px', transform: 'translateX(-100%)' },
    { align: 'end', left: '150px', transform: 'translateX(-100%)' },
    { align: 'start', left: '100px', transform: '' },
  ] as const)('lines the menu up with the trigger edge for align $align', async ({ align, left, transform }) => {
    const { wrapper } = await mountDropdown({ align })
    elementSize(wrapper.get('.trigger').element, { left: 100, top: 20, width: 50, height: 22 })

    await wrapper.get('.trigger').trigger('click')

    const menu = document.querySelector<HTMLElement>(MENU)!
    expect(menu.style.left).toBe(left)
    expect(menu.style.top).toBe('48px')
    expect(menu.style.transform).toBe(transform)
  })

  it('does not double-toggle when the caller binds the scoped toggle directly to the trigger click', async () => {
    const { wrapper } = await mountDropdown()

    // A single click bubbles from the button through the wrapper span. If the wrapper also listened for click,
    // toggle would run twice and the menu would be closed again in the same tick.
    await wrapper.get('.trigger').trigger('click')
    expect(document.querySelector(MENU)).not.toBeNull()
  })

  it('exposes aria-haspopup and aria-expanded on the trigger via the scoped slot', async () => {
    const { wrapper } = await mountDropdown()

    const trigger = wrapper.get('.trigger')
    expect(trigger.attributes('aria-haspopup')).toBe('menu')
    expect(trigger.attributes('aria-expanded')).toBe('false')

    await trigger.trigger('click')
    expect(wrapper.get('.trigger').attributes('aria-expanded')).toBe('true')
  })

  it('opens above an overlay window that was allocated before it', async () => {
    const { wrapper } = await mountDropdown()
    const windowZ = allocateOverlayZIndex()

    await wrapper.get('.trigger').trigger('click')

    expect(menuZIndex()).toBeGreaterThan(windowZ)
  })

  it('takes a fresh z-index on every open so it re-lands above a window brought to front meanwhile', async () => {
    const { wrapper } = await mountDropdown()

    await wrapper.get('.trigger').trigger('click')
    const firstZ = menuZIndex()
    await wrapper.get('.trigger').trigger('click')
    expect(document.querySelector(MENU)).toBeNull()

    const windowZ = allocateOverlayZIndex()
    expect(windowZ).toBeGreaterThan(firstZ)

    await wrapper.get('.trigger').trigger('click')
    expect(menuZIndex()).toBeGreaterThan(windowZ)
  })
})
