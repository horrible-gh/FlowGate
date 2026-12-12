import { vi } from 'vitest'

export interface Size {
  width?: number
  height?: number
  left?: number
  top?: number
  scrollWidth?: number
  scrollHeight?: number
}

/**
 * Give an element a size and position (jsdom measures everything as 0). Pass an element to change that one, or
 * `HTMLElement.prototype` to change every element for the rest of the test.
 */
export function elementSize(target: Element | typeof HTMLElement.prototype, size: Size): void {
  const { width = 0, height = 0, left = 0, top = 0 } = size
  const rect = {
    width, height, left, top, x: left, y: top, right: left + width, bottom: top + height, toJSON: () => ({}),
  } as DOMRect
  const numbers: Record<string, number> = {
    clientWidth: width,
    clientHeight: height,
    offsetWidth: width,
    offsetHeight: height,
    scrollWidth: size.scrollWidth ?? width,
    scrollHeight: size.scrollHeight ?? height,
  }
  if (target instanceof Element) {
    for (const [name, value] of Object.entries(numbers)) {
      Object.defineProperty(target, name, { configurable: true, value })
    }
    Object.defineProperty(target, 'getBoundingClientRect', { configurable: true, value: () => rect })
    return
  }
  for (const [name, value] of Object.entries(numbers)) {
    vi.spyOn(target, name as 'clientWidth', 'get').mockReturnValue(value)
  }
  vi.spyOn(target, 'getBoundingClientRect').mockReturnValue(rect)
}
