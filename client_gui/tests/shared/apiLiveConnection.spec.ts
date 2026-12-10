import { describe, expect, it } from 'vitest'
import { deleteRequest, getRequest, patchRequest, postRequest, putRequest } from '@shared/api'
import { connectionLost } from '@shared/connectionStatus'
import { apiFake } from '@testkit/network/apiFake'
import { conflict, networkError, notFound } from '@testkit/network/httpErrors'
import { signedIn } from '@testkit/network/signedIn'
import { fakeClock, type FakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

// A network error starts the connection recovery loop; let its first probe succeed so the next test starts connected.
async function restoreConnection(clock: FakeClock) {
  apiFake.on('GET /auth/connection-check', apiFake.ok({ ok: true }))
  await clock.advance(5_000)
  await settle()
  expect(connectionLost.value).toBe(false)
}

describe('requests on a live connection', () => {
  it('returns the body of a successful read and sends the access token with the query', async () => {
    signedIn({ accessToken: 'token-a' })
    apiFake.on('GET /api/v1/projects', apiFake.ok({ projects: [{ id: 'p1' }] }))

    const response = await getRequest('/api/v1/projects', { status: 'active' })

    expect(response.status).toBe(200)
    expect(response.data).toEqual({ projects: [{ id: 'p1' }] })
    expect(apiFake.requests).toHaveLength(1)
    expect(apiFake.requests[0]).toMatchObject({
      method: 'GET',
      path: '/api/v1/projects',
      query: { status: 'active' },
      authorization: 'Bearer token-a',
    })
  })

  it('hands the status and body of a failed read to the caller and sends it once', async () => {
    signedIn()
    apiFake.on('GET /api/v1/missing', notFound('No such thing'))

    await expect(getRequest('/api/v1/missing')).rejects.toMatchObject({
      response: { status: 404, data: { detail: 'No such thing' } },
    })

    expect(apiFake.sequence()).toEqual(['GET /api/v1/missing'])
  })

  it('hands the status and body of a refused write to the caller and sends it once', async () => {
    signedIn()
    apiFake.on('POST /api/v1/items', conflict('Name taken'))

    await expect(postRequest('/api/v1/items', { name: 'a' })).rejects.toMatchObject({
      response: { status: 409, data: { detail: 'Name taken' } },
    })

    expect(apiFake.requests).toHaveLength(1)
    expect(apiFake.requests[0]).toMatchObject({ method: 'POST', path: '/api/v1/items', body: { name: 'a' } })
  })

  it('reports a network error of a write to the caller without sending the write again', async () => {
    const clock = fakeClock()
    signedIn()
    apiFake.on('POST /api/v1/items', networkError())

    await expect(postRequest('/api/v1/items', { name: 'a' })).rejects.toMatchObject({ code: 'ERR_NETWORK', message: 'Network Error' })

    expect(apiFake.requests).toHaveLength(1)
    expect(connectionLost.value).toBe(true)
    await restoreConnection(clock)
  })

  it('records the verb, path, body and token of every write in the order they were sent', async () => {
    signedIn({ accessToken: 'token-w' })
    for (const verb of ['POST', 'PUT', 'PATCH', 'DELETE']) apiFake.on(`${verb} /api/v1/things/:id`, apiFake.ok({ done: true }))

    await postRequest('/api/v1/things/1', { a: 1 })
    await putRequest('/api/v1/things/2', { b: 2 })
    await patchRequest('/api/v1/things/3', { c: 3 })
    await deleteRequest('/api/v1/things/4')

    expect(apiFake.sequence()).toEqual(['POST /api/v1/things/1', 'PUT /api/v1/things/2', 'PATCH /api/v1/things/3', 'DELETE /api/v1/things/4'])
    expect(apiFake.requests.map((request) => request.body)).toEqual([{ a: 1 }, { b: 2 }, { c: 3 }, null])
    expect(apiFake.requests.map((request) => request.authorization)).toEqual(Array(4).fill('Bearer token-w'))
  })
})

describe('requests nobody planned for', () => {
  it('records an unplanned request, fails it as a network error and reports it at the end of the test', async () => {
    const clock = fakeClock()
    signedIn()

    await expect(postRequest('/api/v1/unplanned', { a: 1 })).rejects.toMatchObject({ code: 'ERR_NETWORK' })

    expect(apiFake.unmatched.map((request) => `${request.method} ${request.path}`)).toEqual(['POST /api/v1/unplanned'])
    expect(() => apiFake.assertNoUnmatched()).toThrow('POST /api/v1/unplanned')
    expect(apiFake.takeUnmatched()).toHaveLength(1)
    expect(() => apiFake.assertNoUnmatched()).not.toThrow()
    await restoreConnection(clock)
  })

  it('lists several unplanned requests in the order they were sent, and a reply for another verb does not answer', async () => {
    const clock = fakeClock()
    signedIn()
    apiFake.on('GET /api/v1/two', apiFake.ok({ ok: true }))

    await Promise.allSettled([
      postRequest('/api/v1/one', {}),
      putRequest('/api/v1/two', {}),
      deleteRequest('/api/v1/three'),
    ])

    expect(apiFake.takeUnmatched().map((request) => `${request.method} ${request.path}`)).toEqual([
      'POST /api/v1/one',
      'PUT /api/v1/two',
      'DELETE /api/v1/three',
    ])
    await restoreConnection(clock)
  })
})
