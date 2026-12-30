import { vi } from 'vitest'

export interface OpenedWindow {
  closed: boolean
  opener: unknown
  /** Where the page moved the window; the address it was opened with until then. */
  location: { href: string }
  close: () => void
  focus: () => void
}

export interface WindowOpenCapture {
  /** Every `window.open` call, oldest first. */
  calls: { url: string; target: string | undefined; features: string | undefined }[]
  /** The windows those calls answered (none for a blocked one). */
  windows: OpenedWindow[]
}

/** Record `window.open` instead of opening a window. `blocked: true` makes it answer null, like a blocked pop-up. */
export function windowOpenCapture(options: { blocked?: boolean } = {}): WindowOpenCapture {
  const capture: WindowOpenCapture = { calls: [], windows: [] }
  vi.stubGlobal('open', (url?: string | URL, target?: string, features?: string) => {
    capture.calls.push({ url: String(url ?? ''), target, features })
    if (options.blocked) return null
    const opened: OpenedWindow = {
      closed: false, opener: window, location: { href: String(url ?? '') }, close() { opened.closed = true }, focus() {},
    }
    capture.windows.push(opened)
    return opened
  })
  return capture
}
