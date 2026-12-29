import { describe, expect, it } from 'vitest'
import api, { getRequest } from '@shared/api'
import { connectionLost } from '@shared/connectionStatus'
import { fixedRandom } from '@testkit/browser/fixedRandom'
import { locationFake } from '@testkit/browser/locationFake'
import { apiFake } from '@testkit/network/apiFake'
import { networkError, serviceUnavailable, unauthorized } from '@testkit/network/httpErrors'
import { signedIn } from '@testkit/network/signedIn'
import { expiringToken } from '@testkit/seed/shared/expiringToken'
import { fakeClock, type FakeClock } from '@testkit/time/fakeClock'

// After a sleep or a network outage every open screen asks again at once, with a token that has expired meanwhile. The
// token is renewed before any of those requests leaves, so the server does not refuse a whole round of them first.

const renewals = () => apiFake.requests.filter((request) => request.path === '/auth/refresh')
const renewedFor = (seconds: number, clock: FakeClock) => () =>
  apiFake.ok({ access_token: expiringToken(seconds, clock.now()), refresh_token: 'refresh-2' })

function signInExpired(clock: FakeClock) {
  signedIn({ accessToken: expiringToken(-10, clock.now()), refreshToken: 'refresh-1' })
}

describe('a request made with an expired token', () => {
  it('waits for one renewal shared by every request and leaves with the new token', async () => {
    const clock = fakeClock()
    signInExpired(clock)
    apiFake.on('POST /auth/refresh', renewedFor(60, clock))
    for (const name of ['a', 'b']) apiFake.on(`GET /api/v1/${name}`, apiFake.ok({ name }))
    apiFake.on('POST /api/v1/c', apiFake.ok({ name: 'c' }))

    const answers = await Promise.all([getRequest('/api/v1/a'), getRequest('/api/v1/b'), api.post('/api/v1/c', {})])

    expect(answers.map((answer) => answer.data)).toEqual([{ name: 'a' }, { name: 'b' }, { name: 'c' }])
    expect(apiFake.sequence()[0]).toBe('POST /auth/refresh')
    expect(renewals()).toHaveLength(1)
    const sent = apiFake.requests.slice(1).map((request) => request.authorization)
    expect(sent).toEqual(Array(3).fill(`Bearer ${window.__accessToken__}`))
  })

  it('stays home while the server cannot be reached, keeps the session and is sent once the renewal succeeds', async () => {
    const clock = fakeClock()
    fixedRandom(0)
    signInExpired(clock)
    apiFake.on('POST /auth/refresh', networkError(), networkError(), renewedFor(60, clock))
    const read = apiFake.on('GET /api/v1/items', apiFake.ok({ items: [1] }))

    const answer = getRequest('/api/v1/items')
    await clock.advance(0)
    expect(read.requests).toHaveLength(0)
    expect(sessionStorage.getItem('fg_refresh_token')).toBe('refresh-1')
    await clock.advance(500 + 1_000)

    expect((await answer).data).toEqual({ items: [1] })
    expect(read.requests.map((request) => request.authorization)).toEqual([`Bearer ${window.__accessToken__}`])
  })

  it('goes out as it is when the renewal is refused, and its own refusal ends the session', async () => {
    const clock = fakeClock()
    const location = locationFake('http://localhost/app/designer')
    signInExpired(clock)
    apiFake.on('POST /auth/refresh', unauthorized('Refresh token revoked'))
    apiFake.on('GET /api/v1/items', unauthorized())

    await expect(getRequest('/api/v1/items')).rejects.toMatchObject({ response: { status: 401 } })

    expect(sessionStorage.getItem('fg_refresh_token')).toBeNull()
    expect(location.navigations.map((navigation) => navigation.url)).toEqual([expect.stringContaining('/login')])
  })

  it('does not renew before every request when the clock of this computer runs ahead of the server', async () => {
    const clock = fakeClock()
    signInExpired(clock)
    // Even the token the server has only just issued looks expired here.
    apiFake.on('POST /auth/refresh', renewedFor(-5, clock))
    apiFake.on('GET /api/v1/items', apiFake.ok({ items: [1] }))

    for (let round = 0; round < 3; round += 1) await getRequest('/api/v1/items')

    expect(apiFake.sequence()).toEqual(['POST /auth/refresh', ...Array(3).fill('GET /api/v1/items')])

    // A refused request still renews; once a new token looks good again, the clock is relied on again.
    apiFake.on('GET /api/v1/items', unauthorized(), apiFake.ok({ items: [1] }))
    apiFake.on('POST /auth/refresh', renewedFor(60, clock))
    await getRequest('/api/v1/items')
    signInExpired(clock)
    const before = renewals().length
    await getRequest('/api/v1/items')
    expect(renewals()).toHaveLength(before + 1)
    expect(apiFake.sequence().slice(-2)).toEqual(['POST /auth/refresh', 'GET /api/v1/items'])
  })
})

describe('the recovery probe with an expired token', () => {
  it('renews the token before it checks the connection', async () => {
    const clock = fakeClock()
    signedIn({ accessToken: expiringToken(4, clock.now()), refreshToken: 'refresh-1' })
    apiFake.on('POST /api/v1/write', serviceUnavailable())
    apiFake.on('POST /auth/refresh', renewedFor(60, clock))
    const probe = apiFake.on('GET /auth/connection-check', apiFake.ok({ ok: true }))

    await api.post('/api/v1/write', {}).catch(() => {})
    expect(connectionLost.value).toBe(true)
    await clock.advance(5_000)

    expect(apiFake.sequence()).toEqual(['POST /api/v1/write', 'POST /auth/refresh', 'GET /auth/connection-check'])
    expect(probe.requests[0]!.authorization).toBe(`Bearer ${window.__accessToken__}`)
    expect(connectionLost.value).toBe(false)
  })
})
