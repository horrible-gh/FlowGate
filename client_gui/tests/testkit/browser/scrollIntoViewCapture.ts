import { onTestFinished } from 'vitest'

export interface ScrollCapture {
  /** The elements that were scrolled into view, in order, with the options of the call. */
  calls: { element: Element; options: ScrollIntoViewOptions | boolean | undefined }[]
}

/** Record `Element.scrollIntoView` calls (jsdom has none, so nothing is scrolled). Removed again after the test. */
export function scrollIntoViewCapture(): ScrollCapture {
  const calls: ScrollCapture['calls'] = []
  const prototype = Element.prototype as { scrollIntoView?: (this: Element, options?: ScrollIntoViewOptions | boolean) => void }
  const original = Object.getOwnPropertyDescriptor(prototype, 'scrollIntoView')
  prototype.scrollIntoView = function scrollIntoView(this: Element, options) {
    calls.push({ element: this, options })
  }
  onTestFinished(() => {
    if (original) Object.defineProperty(prototype, 'scrollIntoView', original)
    else delete prototype.scrollIntoView
  })
  return { calls }
}
