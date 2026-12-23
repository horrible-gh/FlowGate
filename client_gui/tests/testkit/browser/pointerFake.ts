import { vi } from 'vitest'

/**
 * What the device is used with: a mouse, or fingers (jsdom has no `matchMedia`, which counts as a mouse). The app reads
 * the device again right away. The stub is put back after the test; ask for `mouse` before that, so the app follows.
 */
export function pointerFake(kind: 'mouse' | 'touch'): void {
  vi.stubGlobal('matchMedia', (query: string) => ({
    matches: kind === 'mouse' && query.includes('pointer: fine'),
    media: query,
    addEventListener: () => {},
    removeEventListener: () => {},
  }))
  window.dispatchEvent(new Event('resize'))
}
