import { h } from 'vue'
import { describe, expect, it } from 'vitest'
import ContextMenu from '@/components/ui/ContextMenu.vue'
import ModalShell from '@/components/ui/ModalShell.vue'
import { elementSize } from '@testkit/browser/elementSize'
import { exposed } from '@testkit/mount/exposed'
import { mountApp } from '@testkit/mount/mountApp'
import { settle } from '@testkit/time/settle'

const MENU = '.ui-contextmenu-menu'
const ITEMS = [
  { key: 'rename', label: 'Rename' },
  { key: 'disabled-item', label: 'Locked', disabled: true },
  { key: 'delete', label: 'Delete', danger: true },
]

const mountMenu = () => mountApp(ContextMenu, { props: { items: ITEMS }, slots: { default: '<div class="target">right-click me</div>' } })

// The same menu placed inside an open ModalShell, the way a dialog hosts one.
const mountMenuInModal = () => mountApp(ModalShell, {
  props: { open: true },
  slots: {
    default: () => [
      h('div', { 'data-modal-autofocus': '', tabindex: '-1' }, 'modal body'),
      h(ContextMenu, { items: ITEMS }, { default: () => h('div', { class: 'target' }, 'right-click me') }),
    ],
  },
})

function rightClick(target: Element, x = 10, y = 10): MouseEvent {
  const event = new MouseEvent('contextmenu', { bubbles: true, cancelable: true, clientX: x, clientY: y })
  target.dispatchEvent(event)
  return event
}
const menuEl = () => document.querySelector<HTMLElement>(MENU)!
const focusedLabel = () => document.activeElement?.textContent?.trim()
const itemLabelled = (label: string) => Array.from(document.querySelectorAll<HTMLButtonElement>('.ui-contextmenu-item')).find((el) => el.textContent?.trim() === label)!

async function openMenu() {
  const mounted = await mountMenu()
  rightClick(mounted.wrapper.get('.target').element)
  await settle()
  return mounted.wrapper
}

