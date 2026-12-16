import { describe, expect, it } from 'vitest'
import { buildRefreshFailureRedirect, getRequest, isAuthRejection } from '@shared/api'
import { locationFake, type LocationFake } from '@testkit/browser/locationFake'
import { apiFake } from '@testkit/network/apiFake'
import { networkError, serviceUnavailable, unauthorized } from '@testkit/network/httpErrors'
import { signedIn } from '@testkit/network/signedIn'
import { fakeClock } from '@testkit/time/fakeClock'

// A stale access token plus a missing or invalid refresh token used to send the browser to '/', throwing away the page
// the person was on. The redirect keeps a page under /app as the return path and sends every other location to plain
// /login. Only a definitive answer from the server ends the session; a refresh that reached no verdict keeps it.

const ITEMS = '/api/v1/items'
const RETURN_TO_PROJECTS = `http://localhost/login?next=${encodeURIComponent('/app/projects?tab=x')}`

describe('the sign-in address after a failed refresh', () => {
  it('keeps a page under /app as the return path', () => {
    locationFake('http://localhost/app/projects?tab=x')

    expect(buildRefreshFailureRedirect()).toBe(`/login?next=${encodeURIComponent('/app/projects?tab=x')}`)
  })

  it('falls back to plain /login for a location outside the allow-list', () => {
    locationFake('http://localhost/some-other-page')

    expect(buildRefreshFailureRedirect()).toBe('/login')
  })

  it('no longer carries the removed /main location as the return path', () => {
    locationFake('http://localhost/main')

    expect(buildRefreshFailureRedirect()).toBe('/login')
  })
})

describe('a refused session goes back to the sign-in page', () => {
  it('sends a deep link with a stale token and no refresh token to /login with the return path', async () => {
    const location = locationFake('http://localhost/app/projects?tab=x')
    signedIn({ accessToken: 'stale-access-token' })
    apiFake.on(`GET ${ITEMS}`, unauthorized())

    await expect(getRequest(ITEMS)).rejects.toMatchObject({ code: 'ERR_NO_REFRESH_TOKEN' })

    expect(apiFake.sequence()).toEqual([`GET ${ITEMS}`])
    expect(location.navigations).toEqual([{ kind: 'href', url: RETURN_TO_PROJECTS }])
    expect(sessionStorage.getItem('fg_access_token')).toBeNull()
    expect(window.__accessToken__).toBeUndefined()
  })

  it('sends an invalid refresh token on /main to plain /login', async () => {
    const location = locationFake('http://localhost/main')
    signedIn({ accessToken: 'stale-access-token', refreshToken: 'invalid-refresh-token' })
    apiFake.on(`GET ${ITEMS}`, unauthorized())
    apiFake.on('POST /auth/refresh', unauthorized('invalid_refresh'))

    await expect(getRequest(ITEMS)).rejects.toMatchObject({ response: { status: 401 } })

    expect(apiFake.sequence()).toEqual([`GET ${ITEMS}`, 'POST /auth/refresh'])
    expect(location.navigations).toEqual([{ kind: 'href', url: 'http://localhost/login' }])
  })

  it('sends an invalid refresh token on a location outside the allow-list to /login', async () => {
    const location = locationFake('http://localhost/some-other-page')
    signedIn({ accessToken: 'stale-access-token', refreshToken: 'invalid-refresh-token' })
    apiFake.on(`GET ${ITEMS}`, unauthorized())
    apiFake.on('POST /auth/refresh', unauthorized('invalid_refresh'))

    await expect(getRequest(ITEMS)).rejects.toMatchObject({ response: { status: 401 } })

    expect(apiFake.sequence()).toEqual([`GET ${ITEMS}`, 'POST /auth/refresh'])
    expect(location.navigations).toEqual([{ kind: 'href', url: 'http://localhost/login' }])
  })
})

describe('a refresh that reaches no verdict keeps the session', () => {
  function arrangeSession(): LocationFake {
    const location = locationFake('http://localhost/app/projects?tab=x')
    signedIn({ accessToken: 'stale-access-token', refreshToken: 'valid-refresh-token', refreshStorage: 'local' })
    apiFake.on(`GET ${ITEMS}`, unauthorized())
    return location
  }

  function expectSessionKept(location: LocationFake) {
    expect(location.navigations).toEqual([])
    expect(sessionStorage.getItem('fg_access_token')).toBe('stale-access-token')
    expect(window.__accessToken__).toBe('stale-access-token')
    expect(localStorage.getItem('fg_refresh_token')).toBe('valid-refresh-token')
  }

  it('keeps every token and stays on the page when the refresh fails with a network error', async () => {
    const clock = fakeClock()
    const location = arrangeSession()
    apiFake.on('POST /auth/refresh', networkError())

    const outcome = expect(getRequest(ITEMS)).rejects.toMatchObject({ code: 'ERR_NETWORK' })
    await clock.advance(1_000)
    await outcome

    expect(apiFake.sequence()).toEqual([`GET ${ITEMS}`, 'POST /auth/refresh'])
    expectSessionKept(location)
  })

  it('keeps the session when the refresh times out', async () => {
    const clock = fakeClock()
    const location = arrangeSession()
    apiFake.on('POST /auth/refresh', apiFake.hold().reply)

    const outcome = expect(getRequest(ITEMS)).rejects.toMatchObject({ code: 'ECONNABORTED' })
    await clock.advance(31_000)
    await outcome

    expect(apiFake.sequence()).toEqual([`GET ${ITEMS}`, 'POST /auth/refresh'])
    expectSessionKept(location)
  })

  it('keeps the session when the refresh answers 503', async () => {
    const clock = fakeClock()
    const location = arrangeSession()
    apiFake.on('POST /auth/refresh', serviceUnavailable())

    const outcome = expect(getRequest(ITEMS)).rejects.toMatchObject({ response: { status: 503 } })
    await clock.advance(1_000)
    await outcome

    expect(apiFake.sequence()).toEqual([`GET ${ITEMS}`, 'POST /auth/refresh'])
    expectSessionKept(location)
  })

  it('still ends the session when the refresh answers 401 because the session was revoked', async () => {
    const clock = fakeClock()
    const location = arrangeSession()
    apiFake.on('POST /auth/refresh', unauthorized('session_revoked'))

    const outcome = expect(getRequest(ITEMS)).rejects.toMatchObject({ response: { status: 401 } })
    await clock.advance(1_000)
    await outcome

    expect(location.navigations).toEqual([{ kind: 'href', url: RETURN_TO_PROJECTS }])
    expect(sessionStorage.getItem('fg_access_token')).toBeNull()
    expect(localStorage.getItem('fg_refresh_token')).toBeNull()
  })

  it('tells a verdict of the server apart from a failed connection', () => {
    expect(isAuthRejection({ response: { status: 401 } })).toBe(true)
    expect(isAuthRejection({ response: { status: 403 } })).toBe(true)
    expect(isAuthRejection({ code: 'ERR_NO_REFRESH_TOKEN' })).toBe(true)
    expect(isAuthRejection({ code: 'ERR_NETWORK' })).toBe(false)
    expect(isAuthRejection({ code: 'ECONNABORTED' })).toBe(false)
    expect(isAuthRejection({ response: { status: 502 } })).toBe(false)
    expect(isAuthRejection({ response: { status: 503 } })).toBe(false)
    expect(isAuthRejection(null)).toBe(false)
  })
})
