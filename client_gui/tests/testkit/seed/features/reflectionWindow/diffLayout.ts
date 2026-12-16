// Gives the rendered File comparison panes the layout jsdom does not have: widths of the marked parts, row offsets and scroll positions.
import type { VueWrapper } from '@vue/test-utils'

const GUTTER = 54
const CHAR_WIDTH = 7
const PANE_WIDTH = 300
const ROW_HEIGHT = 19
const ROWS_PADDING = 6

function define(element: Element, name: string, get: () => number, set?: (value: number) => void): void {
  Object.defineProperty(element, name, { configurable: true, get, ...(set ? { set } : {}) })
}

const inMarkedPart = (mark: Element): number => {
  let length = 0
  for (let node = mark.previousSibling; node; node = node.previousSibling) {
    if (node.nodeType === Node.TEXT_NODE) length += node.textContent?.length ?? 0
  }
  return length
}

export const panesOf = (wrapper: VueWrapper): HTMLElement[] =>
  wrapper.findAll('[data-test="reflection-diff-text"]').map((pane) => pane.element as HTMLElement)

/** 7 px per character after a 54 px gutter for each marked part; every text pane 300 px wide and scrolling sideways freely. */
export function layHorizontal(wrapper: VueWrapper): void {
  for (const mark of wrapper.element.ownerDocument.querySelectorAll('.reflection-diff-inline')) {
    define(mark, 'offsetLeft', () => GUTTER + CHAR_WIDTH * inMarkedPart(mark))
    define(mark, 'offsetWidth', () => CHAR_WIDTH * (mark.textContent?.length ?? 0))
  }
  for (const pane of panesOf(wrapper)) {
    let left = 0
    define(pane, 'clientWidth', () => PANE_WIDTH)
    define(pane, 'scrollLeft', () => left, (value) => { left = value })
  }
}

/**
 * Rows of 19 px after 6 px of padding in panes of 100 px less `shortBy(pane)`; a pane scrolls no further than its content
 * allows, like a browser. The sideways layout of `layHorizontal` applies too.
 */
export function layVertical(wrapper: VueWrapper, shortBy: (pane: HTMLElement) => number): void {
  layHorizontal(wrapper)
  for (const pane of panesOf(wrapper)) {
    let top = 0
    const height = () => 100 - shortBy(pane)
    const content = () => 2 * ROWS_PADDING + ROW_HEIGHT * (pane.firstElementChild?.children.length ?? 0)
    define(pane, 'clientHeight', height)
    define(pane, 'scrollHeight', content)
    define(pane, 'scrollTop', () => top, (value) => { top = Math.max(0, Math.min(value, content() - height())) })
    for (const row of pane.querySelectorAll<HTMLElement>('[data-row]')) {
      define(row, 'offsetTop', () => ROWS_PADDING + ROW_HEIGHT * Array.prototype.indexOf.call(row.parentElement?.children ?? [], row))
    }
  }
}
