import { vi } from 'vitest'

/** Give the window a viewport size (jsdom has a fixed one). Put back after the test. */
export function viewportSize(width: number, height: number): void {
  vi.stubGlobal('innerWidth', width)
  vi.stubGlobal('innerHeight', height)
}
