import { describe, expect, it } from 'vitest'
import { randomUuid } from '@shared/utils/uuid'
import { cryptoFake } from '@testkit/browser/cryptoFake'
import { cryptoMissing, cryptoWithoutRandomUuid, varyingBytes } from '@testkit/seed/shared/utils/insecureCrypto'

// `crypto.randomUUID` exists only in a secure context. A page opened over plain http on a LAN address has Web Crypto
// without it, and the approve route rejects an id that is not a UUID. These pin the shape in the branch that only runs
// off localhost.

/** The exact pattern the server validates an attempt id against. */
const SERVER_UUID_RE = /^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$/

describe('randomUuid', () => {
  it('uses the platform generator when the origin is a secure context', () => {
    const fake = cryptoFake(['11111111-2222-4333-8444-555555555555'])
    expect(randomUuid()).toBe('11111111-2222-4333-8444-555555555555')
    expect(fake.issued).toEqual(['11111111-2222-4333-8444-555555555555'])
  })

  it('still produces a server-valid UUID when crypto.randomUUID is missing', () => {
    cryptoWithoutRandomUuid()
    const id = randomUuid()
    expect(id).toMatch(SERVER_UUID_RE)
    // RFC 4122 v4: version nibble and variant bits, so it is a UUID and not just UUID-shaped.
    expect(id[14]).toBe('4')
    expect(['8', '9', 'a', 'b']).toContain(id[19])
  })

  it('falls back to Math.random when there is no Web Crypto at all', () => {
    cryptoMissing()
    for (let i = 0; i < 50; i += 1) expect(randomUuid()).toMatch(SERVER_UUID_RE)
  })

  it('does not repeat itself', () => {
    cryptoWithoutRandomUuid(varyingBytes())
    const seen = new Set(Array.from({ length: 200 }, () => randomUuid()))
    expect(seen.size).toBe(200)
  })
})
