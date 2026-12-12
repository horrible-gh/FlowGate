import { describe, expect, it } from 'vitest'
import { businessUnauthorized, postRequest } from '@shared/api'
import { locationFake } from '@testkit/browser/locationFake'
import { apiFake } from '@testkit/network/apiFake'
import { unauthorized } from '@testkit/network/httpErrors'
import { signedIn } from '@testkit/network/signedIn'

// A 401 the request declared as its own refusal goes back to the caller as it came: no refresh, no re-send, no sign-out.
// Every other 401, on the same path too, is still a session end that is refreshed once and sent again.

const CHANGE = '/auth/password/change'
const BODY = { current_password: 'WrongP@ssw0rd1', new_password: 'NewSecureP@ss123' }
const NEW_TOKENS = { access_token: 'new-access', refresh_token: 'refresh-2' }
const PAGE = 'http://localhost/app/settings/me/security'
const declared = () => businessUnauthorized(['current_password_incorrect'])
const wrongPassword = { response: { status: 401, data: { detail: 'current_password_incorrect' } } }
const changeRequests = () => apiFake.requests.filter((request) => request.path === CHANGE)

describe('a 401 whose detail the request declared', () => {
  it('is handed back without a refresh token, and the session and the page stay', async () => {
    const location = locationFake(PAGE)
    signedIn({ accessToken: 'access-1' })
    apiFake.on(`POST ${CHANGE}`, unauthorized('current_password_incorrect'))

    await expect(postRequest(CHANGE, BODY, declared())).rejects.toMatchObject(wrongPassword)

    expect(apiFake.sequence()).toEqual([`POST ${CHANGE}`])
    expect(location.navigations).toEqual([])
    expect(window.__accessToken__).toBe('access-1')
    expect(sessionStorage.getItem('fg_access_token')).toBe('access-1')
  })

  it('is neither refreshed nor sent again when a refresh token is stored', async () => {
    const location = locationFake(PAGE)
    signedIn({ accessToken: 'access-1', refreshToken: 'refresh-1' })
    apiFake.on(`POST ${CHANGE}`, unauthorized('current_password_incorrect'))
    apiFake.on('POST /auth/refresh', apiFake.ok(NEW_TOKENS))

    await expect(postRequest(CHANGE, BODY, declared())).rejects.toMatchObject(wrongPassword)

    expect(apiFake.sequence()).toEqual([`POST ${CHANGE}`])
    expect(location.navigations).toEqual([])
    expect(window.__accessToken__).toBe('access-1')
    expect(sessionStorage.getItem('fg_refresh_token')).toBe('refresh-1')
  })
})

describe('a session 401 on a request that declared another detail', () => {
  it('refreshes once and sends the same body again with the new token', async () => {
    const location = locationFake(PAGE)
    signedIn({ accessToken: 'access-1', refreshToken: 'refresh-1' })
    apiFake.on(`POST ${CHANGE}`, unauthorized('Token has expired'), apiFake.ok({ message: 'Password changed successfully' }))
    apiFake.on('POST /auth/refresh', apiFake.ok(NEW_TOKENS))

    const response = await postRequest(CHANGE, BODY, declared())

    expect(response.data).toEqual({ message: 'Password changed successfully' })
    expect(apiFake.sequence()).toEqual([`POST ${CHANGE}`, 'POST /auth/refresh', `POST ${CHANGE}`])
    expect(changeRequests().map((request) => request.authorization)).toEqual(['Bearer access-1', 'Bearer new-access'])
    expect(changeRequests().map((request) => request.body)).toEqual([BODY, BODY])
    expect(location.navigations).toEqual([])
  })

  it('hands back the declared answer of the re-sent request without a second refresh', async () => {
    const location = locationFake(PAGE)
    signedIn({ accessToken: 'access-1', refreshToken: 'refresh-1' })
    apiFake.on(`POST ${CHANGE}`, unauthorized('Token has expired'), unauthorized('current_password_incorrect'))
    apiFake.on('POST /auth/refresh', apiFake.ok(NEW_TOKENS))

    await expect(postRequest(CHANGE, BODY, declared())).rejects.toMatchObject(wrongPassword)

    expect(apiFake.sequence()).toEqual([`POST ${CHANGE}`, 'POST /auth/refresh', `POST ${CHANGE}`])
    expect(location.navigations).toEqual([])
    expect(window.__accessToken__).toBe('new-access')
    expect(sessionStorage.getItem('fg_refresh_token')).toBe('refresh-2')
  })

  it('still ends the session when the refresh is refused', async () => {
    const location = locationFake(PAGE)
    signedIn({ accessToken: 'access-1', refreshToken: 'refresh-1' })
    apiFake.on(`POST ${CHANGE}`, unauthorized('Token has expired'))
    apiFake.on('POST /auth/refresh', unauthorized('Token has expired'))

    await expect(postRequest(CHANGE, BODY, declared())).rejects.toMatchObject({ response: { status: 401 } })

    expect(apiFake.sequence()).toEqual([`POST ${CHANGE}`, 'POST /auth/refresh'])
    expect(location.navigations).toEqual([
      { kind: 'href', url: `http://localhost/login?next=${encodeURIComponent('/app/settings/me/security')}` },
    ])
    expect(window.__accessToken__).toBeUndefined()
    expect(sessionStorage.getItem('fg_refresh_token')).toBeNull()
  })

  it('treats a session-level detail outside the declaration as a session end', async () => {
    signedIn({ accessToken: 'access-1', refreshToken: 'refresh-1' })
    apiFake.on(`POST ${CHANGE}`, unauthorized('session_revoked'), apiFake.ok({ message: 'Password changed successfully' }))
    apiFake.on('POST /auth/refresh', apiFake.ok(NEW_TOKENS))

    await postRequest(CHANGE, BODY, declared())

    expect(apiFake.sequence()).toEqual([`POST ${CHANGE}`, 'POST /auth/refresh', `POST ${CHANGE}`])
  })
})

describe('the declaration belongs to the request', () => {
  it('does not spare a request without it, whatever the detail says', async () => {
    signedIn({ accessToken: 'access-1', refreshToken: 'refresh-1' })
    apiFake.on(`POST ${CHANGE}`, unauthorized('current_password_incorrect'))
    apiFake.on('POST /auth/refresh', apiFake.ok(NEW_TOKENS))

    await expect(postRequest(CHANGE, BODY)).rejects.toMatchObject(wrongPassword)

    expect(apiFake.sequence()).toEqual([`POST ${CHANGE}`, 'POST /auth/refresh', `POST ${CHANGE}`])
  })

  it('hands back every 401 of a request that declared them all', async () => {
    const location = locationFake('http://localhost/login')
    signedIn({ accessToken: 'access-1', refreshToken: 'refresh-1' })
    apiFake.on('POST /auth/totp', unauthorized('invalid_code'), unauthorized('token_expired'))
    apiFake.on('POST /auth/refresh', apiFake.ok(NEW_TOKENS))

    const body = { temp_token: 't-1', code: '123456' }
    await expect(postRequest('/auth/totp', body, businessUnauthorized(true)))
      .rejects.toMatchObject({ response: { status: 401, data: { detail: 'invalid_code' } } })
    await expect(postRequest('/auth/totp', body, businessUnauthorized(true)))
      .rejects.toMatchObject({ response: { status: 401, data: { detail: 'token_expired' } } })

    expect(apiFake.sequence()).toEqual(['POST /auth/totp', 'POST /auth/totp'])
    expect(location.navigations).toEqual([])
    expect(sessionStorage.getItem('fg_refresh_token')).toBe('refresh-1')
  })
})
