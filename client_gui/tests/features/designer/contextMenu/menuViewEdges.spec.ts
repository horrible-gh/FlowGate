import { afterEach, describe, expect, it, vi } from 'vitest'
import { nextTick } from 'vue'
import type { VueWrapper } from '@vue/test-utils'
import { openContextMenu } from '@/features/designer/contextMenu/entry'
import { menuPosition, submenuPosition } from '@/features/designer/contextMenu/position'
import { makeMenu, action } from '@/features/designer/contextMenu/model'
import { canvasMenu } from '@/features/designer/contextMenu/canvasMenu'
import { elementSize } from '@testkit/browser/elementSize'
import {
  arrangeChoices, connectedNow, definitions, modelFor, targets,
} from '@testkit/seed/features/designer/contextMenu/menuFixtures'
import { button, key, menu, openMenu, q } from '@testkit/seed/features/designer/contextMenu/menuView'
import { settle } from '@testkit/time/settle'

let wrapper: VueWrapper | null = null
const cleanup: (() => void)[] = []
afterEach(() => {
  wrapper?.unmount(); wrapper = null
  cleanup.splice(0).forEach((fn) => fn())
})
async function setup(model = modelFor(targets[5])) {
  const opened = await openMenu(model)
  wrapper = opened.wrapper
  return opened
}

