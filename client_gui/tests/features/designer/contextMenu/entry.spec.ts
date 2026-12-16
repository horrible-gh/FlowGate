/**
 * The browser's own menu in the Designer: blocking it is a separate rule from the menu targets. A right click on a target
 * opens the Designer menu; a place with no target, a target whose menu has no item and a place excluded from the menu show
 * nothing; only editable areas (input / textarea / select / contenteditable) keep the browser menu.
 */
import { afterEach, describe, expect, it, vi } from 'vitest'
import { attachNativeMenuBlock, blockNativeContextMenu, openContextMenu } from '@/features/designer/contextMenu/entry'
import type { DesignerMenuHost } from '@/features/designer/contextMenu/host'
import { rightClick } from '@testkit/seed/features/designer/contextMenu/menuDom'

const disposers: (() => void)[] = []
afterEach(() => {
  disposers.splice(0).forEach((dispose) => dispose())
})

function place(html: string): HTMLElement {
  const box = document.createElement('div')
  box.innerHTML = html
  document.body.append(box)
  return box.firstElementChild as HTMLElement
}

describe('native menu block: the part rule', () => {
  it('blocks the browser menu everywhere but editable areas', () => {
    disposers.push(attachNativeMenuBlock(document))
    const blocked = [
      '<div>blank panel</div>', '<span data-context-menu-exclude>excluded from the menu</span>',
      '<div contenteditable="false">not editable</div>', '<svg><rect></rect></svg>', '<button type="button">button</button>',
    ]
    for (const html of blocked) expect(rightClick(place(html)).defaultPrevented, html).toBe(true)
    const kept = [
      '<input />', '<textarea></textarea>', '<select><option>a</option></select>', '<div contenteditable="true"><b>x</b></div>',
      '<div contenteditable="plaintext-only">x</div>', '<div contenteditable="">x</div>',
    ]
    for (const html of kept) {
      const element = place(html)
      expect(rightClick(element.firstElementChild ?? element).defaultPrevented, html).toBe(false)
    }
    // A text node target follows its parent element.
    const text = place('<p>words</p>').firstChild!
    expect(rightClick(text).defaultPrevented).toBe(true)
  })

  it('is separate from the menu targets: a target with no item and a null model open nothing and still block', () => {
    disposers.push(attachNativeMenuBlock(document))
    const host = { open: vi.fn(() => 1), close: vi.fn() } as unknown as DesignerMenuHost
    const results: boolean[] = []
    const empty = place('<div>empty target</div>')
    empty.addEventListener('contextmenu', (event) => { results.push(openContextMenu(event, host, { items: [] } as never)) })
    const none = place('<div>no model</div>')
    none.addEventListener('contextmenu', (event) => { results.push(openContextMenu(event, host, null)) })
    expect(rightClick(empty).defaultPrevented).toBe(true)
    expect(rightClick(none).defaultPrevented).toBe(true)
    expect(results).toEqual([false, false])
    expect(host.open).not.toHaveBeenCalled()
  })

  it('runs after the area handlers (bubble phase) and is released by its disposer', () => {
    const release = attachNativeMenuBlock(document)
    const target = place('<div>area</div>')
    const seen: boolean[] = []
    target.addEventListener('contextmenu', (event) => { seen.push(event.defaultPrevented) })
    expect(rightClick(target).defaultPrevented).toBe(true)
    expect(seen).toEqual([false])
    release()
    expect(rightClick(target).defaultPrevented).toBe(false)
    // The function alone leaves an editable target as it is.
    const input = place('<input />')
    const onInput = new MouseEvent('contextmenu', { cancelable: true })
    input.dispatchEvent(onInput)
    blockNativeContextMenu(onInput)
    expect(onInput.defaultPrevented).toBe(false)
  })
})
