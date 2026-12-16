import { describe, expect, it } from 'vitest'
import { getRequest } from '@shared/api'
import { apiFake } from '@testkit/network/apiFake'
import { serviceUnavailable, unauthorized } from '@testkit/network/httpErrors'
import { signedIn } from '@testkit/network/signedIn'
import { locationFake } from '@testkit/browser/locationFake'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'

const NEW_TOKENS = { access_token: 'new-access', refresh_token: 'refresh-2' }
const refreshRequests = () => apiFake.requests.filter((request) => request.path === '/auth/refresh')

describe('token refresh after an expired token', () => {
  it('refreshes once and sends the original request again with the new token', async () => {
    signedIn({ accessToken: 'old-access', refreshToken: 'refresh-1' })
    apiFake.on('GET /api/v1/items', unauthorized(), apiFake.ok({ items: [1] }))
    apiFake.on('POST /auth/refresh', apiFake.ok(NEW_TOKENS))

    const response = await getRequest('/api/v1/items')

    expect(response.data).toEqual({ items: [1] })
    expect(apiFake.sequence()).toEqual(['GET /api/v1/items', 'POST /auth/refresh', 'GET /api/v1/items'])
    expect(apiFake.requests.map((request) => request.authorization)).toEqual(['Bearer old-access', null, 'Bearer new-access'])
    expect(apiFake.requests[1]!.body).toEqual({ refresh_token: 'refresh-1' })
    expect(sessionStorage.getItem('fg_refresh_token')).toBe('refresh-2')
  })

  it('refreshes only once when several requests expire at the same time', async () => {
    signedIn({ accessToken: 'old-access', refreshToken: 'refresh-1' })
    const refresh = apiFake.hold()
    for (const name of ['a', 'b', 'c']) apiFake.on(`GET /api/v1/${name}`, unauthorized(), apiFake.ok({ name }))
    apiFake.on('POST /auth/refresh', refresh.reply)

    const calls = Promise.all([getRequest('/api/v1/a'), getRequest('/api/v1/b'), getRequest('/api/v1/c')])
    await waitUntil(() => apiFake.requests.length >= 4)
    await settle(2)
    refresh.release(apiFake.ok(NEW_TOKENS))
    const responses = await calls

    expect(responses.map((response) => response.data)).toEqual([{ name: 'a' }, { name: 'b' }, { name: 'c' }])
    expect(refreshRequests()).toHaveLength(1)
    const sequence = apiFake.sequence()
    expect(sequence.slice(0, 4)).toEqual(['GET /api/v1/a', 'GET /api/v1/b', 'GET /api/v1/c', 'POST /auth/refresh'])
    expect(sequence.slice(4).sort()).toEqual(['GET /api/v1/a', 'GET /api/v1/b', 'GET /api/v1/c'])
    const tokens = apiFake.requests.filter((request) => request.path !== '/auth/refresh').map((request) => request.authorization)
    expect(tokens.filter((token) => token === 'Bearer old-access')).toHaveLength(3)
    expect(tokens.filter((token) => token === 'Bearer new-access')).toHaveLength(3)
  })

  it('does not refresh a second time when the sent-again request is refused again', async () => {
    signedIn({ accessToken: 'old-access', refreshToken: 'refresh-1' })
    apiFake.on('GET /api/v1/items', unauthorized())
    apiFake.on('POST /auth/refresh', apiFake.ok(NEW_TOKENS))

    await expect(getRequest('/api/v1/items')).rejects.toMatchObject({ response: { status: 401 } })

    expect(apiFake.sequence()).toEqual(['GET /api/v1/items', 'POST /auth/refresh', 'GET /api/v1/items'])
  })

  it('keeps the session and fails the request when the refresh gets a server error', async () => {
    signedIn({ accessToken: 'old-access', refreshToken: 'refresh-1' })
    apiFake.on('GET /api/v1/items', unauthorized())
    apiFake.on('POST /auth/refresh', serviceUnavailable())

    await expect(getRequest('/api/v1/items')).rejects.toMatchObject({ response: { status: 503 } })

    expect(apiFake.sequence()).toEqual(['GET /api/v1/items', 'POST /auth/refresh'])
    expect(sessionStorage.getItem('fg_refresh_token')).toBe('refresh-1')
    expect(window.__accessToken__).toBe('old-access')
  })

  it('ends the session and goes to the sign-in page when the refresh is refused', async () => {
    const location = locationFake('http://localhost/app/designer')
    signedIn({ accessToken: 'old-access', refreshToken: 'refresh-1' })
    apiFake.on('GET /api/v1/items', unauthorized())
    apiFake.on('POST /auth/refresh', unauthorized('Refresh token revoked'))

    await expect(getRequest('/api/v1/items')).rejects.toMatchObject({ response: { status: 401 } })

    expect(apiFake.sequence()).toEqual(['GET /api/v1/items', 'POST /auth/refresh'])
    expect(sessionStorage.getItem('fg_refresh_token')).toBeNull()
    expect(window.__accessToken__).toBeUndefined()
    expect(location.navigations).toHaveLength(1)
    expect(location.navigations[0]!.url).toContain('/login')
  })
})
