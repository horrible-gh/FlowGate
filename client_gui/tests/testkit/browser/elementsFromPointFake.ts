import { onTestFinished } from 'vitest'

/** Answer `document.elementsFromPoint` (jsdom has none) with the elements last named, topmost first. Removed again after the test. */
export function elementsFromPointFake() {
  let under: Element[] = []
  const original = Object.getOwnPropertyDescriptor(document, 'elementsFromPoint')
  Object.defineProperty(document, 'elementsFromPoint', { configurable: true, value: () => under })
  onTestFinished(() => {
    if (original) Object.defineProperty(document, 'elementsFromPoint', original)
    else Reflect.deleteProperty(document, 'elementsFromPoint')
  })
  return { over: (...elements: Element[]) => { under = elements } }
}
