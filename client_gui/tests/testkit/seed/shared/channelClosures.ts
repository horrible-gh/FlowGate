// Counts how often the page closes each BroadcastChannel it opened, which `broadcastChannelFake` does not record.
import { vi } from 'vitest'

export interface ChannelClosures {
  /** How many channels the page has constructed so far. */
  opened: () => number
  /** `close()` calls per constructed channel, in construction order. */
  closeCalls: () => number[]
}

/** Call right after `broadcastChannelFake()`: wraps the class it installed. The setup restores the real global after the test. */
export function countChannelClosures(): ChannelClosures {
  const Installed = globalThis.BroadcastChannel as unknown as new (name: string) => { close(): void }
  const calls: number[] = []
  class Counted extends Installed {
    private readonly slot: number
    constructor(name: string) {
      super(name)
      this.slot = calls.push(0) - 1
    }
    close(): void {
      calls[this.slot] = (calls[this.slot] ?? 0) + 1
      super.close()
    }
  }
  vi.stubGlobal('BroadcastChannel', Counted)
  return { opened: () => calls.length, closeCalls: () => [...calls] }
}
