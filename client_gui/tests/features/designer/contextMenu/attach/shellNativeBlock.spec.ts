/**
 * The browser's own menu in the whole Designer Shell, swept element by element: blocked unless editable, no menu where
 * there is no target, and the block lives only while the Shell is mounted.
 */
import { beforeEach, describe, expect, it } from 'vitest'
import type { VueWrapper } from '@vue/test-utils'
import { escapeKey, menuEl, rightClick } from '@testkit/seed/features/designer/contextMenu/menuDom'
import {
  explorerRow, flush, mountShell, openFlow, serveShell,
} from '@testkit/seed/features/designer/contextMenu/attach/shellMount'

beforeEach(() => {
  serveShell()
})

/** The test's own reading of the editable exception (the mockup's input, textarea, select, contenteditable). */
function editable(element: Element): boolean {
  if (element.closest('input, textarea, select')) return true
  const area = element.closest('[contenteditable]')
  return area !== null && area.getAttribute('contenteditable')?.toLowerCase() !== 'false'
}
function describeElement(element: Element): string {
  const test = element.getAttribute('data-test')
  const classes = typeof element.className === 'string' ? element.className.trim().split(/\s+/).filter(Boolean) : []
  return `${element.tagName.toLowerCase()}${test ? `[data-test=${test}]` : ''}${classes.map((c) => `.${c}`).join('')}`
}

describe('native menu block in the whole Designer Shell', () => {
  it('every element of the Shell: blocked unless editable; the editable ones keep the browser menu and open no menu', async () => {
    const w = await mountShell()
    await openFlow(w, 'Canvas')
    expect(w.findAll('.vue-flow__node').length).toBeGreaterThan(0)
    const root = w.get('[data-test="designer-shell"]').element
    const all = [root, ...Array.from(root.querySelectorAll('*'))]
    const wrong: string[] = []
    let blocked = 0
    let kept = 0
    for (const element of all) {
      if (!element.isConnected) continue
      const event = rightClick(element)
      const keep = editable(element)
      if (event.defaultPrevented === keep) wrong.push(`${describeElement(element)} prevented=${event.defaultPrevented}`)
      if (keep) kept += 1
      else blocked += 1
    }
    expect(wrong).toEqual([])
    expect(blocked).toBeGreaterThan(200)
    // The Shell's own editable fields (the top bar search, the toolbar select) are in the sweep.
    expect(kept).toBeGreaterThan(0)
    escapeKey()
    await flush()
    const field = root.querySelector('input, select')!
    const onField = rightClick(field)
    await flush()
    expect(onField.defaultPrevented).toBe(false)
    expect(menuEl()).toBeNull()
  })

  it('places with no menu target show nothing: no Designer menu and no browser menu', async () => {
    const w = await mountShell()
    await openFlow(w, 'Canvas')
    await w.get('[data-test="designer-right-tool-tabs"] [data-tab="palette"]').trigger('click')
    await flush()
    for (const selector of ['[data-test="designer-minimap"]', '[data-test="designer-palette"]', '[data-test="designer-shell"]']) {
      const event = rightClick(w.get(selector).element)
      await flush()
      expect(event.defaultPrevented, selector).toBe(true)
      expect(menuEl(), selector).toBeNull()
    }
    // An open menu closes on such a place and nothing replaces it.
    rightClick(w.get('.vue-flow__pane').element)
    await flush()
    expect(menuEl()).not.toBeNull()
    const onMap = rightClick(w.get('[data-test="designer-minimap"]').element)
    await flush()
    expect(onMap.defaultPrevented).toBe(true)
    expect(menuEl()).toBeNull()
  })

  it('menu targets keep their menus (project row, tab, blank Canvas, card, Palette card)', async () => {
    const w = await mountShell()
    await openFlow(w, 'Canvas')
    await w.get('[data-test="designer-right-tool-tabs"] [data-tab="palette"]').trigger('click')
    await flush()
    const targets: [string, () => Element][] = [
      ['project row', () => explorerRow(w, 'Alpha').element],
      ['tab', () => w.get('[data-test="designer-flow-tab"]').element],
      ['blank Canvas', () => w.get('.vue-flow__pane').element],
      ['card', () => w.get('.vue-flow__node').element],
      ['Palette card', () => w.get('[data-test="designer-palette-item"]').element],
    ]
    for (const [name, element] of targets) {
      const event = rightClick(element())
      await flush()
      expect(event.defaultPrevented, name).toBe(true)
      expect(menuEl(), name).not.toBeNull()
      escapeKey()
      await flush()
      expect(menuEl(), name).toBeNull()
    }
  })

  it('a right click inside the open menu shows neither a new menu nor the browser menu', async () => {
    const w = await mountShell()
    await openFlow(w, 'Canvas')
    rightClick(w.get('.vue-flow__pane').element)
    await flush()
    const event = rightClick(menuEl()!.querySelector('[role="menuitem"]')!)
    await flush()
    expect(event.defaultPrevented).toBe(true)
  })

  it('the block ends with the Shell: after unmount a right click is the browser\'s again', async () => {
    const w: VueWrapper = await mountShell()
    expect(rightClick(w.get('[data-test="designer-shell"]').element).defaultPrevented).toBe(true)
    w.unmount()
    const outside = document.createElement('div')
    document.body.append(outside)
    expect(rightClick(outside).defaultPrevented).toBe(false)
  })
})
