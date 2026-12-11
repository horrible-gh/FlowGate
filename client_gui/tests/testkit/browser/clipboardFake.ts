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

export interface ClipboardFake {
  /** Every text the page wrote, oldest first. */
  writes: string[]
  /** What `readText` answers; a write replaces it. */
  text: string
  /** Make the next write or read reject with `error`. */
  rejectNext: (error?: unknown) => void
}

export function clipboardFake(initialText = ''): ClipboardFake {
  const fake: ClipboardFake & { failure: { error: unknown } | null } = {
    writes: [],
    text: initialText,
    failure: null,
    rejectNext: (error = new DOMException('Clipboard access denied', 'NotAllowedError')) => { fake.failure = { error } },
  }
  const fail = () => {
    const failure = fake.failure
    fake.failure = null
    return failure ? Promise.reject(failure.error) : null
  }
  const clipboard = {
    writeText: (value: string) => fail() ?? Promise.resolve().then(() => { fake.writes.push(value); fake.text = value }),
    readText: () => fail() ?? Promise.resolve(fake.text),
  }
  vi.stubGlobal('navigator', withMember(navigator, 'clipboard', clipboard))
  return fake
}
