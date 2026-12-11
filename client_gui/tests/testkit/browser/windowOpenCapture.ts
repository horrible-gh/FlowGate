import { vi } from 'vitest'

export interface WindowOpenCapture {
  /** Every `window.open` call, oldest first. */
  calls: { url: string; target: string | undefined; features: string | undefined }[]
}

/** Record `window.open` instead of opening a window. `blocked: true` makes it answer null, like a blocked pop-up. */
export function windowOpenCapture(options: { blocked?: boolean } = {}): WindowOpenCapture {
  const capture: WindowOpenCapture = { calls: [] }
  vi.stubGlobal('open', (url?: string | URL, target?: string, features?: string) => {
    capture.calls.push({ url: String(url ?? ''), target, features })
    if (options.blocked) return null
    return { closed: false, close() {}, focus() {}, location: { href: String(url ?? '') } }
  })
  return capture
}
