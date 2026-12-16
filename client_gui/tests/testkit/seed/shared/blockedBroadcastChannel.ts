// A BroadcastChannel whose constructor throws, for code that must carry on when cross-tab messaging is unavailable.
import { vi } from 'vitest'

/** Replaces `BroadcastChannel` with a class that cannot be constructed. The setup restores the real global after the test. */
export function blockBroadcastChannel(): void {
  vi.stubGlobal('BroadcastChannel', class {
    constructor() { throw new Error('blocked') }
  })
}
