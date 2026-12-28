import { describe, expect, it } from 'vitest'
import i18n from '@shared/i18n'
import ModelessShell from '@/components/ui/ModelessShell.vue'
import { modelessTaskbarHeight, modelessWindows } from '@/core/overlay/modelessRegistry'
import { viewportSize } from '@testkit/browser/viewportSize'
import { mountApp } from '@testkit/mount/mountApp'
import { drag } from '@testkit/seed/components/ui/mouseDrag'
import { settle } from '@testkit/time/settle'

// The panel is teleported to <body>, so everything is looked up on the document.
function mountPanel(props: Record<string, unknown> = {}, locale?: 'ko' | 'en' | 'ja') {
  return mountApp(ModelessShell, {
    props: { open: true, title: 'Panel', initialX: 100, initialY: 100, initialWidth: 400, initialHeight: 300, ...props },
    slots: { default: '<div class="panel-body">content</div>' },
    locale,
  })
}
const panelEl = () => document.querySelector<HTMLElement>('.ui-modeless-panel')!
const titlebar = () => document.querySelector<HTMLElement>('.ui-modeless-titlebar')!
const bodyEl = () => document.querySelector<HTMLElement>('.ui-modeless-body')!
const actionButton = (index: number) => document.querySelectorAll<HTMLElement>('.ui-modeless-titlebar-actions button')[index]
const clickButton = (index: number) => actionButton(index).dispatchEvent(new MouseEvent('click', { bubbles: true }))

describe('ModelessShell', () => {
  it('renders no backdrop element, so the background stays interactive', async () => {
    await mountPanel()

    expect(document.querySelector('.ui-modal-overlay')).toBeNull()
    expect(document.querySelector('.ui-modeless-panel')).not.toBeNull()
  })

  it('positions itself from the initial x, y, width and height props', async () => {
    await mountPanel()

    expect(panelEl().style.left).toBe('100px')
    expect(panelEl().style.top).toBe('100px')
    expect(panelEl().style.width).toBe('400px')
  })

  it('drags by its title bar and updates its position', async () => {
    await mountPanel()

    drag(titlebar(), { x: 200, y: 200 }, { x: 250, y: 240 })
    await settle()

    expect(panelEl().style.left).toBe('150px')
    expect(panelEl().style.top).toBe('140px')
  })

  it('does not drag when draggable is false', async () => {
    await mountPanel({ draggable: false })

    drag(titlebar(), { x: 200, y: 200 }, { x: 250, y: 240 })
    await settle()

    expect(panelEl().style.left).toBe('100px')
  })

  it('is closed neither by its button nor by Escape while closing is disabled', async () => {
    const { wrapper } = await mountPanel({ closeDisabled: true })
    const close = document.querySelector<HTMLButtonElement>('[data-modeless-action="close"]')!
    expect(close.disabled).toBe(true)
    panelEl().dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
    expect(wrapper.emitted('close')).toBeUndefined()

    await wrapper.setProps({ closeDisabled: false })
    close.click()
    expect(wrapper.emitted('close')).toHaveLength(1)
  })

  it('clamps the position so the panel cannot fully leave the viewport', async () => {
    await mountPanel()

    drag(titlebar(), { x: 0, y: 0 }, { x: -5000, y: -5000 })
    await settle()

    expect(parseFloat(panelEl().style.top)).toBeGreaterThanOrEqual(0)
    expect(parseFloat(panelEl().style.left)).toBeGreaterThan(-400)
  })

  it('clamps an initial position that starts off-screen back into the viewport when opened', async () => {
    const { wrapper } = await mountApp(ModelessShell, {
      props: { open: false, title: 'Panel', initialX: 5000, initialY: 5000, initialWidth: 400, initialHeight: 300 },
    })
    await wrapper.setProps({ open: true })
    await settle()

    expect(parseFloat(panelEl().style.left)).toBeLessThan(5000)
    expect(parseFloat(panelEl().style.top)).toBeLessThan(5000)
  })

  it('clamps the position again when the viewport shrinks while the panel is open', async () => {
    await mountPanel({ initialX: 900, initialY: 100, initialWidth: 400 })
    expect(panelEl().style.left).toBe('900px')

    viewportSize(500, window.innerHeight)
    window.dispatchEvent(new Event('resize'))
    await settle()

    expect(parseFloat(panelEl().style.left)).toBeLessThanOrEqual(500 - 80)
  })

  it('resizes by the resize handle, bounded by minWidth and minHeight', async () => {
    await mountPanel({ minWidth: 240, minHeight: 160 })
    const handle = document.querySelector<HTMLElement>('.ui-modeless-resize-handle')!

    drag(handle, { x: 500, y: 400 }, { x: 400, y: 300 })
    await settle()
    expect(panelEl().style.width).toBe('300px')
    expect(panelEl().style.height).toBe('200px')

    // Shrink far past the minimum.
    drag(handle, { x: 400, y: 300 }, { x: -1000, y: -1000 })
    await settle()
    expect(panelEl().style.width).toBe('240px')
    expect(panelEl().style.height).toBe('160px')
  })

  it('takes the whole screen of a desktop only while asked to, and then goes back to its place', async () => {
    const { wrapper } = await mountPanel({ fillScreen: true })
    expect(panelEl().classList.contains('is-fullscreen')).toBe(true)
    expect([panelEl().style.left, panelEl().style.width]).toEqual(['', ''])
    expect(document.querySelector('.ui-modeless-resize-handle')).toBeNull()

    await wrapper.setProps({ fillScreen: false })
    expect(panelEl().classList.contains('is-fullscreen')).toBe(false)
    expect([panelEl().style.left, panelEl().style.width]).toEqual(['100px', '400px'])
  })

  it('minimizes and restores, hiding the body while minimized', async () => {
    await mountPanel()

    expect(bodyEl().style.display).not.toBe('none')
    clickButton(0)
    await settle()
    expect(panelEl().classList.contains('is-minimized')).toBe(true)
    expect(bodyEl().style.display).toBe('none')

    clickButton(0)
    await settle()
    expect(panelEl().classList.contains('is-minimized')).toBe(false)
    expect(bodyEl().style.display).not.toBe('none')
  })

  it('follows a controlled minimized prop and reports every toggle', async () => {
    const { wrapper } = await mountPanel({ minimized: true })
    expect(panelEl().classList.contains('is-minimized')).toBe(true)

    clickButton(0)
    await settle()
    expect(wrapper.emitted('update:minimized')).toEqual([[false]])
    // Controlled: the caller has not applied the change yet, so the shell stays minimized.
    expect(panelEl().classList.contains('is-minimized')).toBe(true)

    await wrapper.setProps({ minimized: false })
    expect(panelEl().classList.contains('is-minimized')).toBe(false)
    await wrapper.setProps({ minimized: true })
    expect(panelEl().classList.contains('is-minimized')).toBe(true)
  })

  it('still reports toggles while uncontrolled', async () => {
    const { wrapper } = await mountPanel()

    clickButton(0)
    await settle()

    expect(wrapper.emitted('update:minimized')).toEqual([[true]])
  })

  it('emits close when the close control is used', async () => {
    const { wrapper } = await mountPanel()

    clickButton(1)
    await settle()

    expect(wrapper.emitted('close')).toHaveLength(1)
  })

  it('does not trap Tab focus, by design', async () => {
    await mountPanel()

    const event = new KeyboardEvent('keydown', { key: 'Tab', bubbles: true, cancelable: true })
    panelEl().dispatchEvent(event)

    expect(event.defaultPrevented).toBe(false)
  })

  it('keeps the base screen interactive: focus outside the panel is left alone while it is open', async () => {
    const outside = document.createElement('button')
    outside.className = 'outside-btn'
    document.body.appendChild(outside)

    await mountPanel()
    outside.focus()

    expect(document.activeElement).toBe(outside)
  })

  it('brings itself to the front on mousedown, above a panel opened after it', async () => {
    await mountPanel()
    await mountPanel()
    const first = document.querySelectorAll<HTMLElement>('.ui-modeless-panel')[0]
    const second = document.querySelectorAll<HTMLElement>('.ui-modeless-panel')[1]
    const before = Number(first.style.zIndex)

    first.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }))
    await settle()

    expect(Number(first.style.zIndex)).toBeGreaterThan(before)
    expect(Number(first.style.zIndex)).toBeGreaterThan(Number(second.style.zIndex))
  })

  it('keeps the old title bar outside the Designer, never hides a minimized window and unregisters on unmount', async () => {
    const { wrapper } = await mountPanel()
    await settle()
    clickButton(0)
    await settle()

    expect(modelessTaskbarHeight.value).toBe(0)
    expect(panelEl().style.display).not.toBe('none')
    expect(modelessWindows.value).toHaveLength(1)

    wrapper.unmount()
    expect(modelessWindows.value).toHaveLength(0)
  })
})

