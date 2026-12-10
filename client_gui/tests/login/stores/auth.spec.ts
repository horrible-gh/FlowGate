import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, describe, expect, it } from 'vitest'
import { authRedirect, useAuthStore } from '@/login/stores/auth'
import { locationFake, type LocationFake } from '@testkit/browser/locationFake'
import { apiFake } from '@testkit/network/apiFake'
import { httpError, notFound, unauthorized } from '@testkit/network/httpErrors'
import { signedIn } from '@testkit/network/signedIn'
import { landingUrl, lockedAnswer, sentBodies, sentRequests, serveSignIn, tokenAnswer } from '@testkit/seed/login/signInReplies'

// The sign-in state machine of the login page: the same steps and API calls as before, landing on /app (or an
// allow-listed `next`) once the person is signed in.

let address: LocationFake

beforeEach(() => {
  setActivePinia(createPinia())
  serveSignIn()
  // A finished sign-in leaves the page: the move is recorded, nothing navigates.
  address = locationFake()
})

const alice = { username: 'alice', password: 'secret', remember_me: false }
const landing = [{ kind: 'replace', url: landingUrl() }]

describe('the sign-in state machine', () => {
  it('moves to the code step when the server asks for a code', async () => {
    apiFake.on('POST /auth/login', apiFake.ok({ totp_required: true, temp_token: 'temp-123' }))
    const store = useAuthStore()

    await store.login(alice)

    expect(sentBodies('POST', '/auth/login')).toEqual([alice])
    expect(store.state).toBe('TOTP_INPUT')
    expect(store.tempToken).toBe('temp-123')
  })

  it('stores the tokens and leaves for the landing page on a direct sign-in', async () => {
    apiFake.on('POST /auth/login', apiFake.ok(tokenAnswer(1)))
    const store = useAuthStore()

    await store.login({ ...alice, remember_me: true })

    expect(store.state).toBe('SUCCESS')
    expect(window.__accessToken__).toBe('access-1')
    expect(sessionStorage.getItem('fg_access_token')).toBe('access-1')
    expect(localStorage.getItem('fg_refresh_token')).toBe('refresh-1')
    expect(sentRequests('GET', '/auth/me')).toHaveLength(1)
    expect(address.navigations).toEqual(landing)
  })

  it('counts failed attempts on invalid credentials', async () => {
    // The server answers a wrong password with 400 (a 401 would start the api layer's session-ended redirect).
    apiFake.on('POST /auth/login', httpError(400, { detail: 'invalid_credentials' }))
    const store = useAuthStore()

    await store.login({ ...alice, password: 'wrong' })
    await store.login({ ...alice, password: 'wrong' })

    expect(store.state).toBe('ERROR')
    expect(store.error).toBe('invalid_credentials')
    expect(store.failedCount).toBe(2)
  })

  it('moves to the locked step on a 423 answer', async () => {
    apiFake.on('POST /auth/login', lockedAnswer('2030-01-01T00:00:00Z'))
    const store = useAuthStore()

    await store.login({ ...alice, password: 'wrong' })

    expect(sentBodies('POST', '/auth/login')).toHaveLength(1)
    expect(store.state).toBe('LOCKED')
  })

  // The server sends the unlock time inside `detail` ({ detail: { code, locked_until }}). The api layer replaces `detail` of
  // every 423 with its run-lock hint and the store reads `locked_until` from the top of the answer, so the locked step never
  // knows when the account opens again.
  it.fails('product bug: the locked step has no unlock time because the one the server sends in detail never reaches the store', async () => {
    apiFake.on('POST /auth/login', lockedAnswer('2030-01-01T00:00:00Z'))
    const store = useAuthStore()

    await store.login({ ...alice, password: 'wrong' })

    expect(store.state).toBe('LOCKED')
    expect(store.lockedUntil).toBe('2030-01-01T00:00:00Z')
  })

  it('signs in with a one-time code', async () => {
    apiFake.on('POST /auth/totp', apiFake.ok(tokenAnswer(2)))
    const store = useAuthStore()
    store.tempToken = 'temp-123'

    await store.verifyTotp('123456')

    expect(sentBodies('POST', '/auth/totp')).toEqual([{ temp_token: 'temp-123', code: '123456' }])
    expect(store.state).toBe('SUCCESS')
    expect(sessionStorage.getItem('fg_refresh_token')).toBe('refresh-2')
  })

  it('signs in with a backup code', async () => {
    apiFake.on('POST /auth/totp/backup', apiFake.ok(tokenAnswer(3)))
    const store = useAuthStore()
    store.tempToken = 'temp-456'

    await store.verifyBackupCode('backup-code')

    expect(sentBodies('POST', '/auth/totp/backup')).toEqual([{ temp_token: 'temp-456', backup_code: 'backup-code' }])
    expect(store.state).toBe('SUCCESS')
  })

  // The server tells a first sign-in with `first_login_required` beside the tokens; the store looks for it on the person, so
  // the person goes straight into the app without the password change the account requires.
  it.fails('product bug: a first sign-in is not asked for a new password because the store reads first_login_required on the user', async () => {
    apiFake.on('POST /auth/login', apiFake.ok(tokenAnswer(4, { firstLogin: true })))
    const store = useAuthStore()

    await store.login(alice)

    expect(store.state).toBe('PW_CHANGE_REQUIRED')
    expect(store.isInitialChange).toBe(true)
    expect(address.navigations).toEqual([])
  })

  it('leaves for the landing page after the password change that the first sign-in asked for', async () => {
    apiFake.on('POST /auth/password/change', apiFake.ok({ message: 'Password changed successfully', first_login_required: false }))
    const store = useAuthStore()
    store.state = 'PW_CHANGE_REQUIRED'
    store.isInitialChange = true

    await store.changePassword({ new_password: 'Str0ng-Passw0rd!' })

    expect(sentBodies('POST', '/auth/password/change')).toEqual([{ new_password: 'Str0ng-Passw0rd!' }])
    expect(store.state).toBe('SUCCESS')
    expect(address.navigations).toEqual(landing)
  })

  it('enrols the second factor when the policy requires it and signs in after the code', async () => {
    apiFake.on('POST /auth/login', apiFake.ok({ totp_setup_required: true, temp_token: 'tmp-1' }))
    apiFake.on('POST /auth/totp/enroll', apiFake.ok({
      secret: 'ABCDEFGH', qr_uri: 'otpauth://totp/x?secret=ABCDEFGH', backup_codes: ['A-B-C'], temp_token: 'tmp-enrol',
    }))
    apiFake.on('POST /auth/totp', apiFake.ok(tokenAnswer(5)))
    const store = useAuthStore()

    await store.login({ username: 'kim', password: 'pw', remember_me: false })
    expect(store.state).toBe('TOTP_SETUP')

    await store.startTotpSetup()
    expect(sentBodies('POST', '/auth/totp/enroll')).toEqual([{ temp_token: 'tmp-1' }])
    expect(store.totpSetup?.secret).toBe('ABCDEFGH')

    await store.confirmTotpSetup('123456')
    expect(sentBodies('POST', '/auth/totp')).toEqual([{ temp_token: 'tmp-enrol', code: '123456' }])
    expect(store.state).toBe('SUCCESS')
    expect(store.totpSetup).toBeNull()
  })

  // The server answers an expired sign-in token with 401 token_expired, and the api layer turns every 401 without a stored
  // refresh token into a session-ended redirect before the store sees the answer.
  it.fails('product bug: an expired enrolment token is shown as a network error and reloads /login instead of returning to sign-in', async () => {
    apiFake.on('POST /auth/totp', unauthorized('token_expired'))
    const store = useAuthStore()
    store.tempToken = 'tmp-enrol'
    store.totpSetup = { secret: 'OLD', qr_uri: 'otpauth://x', backup_codes: [], temp_token: 'tmp-enrol' }
    store.state = 'TOTP_SETUP'

    await store.confirmTotpSetup('123456')

    expect(store.state).toBe('IDLE')
    expect(store.error).toBe('code_expired')
    expect(store.totpSetup).toBeNull()
    expect(address.navigations).toEqual([])
  })

  it('accepts an invitation and returns to sign-in with a notice', async () => {
    apiFake.on('GET /auth/invite', apiFake.ok({ username: 'Han Seojun', email: 'han@x.io' }))
    apiFake.on('POST /auth/invite/accept', apiFake.ok({ username: 'Han Seojun' }))
    const store = useAuthStore()

    await store.openInvite('tok')

    expect(sentRequests('GET', '/auth/invite').map((request) => request.query)).toEqual([{ token: 'tok' }])
    expect(store.state).toBe('INVITE')
    expect(store.invite?.username).toBe('Han Seojun')

    await store.acceptInvite('Str0ng-Passw0rd!')

    expect(sentBodies('POST', '/auth/invite/accept')).toEqual([{ token: 'tok', password: 'Str0ng-Passw0rd!' }])
    expect(store.state).toBe('IDLE')
    expect(store.notice).toBe('invite_accepted')
  })

  it('reports an invalid invitation link and a weak password', async () => {
    apiFake.on('GET /auth/invite', notFound('invite_invalid'))
    apiFake.on('POST /auth/invite/accept', httpError(400, { detail: {} }))
    const store = useAuthStore()

    await store.openInvite('bad')
    expect(store.error).toBe('invite_invalid')

    await store.acceptInvite('short')
    expect(store.error).toBe('policy_violation')
    expect(store.state).toBe('INVITE')
  })

  it('clears the step and every stored token when going back to idle', () => {
    signedIn({ accessToken: 'access-4', refreshToken: 'refresh-4' })
    const store = useAuthStore()
    store.state = 'TOTP_INPUT'
    store.error = 'invalid_code'
    store.tempToken = 'temp-789'
    store.failedCount = 4

    store.backToIdle()

    expect(store.state).toBe('IDLE')
    expect(store.error).toBeNull()
    expect(store.tempToken).toBeNull()
    expect(store.failedCount).toBe(0)
    expect(window.__accessToken__).toBeUndefined()
    expect(sessionStorage.getItem('fg_access_token')).toBeNull()
    expect(sessionStorage.getItem('fg_refresh_token')).toBeNull()
  })
})

describe('the landing after sign-in', () => {
  // The page address the landing is read from: /login with the given query.
  const loginAt = (search: string) => locationFake(`${window.location.origin}/login${search}`)

  it('goes to /app when there is no next', () => {
    const page = loginAt('')

    authRedirect.toDashboard()

    expect(page.navigations).toEqual(landing)
  })

  it('goes to an allow-listed /app next', () => {
    loginAt(`?next=${encodeURIComponent('/app/projects?tab=x')}`)

    expect(authRedirect.target()).toBe('/app/projects?tab=x')
  })

  it('ignores external, protocol-relative and removed next values', () => {
    for (const next of ['//evil.example.com/app', '/\\evil.example.com/app', 'https://evil.example.com/app', '/main', '/settings/users']) {
      loginAt(`?next=${encodeURIComponent(next)}`)
      expect(authRedirect.target(), next).toBe('/app')
    }
  })

  it('never reads the removed GUI generation choice', () => {
    localStorage.setItem('fg_ui', 'legacy')
    loginAt('')

    expect(authRedirect.target()).toBe('/app')
  })
})
