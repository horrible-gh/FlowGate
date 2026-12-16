// Controls what the page reports about its own visibility; jsdom has no way to hide a tab.
import { onTestFinished } from 'vitest'

export interface PageVisibility {
  /** The tab goes to the background: `document.visibilityState` reads "hidden" and `visibilitychange` follows. */
  hide: () => void
  /** The tab is shown again: `document.visibilityState` reads "visible" and `visibilitychange` follows. */
  show: () => void
}

/** The page starts visible. The real behavior of `document.visibilityState` returns after the test. */
export function pageVisibility(): PageVisibility {
  let state: DocumentVisibilityState = 'visible'
  Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => state })
  onTestFinished(() => {
    delete (document as unknown as Record<string, unknown>).visibilityState
  })
  const change = (next: DocumentVisibilityState) => {
    state = next
    document.dispatchEvent(new Event('visibilitychange'))
  }
  return { hide: () => change('hidden'), show: () => change('visible') }
}
