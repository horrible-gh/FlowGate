import { afterEach, beforeAll, describe, expect, it } from 'vitest'
import { locationFake } from '@testkit/browser/locationFake'
import { apiFake } from '@testkit/network/apiFake'
import { networkError, serverError, unauthorized } from '@testkit/network/httpErrors'
import {
  ADMIN_ME,
  STORED_TOKEN,
  advanceUntil,
  expectNoManagementDom,
  expectStartupLoadingOnly,
  locationPath,
  pageElement,
  requestLines,
  serveStartup,
  startApp,
  startAppHere,
  storeToken,
  unmountStartedApp,
  warmApp,
} from '@testkit/seed/app/appBootstrap'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'

// What the start does with the session: an answer-less /auth/me keeps it, a refused or missing token goes to /login.

beforeAll(async () => {
  await warmApp()
})

afterEach(() => {
  unmountStartedApp()
})

describe('a /auth/me that gives no verdict keeps the session', () => {
  // A network drop or a server error (a browser refresh while the server restarts) says nothing about the session: the token stays, the
  // app opens on the requested URL instead of /login, and /auth/me is asked again in the background.
  it.each([
    ['a network error', networkError()],
    ['a server error', serverError()],
  ])('%s on /auth/me keeps the token, opens the app and asks again', async (_kind, failure) => {
    storeToken()
    const clock = fakeClock()
    const { me } = serveStartup()
    apiFake.on('GET /auth/connection-check', apiFake.ok({ ok: true }))
    // The first read waits for the test; later reads fail the same way until the server is reachable again.
    let reachable = false
    apiFake.on('GET /auth/me', me.reply, () => (reachable ? apiFake.ok(ADMIN_ME) : failure))
    const asks = () => requestLines().filter((line) => line === 'GET /auth/me')
    const router = await startApp('/projects?tab=x')
    expectStartupLoadingOnly(router, '/projects?tab=x')

    me.release(failure)
    // A network error is re-sent by the api layer first, so the app opens only after those tries ran out.
    await advanceUntil(clock, () => pageElement('.gui-app-shell') !== null)

    expect(locationPath()).toBe('/app/projects?tab=x')
    expect(router.currentRoute.value.fullPath).toBe('/projects?tab=x')
    expect(sessionStorage.getItem('fg_access_token')).toBe(STORED_TOKEN)
    expect(window.__accessToken__).toBe(STORED_TOKEN)

    // The background re-ask: exactly one more read, answered, and the session stays.
    const before = asks().length
    reachable = true
    await advanceUntil(clock, () => asks().length > before)
    expect(asks()).toHaveLength(before + 1)
    expect(sessionStorage.getItem('fg_access_token')).toBe(STORED_TOKEN)
  })
})

describe('the sign-in redirect contract', () => {
  async function refuseStoredToken() {
    storeToken()
    const { me } = serveStartup()
    const address = locationFake(`${window.location.origin}/app/settings/manage/users`)
    await startAppHere()
    expect(pageElement('#app [data-testid="app-startup-loading"]')).not.toBeNull()
    expect(requestLines()).toEqual(['GET /auth/me'])

    me.release(unauthorized())
    await waitUntil(() => address.navigations.length > 0)
    await settle()

    return address
  }

  it.fails('product bug: a refused token nests the login path instead of preserving the original next page', async () => {
    const address = await refuseStoredToken()
    // The api layer and router guard must both preserve the same original requested page.
    const expected = `${window.location.origin}/login?next=${encodeURIComponent('/app/settings/manage/users')}`
    expect([...new Set(address.navigations.map((move) => move.url))]).toEqual([expected])
  })

  it('a refused token clears the session and mounts no protected page', async () => {
    await refuseStoredToken()
    expect(sessionStorage.getItem('fg_access_token')).toBeNull()
    expect(window.__accessToken__).toBeUndefined()
    expect(pageElement('.gui-app-shell')).toBeNull()
    expectNoManagementDom()
    expect(requestLines()).toEqual(['GET /auth/me'])
  })

  it('sends a missing token straight to /login with the requested page as next and shows no loading state', async () => {
    serveStartup()
    const address = locationFake(`${window.location.origin}/app/settings/manage/users`)
    await startAppHere()
    await waitUntil(() => address.navigations.length > 0)
    await settle()

    expect(address.navigations).toEqual([
      { kind: 'href', url: `${window.location.origin}/login?next=${encodeURIComponent('/app/settings/manage/users')}` },
    ])
    expect(pageElement('[data-testid="app-startup-loading"]')).toBeNull()
    expect(pageElement('.gui-app-shell')).toBeNull()
    expect(requestLines()).toEqual([])
  })
})