// The shell's own controls are named in the app's current language, follow a switch while the window stays open, and an
// explicit label given by the caller wins over that default.
describe('ModelessShell control names', () => {
  const setLocale = (locale: string) => { (i18n.global.locale as unknown as { value: string }).value = locale }
  const control = (action: string) => document.querySelector<HTMLButtonElement>(`[data-modeless-action="${action}"]`)

  it.each([
    ['ko', '최소화', '복원', '닫기'],
    ['ja', '最小化', '元に戻す', '閉じる'],
    ['en', 'Minimize', 'Restore', 'Close'],
  ] as const)('names minimize, restore and close in %s', async (locale, minimize, restore, close) => {
    await mountPanel({}, locale)
    expect(control('minimize')?.getAttribute('aria-label')).toBe(minimize)
    expect(control('close')?.getAttribute('aria-label')).toBe(close)

    control('minimize')!.click()
    await settle()
    expect(panelEl().classList.contains('is-minimized')).toBe(true)
    expect(control('restore')?.getAttribute('aria-label')).toBe(restore)
  })

  it('follows a language switch while the window stays open, keeping its state and its icons', async () => {
    const { wrapper } = await mountPanel({}, 'ko')
    control('minimize')!.click()
    await settle()

    setLocale('ja')
    await settle()

    expect(control('restore')?.getAttribute('aria-label')).toBe('元に戻す')
    expect(control('close')?.getAttribute('aria-label')).toBe('閉じる')
    expect(panelEl().classList.contains('is-minimized')).toBe(true)
    expect(control('restore')?.textContent?.trim()).toBe('□')
    expect(control('close')?.textContent?.trim()).toBe('×')
    control('close')!.click()
    expect(wrapper.emitted('close')).toHaveLength(1)
  })

  it('lets an explicit label win over the localized default', async () => {
    await mountPanel({ minimizeLabel: 'Fold window', restoreLabel: 'Unfold window', closeLabel: 'Dismiss window' }, 'ja')
    expect(control('minimize')?.getAttribute('aria-label')).toBe('Fold window')
    expect(control('close')?.getAttribute('aria-label')).toBe('Dismiss window')

    control('minimize')!.click()
    await settle()
    expect(control('restore')?.getAttribute('aria-label')).toBe('Unfold window')
  })
})
