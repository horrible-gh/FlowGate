import { describe, expect, it, vi } from 'vitest'
import { REFRESH_MUTEX_KEY } from '@shared/apiRefreshLock'
import { broadcastChannelFake } from '@testkit/browser/broadcastChannelFake'
import { apiFake } from '@testkit/network/apiFake'
import { unauthorized } from '@testkit/network/httpErrors'
import { signedIn } from '@testkit/network/signedIn'
import { fakeClock } from '@testkit/time/fakeClock'

// Over plain HTTP the browser has no Web Locks, and two remember-me tabs whose tokens expire together both found the
// refresh token expired and sent it. The refresh now takes a local storage mutex, and the tab that waits reuses the
// rotation the other tab published.

type ApiModule = typeof import('@shared/api')

// One tab is one copy of the api module; the tabs share the storage of the page.
async function openTab(): Promise<ApiModule> {
  vi.resetModules()
  return import('@shared/api')
}

describe('refreshing in two tabs without Web Locks', () => {
  it('sends the refresh request once when two remember-me tabs find their token expired together', async () => {
    const clock = fakeClock()
    const channels = broadcastChannelFake()
    signedIn({ accessToken: 'old-access', refreshToken: 'R0', refreshStorage: 'local' })
    const refresh = apiFake.hold()
    apiFake.on('POST /auth/refresh', refresh.reply)
    apiFake.on('GET /api/v1/items', unauthorized(), unauthorized(), apiFake.ok({ items: [1] }))
    const tabA = await openTab()
    const tabB = await openTab()
    expect(tabA).not.toBe(tabB)

    const readA = tabA.getRequest('/api/v1/items')
    const readB = tabB.getRequest('/api/v1/items')
    await clock.advance(1_000)
    refresh.release(apiFake.ok({ access_token: 'new-access', refresh_token: 'R1' }))
    await clock.advance(1_000)
    const [responseA, responseB] = await Promise.all([readA, readB])

    const refreshes = apiFake.requests.filter((request) => request.path === '/auth/refresh')
    expect(refreshes).toHaveLength(1)
    expect(refreshes[0]!.body).toEqual({ refresh_token: 'R0' })
    expect(responseA.data).toEqual({ items: [1] })
    expect(responseB.data).toEqual({ items: [1] })
    const reads = apiFake.requests.filter((request) => request.path === '/api/v1/items')
    expect(reads.map((request) => request.authorization)).toEqual([
      'Bearer old-access',
      'Bearer old-access',
      'Bearer new-access',
      'Bearer new-access',
    ])
    expect(localStorage.getItem('fg_refresh_token')).toBe('R1')
    expect(localStorage.getItem(REFRESH_MUTEX_KEY)).toBeNull()
    expect(channels.posted('fg_auth').map((message) => message.data)).toEqual([{ type: 'token', access: 'new-access' }])
  })
})
