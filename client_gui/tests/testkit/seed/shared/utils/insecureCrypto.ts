import { vi } from 'vitest'

// Web Crypto as a page opened over plain http (an insecure origin) sees it: random bytes but no randomUUID, or no Web Crypto at all.
// The globals are put back by the unstubGlobals setting of the test run.

/** Fills the bytes the same way every time: byte `i` is `(i * 37 + 11) % 256`. */
export const patternBytes = (bytes: Uint8Array): void => {
  for (let i = 0; i < bytes.length; i += 1) bytes[i] = (i * 37 + 11) % 256
}

/** Fills the bytes from a small linear generator that goes on from call to call, so every call gives other bytes. */
export function varyingBytes(): (bytes: Uint8Array) => void {
  let state = 12345
  return (bytes) => {
    for (let i = 0; i < bytes.length; i += 1) {
      state = (Math.imul(state, 1103515245) + 12345) & 0x7fffffff
      bytes[i] = (state >> 16) & 255
    }
  }
}

/** `crypto` has getRandomValues (filled by `fill`) but no randomUUID. */
export function cryptoWithoutRandomUuid(fill: (bytes: Uint8Array) => void = patternBytes): void {
  vi.stubGlobal('crypto', {
    getRandomValues: (bytes: Uint8Array) => {
      fill(bytes)
      return bytes
    },
  })
}

/** There is no `crypto` at all. */
export function cryptoMissing(): void {
  vi.stubGlobal('crypto', undefined)
}
