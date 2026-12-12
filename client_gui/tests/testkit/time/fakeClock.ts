import { vi } from 'vitest'

export interface FakeClock {
  /** Move the clock forward; timers that fall due run, and the promise chains they start are flushed between them. */
  advance: (ms: number) => Promise<void>
  /** Jump the current time without running timers. */
  setNow: (moment: Date | number | string) => void
  /** The fake current time in milliseconds. */
  now: () => number
  /** Number of timers still waiting. */
  pending: () => number
  /** Back to the real clock. Also done after every test by setup/browserState. */
  restore: () => void
}

/** Turn the fake clock on for this test. `start` defaults to 2026-01-01T00:00:00Z. */
export function fakeClock(start: Date | number | string = '2026-01-01T00:00:00Z', options: { animationFrames?: boolean } = {}): FakeClock {
  vi.useFakeTimers({
    now: new Date(start),
    toFake: ['setTimeout', 'clearTimeout', 'setInterval', 'clearInterval', 'Date',
      ...(options.animationFrames ? ['requestAnimationFrame', 'cancelAnimationFrame'] as const : [])],
  })
  return {
    advance: async (ms) => { await vi.advanceTimersByTimeAsync(ms) },
    setNow: (moment) => { vi.setSystemTime(new Date(moment)) },
    now: () => Date.now(),
    pending: () => vi.getTimerCount(),
    restore: () => { vi.useRealTimers() },
  }
}

/** Schedule a simulated server or storage response on the installed fake clock. */
export function scheduleOnFakeClock(callback: () => void, ms: number): void {
  if (!vi.isFakeTimers()) throw new Error('scheduleOnFakeClock requires fakeClock')
  setTimeout(callback, ms)
}
