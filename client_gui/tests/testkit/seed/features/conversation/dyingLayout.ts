// Gives the preview lines of a no-reply status line a fake screen layout (jsdom measures every box as empty).
import { elementSize } from '@testkit/browser/elementSize'

/** The paragraph clips at 3 rows of 16px and is 200px wide; each preview line is a span drawn on the rows `rowsOf(index)`. */
export function drawDyingLines(root: Element, rowsOf: (index: number) => number[], rightOf: (index: number) => number = () => 40): void {
  const text = root.querySelector<HTMLElement>('[data-test="tl-dying-text"]')
  if (!text) throw new Error('drawDyingLines: the status line has no preview paragraph')
  elementSize(text, { width: 200, height: 48 })
  Array.from(text.querySelectorAll('.tl-dying-line')).forEach((span, index) => {
    const boxes = rowsOf(index).map((row) => ({ top: row * 16, bottom: row * 16 + 16, left: 0, right: rightOf(index), width: 40, height: 16 }))
    Object.defineProperty(span, 'getClientRects', { configurable: true, value: () => boxes })
  })
}