describe('Designer context menu view: lifecycle, placement and wording', () => {
  it('tears down listeners and closes on unmount without leaving Escape ownership', async () => {
    const { host, trigger } = await setup()
    wrapper!.unmount(); wrapper = null
    expect(host.current.value).toBeNull()
    expect(document.activeElement).toBe(trigger)
    const bubble = vi.fn()
    document.addEventListener('keydown', bubble)
    cleanup.push(() => document.removeEventListener('keydown', bubble))
    await key('Escape')
    expect(bubble).toHaveBeenCalledTimes(1)
  })
  it('does not steal focus from a closed or replaced session during positioning', async () => {
    const { host, trigger } = await setup()
    host.open(modelFor(targets[3]), { x: 1, y: 1 })
    host.close()
    await settle()
    expect(document.activeElement).toBe(trigger)
    expect(document.querySelector('[data-level="0"]')).toBeNull()
  })
  it.each(['input', 'textarea', 'select', 'editable', 'editable-child', 'plaintext'])('preserves native menu in %s', async (kind) => {
    const { host } = await setup()
    host.close()
    const el = document.createElement(['input', 'textarea', 'select'].includes(kind) ? kind : 'div')
    if (kind.startsWith('editable') || kind === 'plaintext') el.setAttribute('contenteditable', kind === 'plaintext' ? 'plaintext-only' : 'true')
    if (kind === 'editable-child') el.append(document.createElement('span'))
    document.body.append(el)
    const event = new MouseEvent('contextmenu', { bubbles: true, cancelable: true })
    el.addEventListener('contextmenu', (e) => openContextMenu(e, host, modelFor(targets[5])))
    ;(el.firstElementChild ?? el).dispatchEvent(event)
    expect(event.defaultPrevented).toBe(false)
    expect(host.current.value).toBeNull()
  })
  // A multi-selection / blank Canvas menu is never empty; an empty model (no item, or only run items not connected)
  // still opens nothing and the outer Canvas does not take the same event over.
  it('does not consume empty/excluded targets or fall back from an empty inner model to the outer canvas', async () => {
    const { host } = await setup()
    host.close()
    const e = new MouseEvent('contextmenu', { cancelable: true })
    expect(openContextMenu(e, host, makeMenu(targets[8], []))).toBe(false)
    expect(openContextMenu(e, host, modelFor(targets[6], connectedNow))).toBe(false)
    expect(e.defaultPrevented).toBe(false)
    expect(host.current.value).toBeNull()
    const runOnly = new MouseEvent('contextmenu', { cancelable: true })
    expect(openContextMenu(runOnly, host, makeMenu(targets[7], [action('node.run.holdSet', '', '⏸')], []))).toBe(false)
    expect(runOnly.defaultPrevented).toBe(false)
    for (const _excluded of ['minimap', 'palette-blank']) {
      const event = new MouseEvent('contextmenu', { cancelable: true })
      expect(openContextMenu(event, host, null)).toBe(false)
      expect(event.defaultPrevented).toBe(false)
    }
  })
  it('measures panels and positions a submenu left when near the right boundary', async () => {
    elementSize(HTMLElement.prototype, { left: 0, top: 0, width: 190, height: 240 })
    const { host } = await setup(modelFor(targets[3]))
    host.open(modelFor(targets[3]), { x: window.innerWidth, y: window.innerHeight })
    await settle()
    elementSize(button('folder.git'), { left: 800, top: 80, width: 190, height: 30 })
    expect(parseFloat(menu().style.left)).toBe(window.innerWidth - 198)
    expect(parseFloat(menu().style.top)).toBe(window.innerHeight - 248)
    button('folder.git').click()
    await settle()
    expect(parseFloat(q('[data-level="1"]').style.left)).toBe(606)
  })
  it.each([[0, 0], [1000, 0], [0, 800], [1000, 800], [-50, -60]])('clamps viewport corner %j', (x, y) => {
    const pos = menuPosition({ x, y }, { width: 190, height: 260 }, { width: 1000, height: 800 })
    expect(pos.x).toBeGreaterThanOrEqual(8); expect(pos.y).toBeGreaterThanOrEqual(8)
    expect(pos.x + 190).toBeLessThanOrEqual(992); expect(pos.y + 260).toBeLessThanOrEqual(792)
  })
  it('places the submenu on the right when it fits, and clamps the left edge too', () => {
    expect(submenuPosition({ left: 10, right: 200, top: 50 }, { width: 190, height: 260 }, { width: 1000, height: 800 })).toEqual({ x: 204, y: 50 })
    expect(submenuPosition({ left: 10, right: 200, top: 50 }, { width: 190, height: 260 }, { width: 300, height: 800 })).toEqual({ x: 8, y: 50 })
  })

  // Items awaiting integration or unimplemented are shown in place with the disabled look; the reason is the tooltip and
  // the accessible description only (ko / en / ja), and they never request.
  it.each([
    ['ko', '연결 예정', '미구현'], ['en', 'Coming soon', 'Not implemented'], ['ja', '接続予定', '未実装'],
  ] as const)('an unconnected item says why in %s (tooltip + aria-describedby) and requests nothing', async (locale, planned, unimplemented) => {
    const { i18n } = await setup(modelFor(targets[2], connectedNow))
    i18n.global.locale.value = locale
    await nextTick()
    for (const [name, text] of [['flow.rename', planned], ['flow.delete', planned]] as const) {
      const entry = button(name)
      expect(entry.getAttribute('aria-disabled')).toBe('true')
      expect(entry.title).toBe(text)
      const described = document.getElementById(entry.getAttribute('aria-describedby')!)!
      expect(described.textContent).toBe(text)
      expect(described.hidden).toBe(true)
      expect(entry.textContent).not.toContain(text)
    }
    wrapper!.unmount(); wrapper = null
    // Project info is gone, so the unimplemented example is the card menu's detail item.
    const second = await setup(modelFor(targets[7], connectedNow))
    second.i18n.global.locale.value = locale
    await nextTick()
    expect(button('node.detail').title).toBe(unimplemented)
    expect(button('node.delete').title).toBe('')
    expect(button('node.delete').hasAttribute('aria-describedby')).toBe(false)
    button('node.detail').focus()
    button('node.detail').click()
    await key(' ')
    await key('Enter')
    expect(wrapper!.emitted('request')).toBeUndefined()
    expect(second.host.current.value).not.toBeNull()
  })
  it('draws the mockup cells: icon column, label, arrow only on a submenu, danger and disabled classes', async () => {
    await setup(modelFor(targets[4], connectedNow))
    const cells = (name: string) => Array.from(button(name).children).map((cell) => cell.className)
    expect(cells('file.open')).toEqual(['designer-context-icon', 'designer-context-label'])
    expect(cells('file.git')).toEqual(['designer-context-icon', 'designer-context-label', 'designer-context-arrow'])
    expect(button('file.git').querySelector('.designer-context-arrow')!.textContent).toBe('›')
    expect(button('file.delete').classList.contains('danger')).toBe(true)
    expect(button('file.delete').getAttribute('aria-disabled')).toBe('true')
    expect(menu().querySelectorAll('.designer-context-separator')).toHaveLength(2)
    expect(Array.from(menu().querySelectorAll('[role="menuitem"]')).map((entry) => entry.querySelector('.designer-context-icon')!.textContent))
      .toEqual(['↗', '✎', '↓', '⑂', '×'])
  })
  it('a linked Git parent opens its submenu of disabled children; a separator inside a submenu is skipped by the keys', async () => {
    await setup(modelFor(targets[4], connectedNow))
    button('file.git').focus()
    await key('ArrowRight')
    const sub = q('[data-level="1"]')
    expect(Array.from(sub.querySelectorAll('[role="menuitem"]')).map((entry) => [entry.getAttribute('data-key'), entry.getAttribute('aria-disabled'), (entry as HTMLElement).title]))
      .toEqual([['file.git.changes', 'true', '연결 예정'], ['file.git.revert', 'true', '미구현'], ['file.git.history', 'true', '미구현']])
    expect(document.activeElement).toBe(button('file.git.changes'))
    button('file.git.revert').click()
    await key('Enter')
    expect(wrapper!.emitted('request')).toBeUndefined()
    wrapper!.unmount(); wrapper = null
    const model = canvasMenu({ target: targets[6] as never, connected: connectedNow, definitions, arrange: arrangeChoices((c) => c.startsWith('edit.distribute-')),
      available: { editable: true, hasSaveTarget: true, canSelectAll: true, graphReady: true } })
    await setup(model)
    button('canvas.arrange').focus()
    await key('ArrowRight')
    const panel = q('[data-level="1"]')
    expect(panel.querySelectorAll('[role="separator"]')).toHaveLength(2)
    expect(document.activeElement).toBe(button('canvas.arrange:edit.align-left'))
    await key('End')
    expect(document.activeElement).toBe(button('canvas.arrange:edit.distribute-vertical'))
    await key('ArrowUp'); await key('ArrowUp')
    expect(document.activeElement).toBe(button('canvas.arrange:edit.align-bottom'))
    await key('Enter')
    expect(wrapper!.emitted('request')).toEqual([[{ command: 'canvas.arrange', target: targets[6], arrange: 'edit.align-bottom' }]])
  })
})
