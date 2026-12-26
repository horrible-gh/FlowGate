import { h } from 'vue'
import { describe, expect, it, onTestFinished } from 'vitest'
import ModalShell from '@/components/ui/ModalShell.vue'
import { removeModelessTaskbar, setModelessTaskbar } from '@/core/overlay/modelessRegistry'
import { PaneScope } from '@/core/overlay/panes'
import { mountApp } from '@testkit/mount/mountApp'
import { settle } from '@testkit/time/settle'

const OVERLAY = '.ui-modal-overlay'
const SURFACE = '.ui-modal-surface'

// The content is teleported to <body>, so it is looked up on the document rather than inside the mounted wrapper.
function mountModal(props: Record<string, unknown> = {}, slots: Record<string, unknown> = {}) {
  return mountApp(ModalShell, {
    props: { open: true, ...props },
    slots: {
      header: (scope: { titleId: string }) => h('h2', { id: scope.titleId }, 'Title'),
      default: () => [h('button', { class: 'field-a' }, 'A'), h('button', { class: 'field-b' }, 'B')],
      ...slots,
    },
  })
}
const surfaceEl = (index = 0) => document.querySelectorAll<HTMLElement>(SURFACE)[index]
const escape = () => document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
const click = (target: Element, type: 'mousedown' | 'mouseup') => target.dispatchEvent(new MouseEvent(type, { bubbles: true }))

