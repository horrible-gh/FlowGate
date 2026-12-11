import { vi } from 'vitest'

// A proxy rather than Object.create: jsdom getters such as navigator.language need the real navigator as `this`.
const withMember = (target: Navigator, name: string, value: unknown): Navigator => new Proxy(target, {
  get(object, key) {
    if (key === name) return value
    const member = Reflect.get(object, key, object)
    return typeof member === 'function' ? member.bind(object) : member
  },
  has: (object, key) => key === name || Reflect.has(object, key),
})

export interface WebLocksFake {
  /** Names of the locks held right now. */
  held: () => string[]
  /** Number of requests waiting for a lock (of one name, or all). */
  waiting: (name?: string) => number
  /** Names of every lock request so far, oldest first. */
  requested: string[]
}

type Grant = (lock: { name: string; mode: string } | null) => unknown

/** `navigator.locks` kept in memory: exclusive locks, granted one after another in request order. */
export function webLocksFake(): WebLocksFake {
  const tails = new Map<string, Promise<unknown>>()
  const held = new Set<string>()
  const waiting = new Map<string, number>()
  const requested: string[] = []

  const locks = {
    async request(name: string, optionsOrCallback: unknown, maybeCallback?: Grant) {
      const callback = (typeof optionsOrCallback === 'function' ? optionsOrCallback : maybeCallback) as Grant
      const options = (typeof optionsOrCallback === 'function' ? {} : optionsOrCallback) as { ifAvailable?: boolean }
      requested.push(name)
      if (options.ifAvailable && held.has(name)) return callback(null)
      const previous = tails.get(name) ?? Promise.resolve()
      waiting.set(name, (waiting.get(name) ?? 0) + 1)
      const run = previous.then(async () => {
        waiting.set(name, (waiting.get(name) ?? 1) - 1)
        held.add(name)
        try {
          return await callback({ name, mode: 'exclusive' })
        } finally {
          held.delete(name)
        }
      })
      tails.set(name, run.catch(() => undefined))
      return run
    },
    query: async () => ({ held: [...held].map((name) => ({ name, mode: 'exclusive' })), pending: [] }),
  }
  vi.stubGlobal('navigator', withMember(navigator, 'locks', locks))
  return {
    held: () => [...held],
    waiting: (name) => (name === undefined ? [...waiting.values()].reduce((sum, count) => sum + count, 0) : waiting.get(name) ?? 0),
    requested,
  }
}
