import { vi } from 'vitest'

export interface CryptoFake {
  /** The ids handed out by `randomUUID`, oldest first. */
  issued: string[]
}

/**
 * Make `crypto.randomUUID` and `crypto.getRandomValues` predictable. `uuids` are handed out in order; after them
 * the ids count up (`00000000-0000-4000-8000-000000000001`, ...). Random bytes count up from 1. `subtle` stays real.
 */
export function cryptoFake(uuids: string[] = []): CryptoFake {
  const issued: string[] = []
  let counter = 0
  let byte = 0
  vi.stubGlobal('crypto', {
    subtle: globalThis.crypto?.subtle,
    randomUUID: () => {
      const next = uuids[issued.length] ?? `00000000-0000-4000-8000-${String(++counter).padStart(12, '0')}`
      issued.push(next)
      return next
    },
    getRandomValues: <T extends ArrayBufferView>(array: T): T => {
      const view = new Uint8Array(array.buffer, array.byteOffset, array.byteLength)
      for (let i = 0; i < view.length; i += 1) view[i] = (byte += 1) % 256
      return array
    },
  })
  return { issued }
}
