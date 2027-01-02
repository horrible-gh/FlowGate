// The width that the parts of a row in the Git station's graph take, worked out from their styles: jsdom lays nothing out.
import type { DOMWrapper } from '@vue/test-utils'

type Row = DOMWrapper<Element>

/**
 * The parts of a row and what each takes in a graph of that width: at most the width it was given, else its own, a text
 * by the guess the graph makes where it cannot measure. In a row too long the title gives way, then a squeezed label.
 */
function partsOf(row: Row, width: number): { part: Element; wide: number }[] {
  const has = (name: string) => row.classes(name)
  const text = (value: string) => [...value].reduce((sum, letter) => sum + (letter < '\u1100' ? 7.5 : 11), 0)
  const least = (part: Element) => Number.parseFloat((part as HTMLElement).style.minWidth || '46')
  const own = (part: Element): number => {
    if (part.matches('.graph-lines')) return Number(part.getAttribute('width'))
    if (part.matches('.graph-title')) return Math.max(least(part), text(part.textContent!))
    if (part.matches('.graph-label')) return Math.min(156, Math.max(least(part), 31 + text(part.textContent!)))
    if (part.matches('.graph-side')) {
      const count = part.querySelector('.graph-commits')
      return Math.max(part.querySelector('.graph-time') ? 82 + (count ? 8 + text(count.textContent!) : 0) : 0, part.querySelectorAll('.graph-act').length * 31 - 3)
    }
    return part.matches('.graph-open') ? 20 : part.matches('.graph-up') ? 12 : text(part.textContent!)
  }
  const parts = [...row.element.children].filter((part) => !(has('is-over') && part.matches('.graph-side')))
    .map((part) => ({ part, wide: Math.min(own(part), Number.parseFloat((part as HTMLElement).style.maxWidth || 'Infinity')) }))
  let lack = widthOf(row, parts) - width
  for (const name of ['.graph-title', ...(has('is-squeezed') ? ['.graph-label'] : [])]) {
    for (const item of parts.filter(({ part }) => part.matches(name))) {
      const cut = Math.max(0, Math.min(lack, item.wide - least(item.part)))
      item.wide -= cut
      lack -= cut
    }
  }
  return parts
}
/** Some parts of a row with the gaps between them and its two ends. */
const widthOf = (row: Row, parts: { wide: number }[]): number =>
  parts.reduce((sum, { wide }) => sum + wide, 22 + (row.classes('is-tight') ? 5 : 8) * (parts.length - 1))
/** The least that a row takes in a graph of that width. */
export const leastWidth = (row: Row, width: number): number => widthOf(row, partsOf(row, width))
/** Where the last label of a row ends and where the box of its icons begins, those that lie over the end of the row. */
export function labelAndIcons(row: Row, width: number): [number, number] {
  const upToLabel = partsOf(row, width).filter(({ part }) => part.matches('.graph-lines, .graph-open, .graph-title, .graph-label'))
  const { maxWidth } = row.find<HTMLElement>('.graph-acts').element.style
  return [widthOf(row, upToLabel) - 4, width - Number.parseFloat(maxWidth)]
}
/** The width each icon over the end of a row is left with: the box holds its padding of 5px and 4px, and 3px between two icons. */
export function iconWidth(row: Row): number {
  const count = row.findAll('.graph-acts .graph-act').length
  const inner = Number.parseFloat(row.find<HTMLElement>('.graph-acts').element.style.maxWidth) - 9
  return Math.min(28, (inner - 3 * (count - 1)) / count)
}