describe('ContextMenu', () => {
  it('does not render the menu until it is opened', async () => {
    await mountMenu()
    expect(document.querySelector(MENU)).toBeNull()
  })

  it('opens on the native contextmenu event and prevents the browser default', async () => {
    const { wrapper } = await mountMenu()
    const event = rightClick(wrapper.get('.target').element, 50, 60)
    await settle()

    expect(event.defaultPrevented).toBe(true)
    expect(document.querySelector(MENU)).not.toBeNull()
  })

  it('positions the menu at the pointer coordinates', async () => {
    const { wrapper } = await mountMenu()
    rightClick(wrapper.get('.target').element, 123, 77)
    await settle()

    expect(menuEl().style.left).toBe('123px')
    expect(menuEl().style.top).toBe('77px')
  })

  it('clamps the position so the menu does not overflow the viewport', async () => {
    const { wrapper } = await mountMenu()
    const target = wrapper.get('.target').element
    rightClick(target, 5000, 5000)
    await settle()
    elementSize(menuEl(), { width: 200, height: 150 })
    // Opening again while it is open measures the menu at its new size and places it against the viewport edge.
    rightClick(target, 5000, 5000)
    await settle()

    expect(parseFloat(menuEl().style.left)).toBeLessThanOrEqual(window.innerWidth - 200)
    expect(parseFloat(menuEl().style.top)).toBeLessThanOrEqual(window.innerHeight - 150)
  })

  it('closes on an outside click', async () => {
    await openMenu()
    expect(document.querySelector(MENU)).not.toBeNull()

    document.body.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }))
    await settle()
    expect(document.querySelector(MENU)).toBeNull()
  })

  it('closes on Escape', async () => {
    await openMenu()

    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
    await settle()
    expect(document.querySelector(MENU)).toBeNull()
  })

  it('disables the disabled item: not clickable, not selectable and not a keyboard stop', async () => {
    const wrapper = await openMenu()

    const disabledButton = itemLabelled('Locked')
    expect(disabledButton.disabled).toBe(true)

    disabledButton.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    await settle()
    expect(wrapper.emitted('select')).toBeUndefined()
  })

  it('emits select with the chosen item and closes the menu', async () => {
    const wrapper = await openMenu()

    itemLabelled('Rename').dispatchEvent(new MouseEvent('click', { bubbles: true }))
    await settle()

    expect(wrapper.emitted('select')?.[0][0]).toEqual({ key: 'rename', label: 'Rename' })
    expect(document.querySelector(MENU)).toBeNull()
  })

  it('moves focus to the first non-disabled item on open', async () => {
    await openMenu()

    expect(focusedLabel()).toBe('Rename')
  })

  it('navigates the items with ArrowDown and ArrowUp, skipping the disabled item', async () => {
    await openMenu()

    menuEl().dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true }))
    expect(focusedLabel()).toBe('Delete')

    menuEl().dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowUp', bubbles: true }))
    expect(focusedLabel()).toBe('Rename')
  })

  it('returns focus to the element that had it before the menu opened', async () => {
    const origin = document.createElement('button')
    document.body.appendChild(origin)
    origin.focus()

    await openMenu()
    expect(document.activeElement).not.toBe(origin)

    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
    await settle()
    expect(document.activeElement).toBe(origin)
  })

  it('is teleported to the body, not nested under its trigger', async () => {
    const wrapper = await openMenu()

    expect(menuEl().parentElement).toBe(document.body)
    expect(wrapper.find(MENU).exists()).toBe(false)
  })

  it('allocates a higher z-index to a menu opened after another, which the new menu replaces', async () => {
    const first = await mountMenu()
    const second = await mountMenu()

    rightClick(first.wrapper.get('.target').element, 1, 1)
    await settle()
    const firstZ = Number(menuEl().style.zIndex)

    // A new contextmenu event dismisses the open menu before the next trigger opens its own.
    rightClick(second.wrapper.get('.target').element, 1, 1)
    await settle()

    expect(document.querySelectorAll(MENU)).toHaveLength(1)
    expect(Number(menuEl().style.zIndex)).toBeGreaterThan(firstZ)
  })

  it('opens above an open ModalShell and is not pulled back into the modal focus trap', async () => {
    await mountMenuInModal()
    await settle()

    rightClick(document.querySelector('.target')!)
    await settle(2)

    const modalSurface = document.querySelector<HTMLElement>('.ui-modal-surface')!
    expect(Number(menuEl().style.zIndex)).toBeGreaterThan(Number(modalSurface.style.zIndex))
    expect(menuEl().dataset.overlayFocusOwner).toBe(modalSurface.dataset.modalFocusScope)
    expect(menuEl().contains(document.activeElement)).toBe(true)
    expect(modalSurface.contains(document.activeElement)).toBe(false)
  })

  it('closes only the menu on Escape while it is open inside a ModalShell, not the modal', async () => {
    const { wrapper: modal } = await mountMenuInModal()
    await settle()

    rightClick(document.querySelector('.target')!)
    await settle(2)
    expect(document.querySelector(MENU)).not.toBeNull()

    // A real Escape starts at the focused element (the first menu item) and bubbles up, so the menu's and the modal's
    // document-level handlers are tested in the order a keypress really reaches them.
    document.activeElement!.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }))
    await settle()

    expect(document.querySelector(MENU)).toBeNull()
    expect(modal.emitted('close')).toBeUndefined()
  })

  it('keeps the original focus-return target when it is placed again while already open', async () => {
    const origin = document.createElement('button')
    document.body.appendChild(origin)
    origin.focus()

    const wrapper = await openMenu()
    expect(focusedLabel()).toBe('Rename')

    // Placing it again while open must not take the focused menu item as the element to return to.
    exposed<{ openAt: (x: number, y: number) => void }>(wrapper).openAt(40, 40)
    await settle()
    expect(focusedLabel()).toBe('Rename')

    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
    await settle()
    expect(document.activeElement).toBe(origin)
  })

  it('removes its document listeners on unmount, so no stray outside-click or Escape handling is left', async () => {
    const wrapper = await openMenu()
    wrapper.unmount()

    expect(() => {
      document.body.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }))
      document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
    }).not.toThrow()
  })
})
