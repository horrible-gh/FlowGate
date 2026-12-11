import { describe, expect, it } from 'vitest'
import api from '@shared/api'
import { fixedRandom } from '@testkit/browser/fixedRandom'
import { apiFake } from '@testkit/network/apiFake'
import { networkError, serverError, serviceUnavailable } from '@testkit/network/httpErrors'
import { restoreConnection } from '@testkit/seed/shared/connectionRestore'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

// A read that failed for a transient reason (a dropped connection, a gateway error, a timeout) is sent again a bounded
// number of times. A read that is sent again keeps the time limit its path was given: a tree read sent again on the 30
// second default would fail exactly the walks the 130 second ceiling exists for.

const DEFAULT_LIMIT = 30_000
// The moment each try of a read is sent when every earlier try got a 503: the waits between the tries are 0.5, 1, 2, 3 and 3
// seconds.
const SENT_AT = [0, 500, 1_500, 3_500, 6_500, 9_500]

describe('a read sent again keeps the limit of its path', () => {
  it('sends an ordinary read again at most five times after a 503 and then fails with that answer', async () => {
    const clock = fakeClock()
    fixedRandom(0)
    const route = apiFake.on('GET /api/v1/documents', serviceUnavailable())

    const outcome = expect(api.get('/api/v1/documents')).rejects.toMatchObject({ response: { status: 503 } })
    // The waits between the tries are 0.5, 1, 2, 3 and 3 seconds.
    await clock.advance(9_500)
    await outcome

    expect(route.requests).toHaveLength(6)
    await restoreConnection(clock)
  })

  // The first try and each of the five tries after a 503 go out on the 30 second default. A try is held until it is given up;
  // a first try that times out is sent again after 0.5 seconds, a later one is not sent again and fails when it is given up.
  it.each([0, 1, 2, 3, 4, 5])('gives an ordinary read the 30 second limit on the try that follows %i answers of 503', async (earlier) => {
    const clock = fakeClock()
    fixedRandom(0)
    const replies = [...Array.from({ length: earlier }, () => serviceUnavailable()), apiFake.hold().reply]
    const route = apiFake.on('GET /api/v1/documents', ...replies)
    let outcome: string | undefined
    void api.get('/api/v1/documents').then(() => { outcome = 'answered' }, (error: { code?: string }) => { outcome = error.code })
    const givenUp = () => outcome === 'ECONNABORTED' || route.requests.length > earlier + 1
    const checkedAt = SENT_AT[earlier]! + DEFAULT_LIMIT + (earlier === 0 ? 500 : 0)

    await clock.advance(checkedAt - 1)
    await settle()
    expect(givenUp()).toBe(false)
    await clock.advance(1)
    await settle()

    expect(givenUp()).toBe(true)
    await restoreConnection(clock)
  })

  it.each([
    ['a group tree read', '/api/v1/projects/flowgate/groups/tree?branch=main', 130_000],
    ['an ordinary read', '/api/v1/documents', 30_000],
  ])('gives the read sent again after a network error the same limit as the first try for %s', async (_case, url, limit) => {
    const clock = fakeClock()
    fixedRandom(0)
    const route = apiFake.on(`GET ${url.split('?')[0]}`, networkError(), apiFake.hold().reply)
    let outcome: string | undefined
    void api.get(url).then(() => { outcome = 'answered' }, (error: { code?: string }) => { outcome = error.code })

    await clock.advance(500)
    expect(route.requests).toHaveLength(2)
    await clock.advance(limit - 1)
    await settle()
    expect(outcome).toBeUndefined()
    await clock.advance(1)
    await settle()

    expect(outcome).toBe('ECONNABORTED')
    expect(route.requests).toHaveLength(2)
    await restoreConnection(clock)
  })

  it('sends an ordinary read again only once after a time out', async () => {
    const clock = fakeClock()
    fixedRandom(0)
    const route = apiFake.on('GET /api/v1/documents', apiFake.hold().reply)
    const outcome = expect(api.get('/api/v1/documents')).rejects.toMatchObject({ code: 'ECONNABORTED' })

    await clock.advance(30_000)
    expect(route.requests).toHaveLength(1)
    await clock.advance(500)
    expect(route.requests).toHaveLength(2)
    await clock.advance(30_000)
    await outcome

    expect(route.requests).toHaveLength(2)
    await restoreConnection(clock)
  })

  it('never sends a POST again after a network error', async () => {
    const clock = fakeClock()
    const route = apiFake.on('POST /api/v1/documents', networkError(), apiFake.ok({}))

    await expect(api.post('/api/v1/documents', {})).rejects.toMatchObject({ code: 'ERR_NETWORK' })

    expect(route.requests).toHaveLength(1)
    await restoreConnection(clock)
  })

  it('does not send a read again after the server answered with an ordinary error', async () => {
    fakeClock()
    const route = apiFake.on('GET /api/v1/documents', serverError(), apiFake.ok({}))

    await expect(api.get('/api/v1/documents')).rejects.toMatchObject({ response: { status: 500 } })

    expect(route.requests).toHaveLength(1)
  })
})