describe('ModalShell', () => {
  it('renders nothing when closed and teleports the surface to the body when open', async () => {
    const { wrapper } = await mountApp(ModalShell, { props: { open: false } })
    expect(document.querySelector(OVERLAY)).toBeNull()

    await wrapper.setProps({ open: true })
    expect(document.querySelector(OVERLAY)).not.toBeNull()
    expect(document.querySelector(SURFACE)).not.toBeNull()
  })

  it('carries the required dialog ARIA contract', async () => {
    await mountModal()

    expect(surfaceEl().getAttribute('role')).toBe('dialog')
    expect(surfaceEl().getAttribute('aria-modal')).toBe('true')
  })

  it('connects aria-labelledby to the title id its header slot received', async () => {
    await mountModal()
    await settle()

    const titleId = surfaceEl().getAttribute('aria-labelledby')
    expect(titleId).toBeTruthy()
    expect(document.getElementById(titleId as string)?.textContent).toBe('Title')
  })

  it('applies the requested size class', async () => {
    await mountModal({ size: 'lg' })

    expect(surfaceEl().classList.contains('ui-modal-surface--lg')).toBe(true)
  })

  it('closes on Escape when closeOnEscape is true, which is the default', async () => {
    const { wrapper } = await mountModal()
    escape()
    await settle()

    expect(wrapper.emitted('close')).toEqual([['escape']])
  })

  it('does not close on Escape when closeOnEscape is false', async () => {
    const { wrapper } = await mountModal({ closeOnEscape: false })
    escape()
    await settle()

    expect(wrapper.emitted('close')).toBeUndefined()
  })

  it('does not close on a backdrop click by default, because closeOnBackdrop is opt-in', async () => {
    const { wrapper } = await mountModal()
    const overlay = document.querySelector(OVERLAY)!
    click(overlay, 'mousedown')
    click(overlay, 'mouseup')
    await settle()

    expect(wrapper.emitted('close')).toBeUndefined()
  })

  it('closes on a backdrop click when closeOnBackdrop is true', async () => {
    const { wrapper } = await mountModal({ closeOnBackdrop: true })
    // dispatchEvent makes the overlay itself the event target, as a click on the backdrop does.
    const overlay = document.querySelector(OVERLAY)!
    click(overlay, 'mousedown')
    click(overlay, 'mouseup')
    await settle()

    expect(wrapper.emitted('close')).toEqual([['backdrop']])
  })

  it('does not close on the backdrop when a press that started inside the surface is released on the overlay', async () => {
    const { wrapper } = await mountModal({ closeOnBackdrop: true })
    click(surfaceEl(), 'mousedown')
    click(document.querySelector(OVERLAY)!, 'mouseup')
    await settle()

    expect(wrapper.emitted('close')).toBeUndefined()
  })

  it('moves the initial focus to the first focusable element inside the surface on open', async () => {
    await mountModal()
    await settle()

    expect(document.activeElement?.className).toBe('field-a')
  })

  it('honours an explicit autofocus target over the first focusable element', async () => {
    await mountModal({}, {
      default: () => h('div', [
        h('button', { class: 'field-a' }, 'A'),
        h('button', { class: 'field-b', 'data-modal-autofocus': '' }, 'B'),
      ]),
    })
    await settle()

    expect(document.activeElement?.className).toBe('field-b')
  })

  it('traps Tab inside the surface, wrapping from the last field back to the first', async () => {
    await mountModal()
    await settle()

    document.querySelector<HTMLElement>('.field-b')!.focus()
    surfaceEl().dispatchEvent(new KeyboardEvent('keydown', { key: 'Tab', bubbles: true, cancelable: true }))

    expect(document.activeElement?.className).toBe('field-a')
  })

  it('traps Shift+Tab inside the surface, wrapping from the first field back to the last', async () => {
    await mountModal()
    await settle()

    document.querySelector<HTMLElement>('.field-a')!.focus()
    surfaceEl().dispatchEvent(new KeyboardEvent('keydown', { key: 'Tab', shiftKey: true, bubbles: true, cancelable: true }))

    expect(document.activeElement?.className).toBe('field-b')
  })

  it('mints unique ids across two modals open at the same time', async () => {
    await mountModal()
    await mountModal()
    await settle()

    expect(document.querySelectorAll(SURFACE)).toHaveLength(2)
    const first = surfaceEl(0).getAttribute('aria-labelledby')
    const second = surfaceEl(1).getAttribute('aria-labelledby')
    expect(first).toBeTruthy()
    expect(second).toBeTruthy()
    expect(first).not.toBe(second)
  })

  it('keeps the body scroll locked while a later-opened modal stays open, even if the first-opened one closes first', async () => {
    const { wrapper: first } = await mountModal()
    await settle()
    const { wrapper: second } = await mountModal()
    await settle()
    expect(document.body.style.overflow).toBe('hidden')

    await first.setProps({ open: false })
    await settle()
    expect(document.body.style.overflow).toBe('hidden')

    await second.setProps({ open: false })
    await settle()
    expect(document.body.style.overflow).toBe('')
  })

  it('lets only the topmost modal handle Escape when two are open at once', async () => {
    const { wrapper: first } = await mountModal()
    await settle()
    const { wrapper: second } = await mountModal()
    await settle()

    escape()
    await settle()

    expect(second.emitted('close')).toEqual([['escape']])
    expect(first.emitted('close')).toBeUndefined()
  })

  it('lets only the topmost modal pull stray focus back into itself when two are open', async () => {
    const outside = document.createElement('button')
    outside.className = 'outside-trigger'
    document.body.appendChild(outside)

    await mountModal()
    await settle()
    await mountModal()
    await settle()

    outside.focus()
    await settle()

    expect(surfaceEl(1).contains(document.activeElement)).toBe(true)
  })

  it('returns focus to the trigger element once closed', async () => {
    const trigger = document.createElement('button')
    trigger.className = 'trigger'
    document.body.appendChild(trigger)
    trigger.focus()

    const { wrapper } = await mountApp(ModalShell, { props: { open: false } })
    await wrapper.setProps({ open: true })
    await settle()
    expect(document.activeElement).not.toBe(trigger)

    await wrapper.setProps({ open: false })
    await settle()
    expect(document.activeElement).toBe(trigger)
  })

  it('pulls focus back from an unrelated overlay even when it has a higher z-index', async () => {
    await mountModal()
    await settle()
    const unrelated = document.createElement('button')
    unrelated.className = 'unrelated-overlay-action'
    unrelated.style.zIndex = String(Number(surfaceEl().style.zIndex) + 100)
    document.body.appendChild(unrelated)

    unrelated.focus()
    await settle()

    expect(surfaceEl().contains(document.activeElement)).toBe(true)
    expect(document.activeElement).not.toBe(unrelated)
  })

  // [pane, the overlay's own bottom edge, whether the taskbar keeps the focus]
  it.each([['settings', '50px', true], ['designer', '', false]] as const)('tabOnly in the %s tab', async (pane, bottom, free) => {
    const taskbar = Symbol('taskbar')
    setModelessTaskbar(taskbar, 50)
    const bar = document.createElement('div')
    bar.dataset.workspaceBar = ''
    const tab = bar.appendChild(document.createElement('button'))
    document.body.appendChild(bar)
    onTestFinished(() => { removeModelessTaskbar(taskbar); bar.remove() })
    await mountApp({ render: () => h(PaneScope, { pane }, () => h(ModalShell, { open: true, tabOnly: true }, () => h('button', 'A'))) })
    await settle()
    expect(document.querySelector<HTMLElement>(OVERLAY)!.style.bottom).toBe(bottom)

    tab.focus()
    await settle()
    expect(document.activeElement === tab).toBe(free)
  })
})
