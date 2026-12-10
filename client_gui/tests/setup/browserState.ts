import { enableAutoUnmount } from '@vue/test-utils'
import { afterEach, beforeEach, vi } from 'vitest'

// Every test starts and ends with an empty browser: storage, document, access token and clock. Mocks are cleared and
// restored, and globals are put back, by the clearMocks / restoreMocks / unstubGlobals settings of the vitest config.
function clearBrowser(): void {
  localStorage.clear()
  sessionStorage.clear()
  delete window.__accessToken__
  document.head.innerHTML = ''
  document.body.innerHTML = ''
  for (const name of document.documentElement.getAttributeNames()) document.documentElement.removeAttribute(name)
}

beforeEach(clearBrowser)

afterEach(() => {
  vi.useRealTimers()
  clearBrowser()
})

// Registered last so it runs first: mounted components are unmounted before the document is emptied.
enableAutoUnmount(afterEach)
