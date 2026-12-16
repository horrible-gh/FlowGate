import { describe, expect, it } from 'vitest'
import { deleteRequest, getRequest, patchRequest, postRequest, putRequest } from '@shared/api'
import { connectionLost } from '@shared/connectionStatus'
import { fixedRandom } from '@testkit/browser/fixedRandom'
import { apiFake } from '@testkit/network/apiFake'
import { badGateway, gatewayTimeout, networkError, notFound, serverError, serviceUnavailable, unprocessable } from '@testkit/network/httpErrors'
import { signedIn } from '@testkit/network/signedIn'
import { fakeClock, type FakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

// Advance until the recovery loop's probe succeeds, so the next test starts with a connected app.
async function restoreConnection(clock: FakeClock) {
  apiFake.on('GET /auth/connection-check', apiFake.ok({ ok: true }))
  for (let waited = 0; connectionLost.value && waited < 60_000; waited += 5_000) await clock.advance(5_000)
  await settle()
  expect(connectionLost.value).toBe(false)
}

function start() {
  const clock = fakeClock()
  fixedRandom(0)
  signedIn()
  return clock
}

describe('reads while the connection is lost', () => {
  it('holds a read back and sends it when the recovery probe finds the connection again', async () => {
    const clock = start()
    apiFake.on('POST /api/v1/ping', networkError())
    apiFake.on('GET /api/v1/list', apiFake.ok({ items: [] }))
    await expect(postRequest('/api/v1/ping', {})).rejects.toMatchObject({ code: 'ERR_NETWORK' })
    expect(connectionLost.value).toBe(true)
    apiFake.on('GET /auth/connection-check', apiFake.ok({ ok: true }))

    const read = getRequest('/api/v1/list')
    await settle()
    expect(apiFake.sequence()).toEqual(['POST /api/v1/ping'])
    await clock.advance(5_000)
    const response = await read

    expect(response.data).toEqual({ items: [] })
    expect(apiFake.sequence()).toEqual(['POST /api/v1/ping', 'GET /auth/connection-check', 'GET /api/v1/list'])
    expect(connectionLost.value).toBe(false)
  })

  it('fails a held read without sending it when the connection stays lost for ten seconds', async () => {
    const clock = start()
    apiFake.on('POST /api/v1/ping', networkError())
    apiFake.on('GET /api/v1/list', apiFake.ok({ items: [] }))
    apiFake.on('GET /auth/connection-check', networkError())
    await expect(postRequest('/api/v1/ping', {})).rejects.toMatchObject({ code: 'ERR_NETWORK' })

    const refused = expect(getRequest('/api/v1/list')).rejects.toMatchObject({ code: 'ERR_NETWORK' })
    await clock.advance(10_000)
    await refused

    expect(apiFake.sequence()).toEqual(['POST /api/v1/ping', 'GET /auth/connection-check'])
    await restoreConnection(clock)
  })
})

describe('sending reads again', () => {
  it.each([
    ['a 502', badGateway()],
    ['a 503', serviceUnavailable()],
    ['a 504', gatewayTimeout()],
  ])('sends a read again five times after %s with a growing wait, then gives up', async (_name, reply) => {
    const clock = start()
    apiFake.on('GET /api/v1/list', reply)
    const outcome = expect(getRequest('/api/v1/list')).rejects.toMatchObject({ response: { status: reply.kind === 'response' ? reply.status : 0 } })

    await clock.advance(499)
    expect(apiFake.requests).toHaveLength(1)
    await clock.advance(1)
    expect(apiFake.requests).toHaveLength(2)
    await clock.advance(9_000)
    await outcome

    expect(apiFake.requests).toHaveLength(6)
    await restoreConnection(clock)
  })

  it('sends a read again five times after a network error, then gives up', async () => {
    const clock = start()
    apiFake.on('GET /api/v1/list', networkError())
    const outcome = expect(getRequest('/api/v1/list')).rejects.toMatchObject({ code: 'ERR_NETWORK' })

    await clock.advance(9_500)
    await outcome

    expect(apiFake.requests).toHaveLength(6)
    await restoreConnection(clock)
  })

  it.each([
    [500, serverError()],
    [404, notFound()],
    [422, unprocessable()],
  ])('does not send a read again after a %i answer', async (status, reply) => {
    start()
    apiFake.on('GET /api/v1/list', reply)

    await expect(getRequest('/api/v1/list')).rejects.toMatchObject({ response: { status } })

    expect(apiFake.requests).toHaveLength(1)
    expect(connectionLost.value).toBe(false)
  })

  it('returns the answer of the second try when a read fails once and then succeeds', async () => {
    const clock = start()
    apiFake.on('GET /api/v1/list', serviceUnavailable(), apiFake.ok({ items: [1] }))
    const call = getRequest('/api/v1/list')

    await clock.advance(500)
    const response = await call

    expect(response.data).toEqual({ items: [1] })
    expect(apiFake.requests).toHaveLength(2)
    expect(connectionLost.value).toBe(false)
  })

  it('sends a read again only once after a time out', async () => {
    const clock = start()
    apiFake.on('GET /api/v1/slow', apiFake.hold().reply)
    const outcome = expect(getRequest('/api/v1/slow')).rejects.toMatchObject({ code: 'ECONNABORTED' })

    await clock.advance(30_000)
    expect(apiFake.requests).toHaveLength(1)
    await clock.advance(500)
    expect(apiFake.requests).toHaveLength(2)
    await clock.advance(30_000)
    await outcome

    expect(apiFake.requests).toHaveLength(2)
    await restoreConnection(clock)
  })

  it.each([
    ['POST', (path: string) => postRequest(path, {})],
    ['PUT', (path: string) => putRequest(path, {})],
    ['PATCH', (path: string) => patchRequest(path, {})],
    ['DELETE', (path: string) => deleteRequest(path)],
  ])('never sends a %s again after a gateway error', async (verb, send) => {
    const clock = start()
    apiFake.on(`${verb} /api/v1/item`, serviceUnavailable())

    await expect(send('/api/v1/item')).rejects.toMatchObject({ response: { status: 503 } })
    await restoreConnection(clock)
    await clock.advance(60_000)

    expect(apiFake.sequence()).toEqual([`${verb} /api/v1/item`, 'GET /auth/connection-check'])
  })
})

describe('time limits per path', () => {
  it('stops a write after 30 seconds by default', async () => {
    const clock = start()
    apiFake.on('POST /api/v1/work', apiFake.hold().reply)
    let result: string | undefined
    void postRequest('/api/v1/work', {}).then(() => { result = 'answered' }, (error) => { result = error.code })

    await clock.advance(29_999)
    await settle()
    expect(result).toBeUndefined()
    await clock.advance(1)
    await settle()

    expect(result).toBe('ECONNABORTED')
    await restoreConnection(clock)
  })

  it.each([
    ['a git path', '/api/v1/projects/p1/git/pull', {}, 130_000],
    ['a file upload', '/api/v1/groups/g1/files/upload', {}, 130_000],
    ['starting a Flow run', '/api/v1/flows/f1/runs', {}, 130_000],
    ['starting an AI call', '/api/v1/conversations/c1/ai-invoke/start', {}, 130_000],
    ['an approval that carries a git action', '/api/v1/documents/review_transitions/approve', { git_action: 'merge' }, 330_000],
    ['a merge approval', '/api/v1/projects/p1/git/merge/m1/approve', {}, 330_000],
    ['a plain approval', '/api/v1/documents/review_transitions/approve', { decision: 'approve' }, 30_000],
  ])('stops a write for %s after its own limit', async (_name, path, body, limit) => {
    const clock = start()
    apiFake.on(`POST ${path}`, apiFake.hold().reply)
    let result: string | undefined
    void postRequest(path, body).then(() => { result = 'answered' }, (error) => { result = error.code })

    await clock.advance(limit - 1)
    await settle()
    expect(result).toBeUndefined()
    await clock.advance(1)
    await settle()

    expect(result).toBe('ECONNABORTED')
    await restoreConnection(clock)
  })

  it('gives a read of a file tree 130 seconds before it counts as timed out', async () => {
    const clock = start()
    apiFake.on('GET /api/v1/projects/p1/files/tree', apiFake.hold().reply)
    const outcome = expect(getRequest('/api/v1/projects/p1/files/tree')).rejects.toMatchObject({ code: 'ECONNABORTED' })

    // A timeout before 130 seconds would already have sent the read again 500 ms later.
    await clock.advance(130_499)
    expect(apiFake.requests).toHaveLength(1)
    await clock.advance(1)
    expect(apiFake.requests).toHaveLength(2)
    await clock.advance(130_000)
    await outcome

    await restoreConnection(clock)
  })
})
