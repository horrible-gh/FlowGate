import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { serveSeededUserRefresh } from '@testkit/seed/shared/permissions/capabilities'
import { beforeEach, describe, expect, it } from 'vitest'
import { defineComponent, h } from 'vue'
import { RouterView } from 'vue-router'
import i18n from '@shared/i18n'
import { registerAppMessages } from '@/app/i18n'
import router from '@/app/router/index'
import { setCurrentUser, useCurrentUser } from '@/core/auth/currentUser'
import type { AuthSession } from '@/features/settings/meApi'
import { locationFake } from '@testkit/browser/locationFake'
import { apiFake, type RecordedRequest, type Reply } from '@testkit/network/apiFake'
import { conflict, httpError, notFound, unauthorized, unprocessable } from '@testkit/network/httpErrors'
import { signedIn } from '@testkit/network/signedIn'
import { callLog, lastBody, signIn } from '@testkit/seed/features/settings/settingsReplies'

// The Security / Session screen on the real /app router: the session list (s1 is the current one, s2 and s3 are others),
// revoking one or all other sessions, the password change, and logout of the current session.

registerAppMessages(i18n)

const Host = defineComponent({ render: () => h(RouterView) })
const USER = { username: 'member', email: 'member@flowgate.local', isAdmin: false }
const OLD_PASSWORD = 'OldP@ssw0rd123'
const NEW_PASSWORD = 'NewSecureP@ss123'

let sessions: AuthSession[] = []
let password = OLD_PASSWORD
let failSessions = 0
let mark = 0

const session = (id: string, current: boolean): AuthSession => ({
  session_id: id, device_label: current ? 'Chrome on Windows' : 'Firefox on Linux', ip_display: '10.0.0.1',
  created_at: '2026-10-20T00:00:00+00:00', last_used_at: '2026-10-20T01:00:00+00:00', is_current: current,
}) as AuthSession

/** The requests received since the screen was opened. */
const since = (): string[] => callLog().slice(mark)
const writesSince = (): string[] => since().filter((call) => !call.startsWith('GET '))
const row = (w: VueWrapper, sid: string) => w.find(`[data-session="${sid}"]`)

/** The server's password change; a wrong current password is its own 401 `current_password_incorrect`. */
function answerPasswordChange(request: RecordedRequest): Reply {
  const { current_password: current, new_password: next } = request.body as { current_password: string; new_password: string }
  if (current !== password) return unauthorized('current_password_incorrect')
  if (next === current) return unprocessable('same_as_current')
  if (next.length < 12) {
    return httpError(400, { detail: { code: 'invalid_password_policy', violations: ['Password must be at least 12 characters long.'] } })
  }
  password = next
  sessions = sessions.filter((s) => s.is_current)
  return apiFake.ok({ message: 'Password changed successfully', first_login_required: false })
}

/** The browser also keeps a refresh token, so a 401 nobody declared is refreshed once and sent again. */
function keepRefreshToken(): void {
  signedIn({ accessToken: 'token-me-security', refreshToken: 'refresh-me', username: USER.username, admin: false })
  serveSeededUserRefresh() // signedIn answers /auth/me for its own person; the seeded user answers again
  apiFake.on('POST /auth/refresh', apiFake.ok({ access_token: 'token-rotated', refresh_token: 'refresh-rotated' }))
}

async function open(url: string, beforeMount?: () => void): Promise<VueWrapper> {
  window.history.replaceState({}, '', `/app${url}`)
  mark = apiFake.requests.length
  await router.replace(url)
  beforeMount?.()
  const w = mount(Host, { global: { plugins: [i18n, router], stubs: { teleport: true } } })
  await flushPromises()
  return w
}

beforeEach(async () => {
  i18n.global.locale.value = 'ko'
  localStorage.clear()
  sessionStorage.clear()
  signIn('token-me-security')
  serveSeededUserRefresh()
  sessions = [session('s1', true), session('s2', false)]
  password = OLD_PASSWORD
  failSessions = 0
  apiFake.on('GET /api/v1/*', apiFake.ok({ settings: {} }))
  apiFake.on('PATCH /api/v1/*', apiFake.ok({ settings: {} }))
  apiFake.on('GET /auth/sessions', () => (failSessions
    ? httpError(failSessions, { detail: 'Invalid authentication credentials' })
    : apiFake.ok({ sessions: sessions.map((s) => ({ ...s })) })))
  apiFake.on('DELETE /auth/sessions/:id', (request) => {
    const sid = decodeURIComponent(request.path.split('/').pop()!)
    const target = sessions.find((s) => s.session_id === sid)
    if (target?.is_current) return conflict('current_session_use_logout')
    if (!target) return notFound('session_not_found')
    sessions = sessions.filter((s) => s.session_id !== sid)
    return apiFake.ok({ message: 'Session revoked', session_id: sid })
  })
  apiFake.on('POST /auth/sessions/revoke-others', () => {
    const before = sessions.length
    sessions = sessions.filter((s) => s.is_current)
    return apiFake.ok({ message: 'Other sessions revoked', revoked_count: before - sessions.length })
  })
  apiFake.on('POST /auth/password/change', answerPasswordChange)
  apiFake.on('POST /auth/logout', apiFake.ok({}))
  setCurrentUser(USER)
  window.history.replaceState({}, '', '/app/')
  await router.replace('/')
})

describe('the Security · Sessions screen', () => {
  it('ending another session sends one DELETE and drops it from the list; the current session is only offered logout', async () => {
    const w = await open('/settings/me/security')
    expect(since()).toEqual(['GET /auth/sessions'])
    expect(row(w, 's1').find('[data-testid="session-current"]').exists()).toBe(true)
    expect(row(w, 's1').find('[data-testid="revoke-session"]').exists()).toBe(false)
    expect(row(w, 's1').find('[data-testid="logout-current"]').exists()).toBe(true)

    await row(w, 's2').get('[data-testid="revoke-session"]').trigger('click')
    await flushPromises()
    expect(since()).toEqual(['GET /auth/sessions', 'DELETE /auth/sessions/s2', 'GET /auth/sessions'])
    expect(row(w, 's2').exists()).toBe(false)
    expect(sessions.map((s) => s.session_id)).toEqual(['s1'])
    expect(w.get('[data-testid="sessions-notice"]').text()).toBe('세션을 로그아웃했습니다.')
    expect(since()).not.toContain('DELETE /auth/sessions/s1')
  })

  it('a session already ended elsewhere (404) is reported as such and the list is re-read', async () => {
    const w = await open('/settings/me/security')
    sessions = sessions.filter((s) => s.session_id !== 's2') // ended elsewhere meanwhile
    await row(w, 's2').get('[data-testid="revoke-session"]').trigger('click')
    await flushPromises()
    expect(w.get('[data-testid="sessions-notice"]').text()).toBe('이미 종료된 세션입니다. 목록을 다시 불러왔습니다.')
    expect(w.find('[data-testid="sessions-error"]').exists()).toBe(false)
    expect(row(w, 's2').exists()).toBe(false)
  })

  it('revoke-others: cancel sends nothing; confirm sends one POST and the re-read list keeps only s1', async () => {
    sessions.push(session('s3', false))
    const w = await open('/settings/me/security')
    await w.get('[data-testid="revoke-others"]').trigger('click')
    await w.get('[data-testid="confirm-cancel"]').trigger('click')
    await flushPromises()
    expect(since()).toEqual(['GET /auth/sessions'])

    await w.get('[data-testid="revoke-others"]').trigger('click')
    await w.get('[data-testid="confirm-ok"]').trigger('click')
    await flushPromises()
    expect(since()).toEqual(['GET /auth/sessions', 'POST /auth/sessions/revoke-others', 'GET /auth/sessions'])
    expect(w.findAll('[data-session]').map((r) => r.attributes('data-session'))).toEqual(['s1'])
    expect(w.get('[data-testid="sessions-notice"]').text()).toBe('다른 세션 2개를 로그아웃했습니다.')
    expect(w.find('[data-testid="revoke-others"]').exists()).toBe(false) // nothing left to sign out
  })

  async function openPasswordForm() {
    sessions.push(session('s3', false))
    const w = await open('/settings/me/security')
    // The three inputs open with Change; a closed form has none.
    expect(w.find('[data-testid="current-password"]').exists()).toBe(false)
    await w.get('[data-testid="password-open"]').trigger('click')
    const fill = async (current: string, next: string, confirm = next) => {
      await w.get('[data-testid="current-password"]').setValue(current)
      await w.get('[data-testid="new-password"]').setValue(next)
      await w.get('[data-testid="confirm-password"]').setValue(confirm)
      await w.get('form[data-card="password"]').trigger('submit')
      await flushPromises()
    }
    return { w, fill }
  }

  it('a wrong current password is reported with its localized reason and keeps the session', async () => {
    const { w, fill } = await openPasswordForm()
    const where = locationFake()
    await fill('WrongP@ssw0rd1', NEW_PASSWORD)
    expect(w.get('[data-testid="password-error"]').text()).toContain('현재 비밀번호가 올바르지 않습니다.')
    expect(writesSince()).toEqual(['POST /auth/password/change'])
    expect(where.navigations).toEqual([])
    expect(sessionStorage.getItem('fg_access_token')).toBe('token-me-security')
  })

  it('a wrong current password with a refresh token stored is reported without a refresh or a second attempt', async () => {
    keepRefreshToken()
    const { w, fill } = await openPasswordForm()
    const where = locationFake()
    await fill('WrongP@ssw0rd1', NEW_PASSWORD)
    expect(w.get('[data-testid="password-error"]').text()).toContain('현재 비밀번호가 올바르지 않습니다.')
    expect(w.find('[data-testid="password-done"]').exists()).toBe(false)
    expect(writesSince()).toEqual(['POST /auth/password/change'])
    expect(where.navigations).toEqual([])
    expect(sessionStorage.getItem('fg_access_token')).toBe('token-me-security')
    expect(sessionStorage.getItem('fg_refresh_token')).toBe('refresh-me')
  })

  it('an access token that expired during the change is refreshed once and the change is reported as done', async () => {
    keepRefreshToken()
    apiFake.on('POST /auth/password/change', unauthorized('Token has expired'), answerPasswordChange)
    const { w, fill } = await openPasswordForm()
    const where = locationFake()
    await fill(OLD_PASSWORD, NEW_PASSWORD)
    expect(writesSince()).toEqual(['POST /auth/password/change', 'POST /auth/refresh', 'POST /auth/password/change'])
    expect(w.find('[data-testid="password-error"]').exists()).toBe(false)
    expect(w.get('[data-testid="password-done"]').text()).toBe('비밀번호를 변경했습니다. 다른 세션은 로그아웃되었습니다.')
    expect(password).toBe(NEW_PASSWORD)
    expect(where.navigations).toEqual([])
    expect(sessionStorage.getItem('fg_access_token')).toBe('token-rotated')
  })

  it('a wrong current password answered after a refresh is reported once and the rotated session stays', async () => {
    keepRefreshToken()
    apiFake.on('POST /auth/password/change', unauthorized('Token has expired'), answerPasswordChange)
    const { w, fill } = await openPasswordForm()
    const where = locationFake()
    await fill('WrongP@ssw0rd1', NEW_PASSWORD)
    expect(w.get('[data-testid="password-error"]').text()).toContain('현재 비밀번호가 올바르지 않습니다.')
    expect(w.find('[data-testid="password-done"]').exists()).toBe(false)
    expect(writesSince()).toEqual(['POST /auth/password/change', 'POST /auth/refresh', 'POST /auth/password/change'])
    expect(password).toBe(OLD_PASSWORD)
    expect(where.navigations).toEqual([])
    expect(sessionStorage.getItem('fg_access_token')).toBe('token-rotated')
    expect(sessionStorage.getItem('fg_refresh_token')).toBe('refresh-rotated')
  })

  it('a wrong current password is refused; a short or mismatched one never succeeds; the right one signs the other sessions out', async () => {
    const { w, fill } = await openPasswordForm()
    await fill('WrongP@ssw0rd1', NEW_PASSWORD)
    expect(lastBody('POST', '/auth/password/change')).toEqual({ current_password: 'WrongP@ssw0rd1', new_password: NEW_PASSWORD })
    expect(w.get('[data-testid="password-error"]').text()).not.toBe('')
    expect(w.find('[data-testid="password-done"]').exists()).toBe(false)
    expect(password).toBe(OLD_PASSWORD)
    expect(sessions.map((s) => s.session_id)).toEqual(['s1', 's2', 's3'])

    // A confirmation that does not match never reaches the server.
    const before = since().length
    await fill(OLD_PASSWORD, NEW_PASSWORD, 'Different1!x')
    expect(since()).toHaveLength(before)
    expect(w.get('[data-testid="password-error"]').text()).toBe('새 비밀번호와 확인 값이 일치하지 않습니다.')

    // The server's policy answer is shown with its violations, not as a success.
    await fill(OLD_PASSWORD, 'Sh0rt!')
    expect(w.get('[data-testid="password-error"]').text()).toContain('새 비밀번호가 비밀번호 규칙에 맞지 않습니다.')
    expect(w.get('[data-testid="password-error"]').text()).toContain('Password must be at least 12 characters long.')
    expect(password).toBe(OLD_PASSWORD)

    await fill(OLD_PASSWORD, NEW_PASSWORD)
    expect(w.find('[data-testid="password-error"]').exists()).toBe(false)
    expect(w.get('[data-testid="password-done"]').text()).toBe('비밀번호를 변경했습니다. 다른 세션은 로그아웃되었습니다.')
    expect(password).toBe(NEW_PASSWORD)
    expect(since().slice(-2)).toEqual(['POST /auth/password/change', 'GET /auth/sessions'])
    expect(w.findAll('[data-session]').map((r) => r.attributes('data-session'))).toEqual(['s1'])
    expect((w.get('[data-testid="current-password"]').element as HTMLInputElement).value).toBe('')
  })

  it('logging out the current session calls the server logout, clears the tokens and the user, and goes to /login', async () => {
    localStorage.setItem('fg_refresh_token', 'refresh-me')
    localStorage.setItem('flowgate.user.member.recent', 'x')
    localStorage.setItem('flowgate.user.other.recent', 'keep')
    const w = await open('/settings/me/security')
    const where = locationFake()
    await row(w, 's1').get('[data-testid="logout-current"]').trigger('click')
    await flushPromises()
    expect(since()).toEqual(['GET /auth/sessions', 'POST /auth/logout'])
    expect(writesSince()).toEqual(['POST /auth/logout'])
    expect(where.navigations.map((n) => n.url)).toEqual([expect.stringMatching(/\/login$/)])
    expect(window.__accessToken__).toBeUndefined()
    expect(sessionStorage.getItem('fg_access_token')).toBeNull()
    expect(localStorage.getItem('fg_refresh_token')).toBeNull()
    expect(localStorage.getItem('flowgate.user.member.recent')).toBeNull()
    expect(localStorage.getItem('flowgate.user.other.recent')).toBe('keep')
    expect(useCurrentUser().user.value).toBeNull()
  })

  it('a session list answered 401 without a refresh token redirects to login', async () => {
    failSessions = 401
    let where: ReturnType<typeof locationFake> | undefined
    const w = await open('/settings/me/security', () => { where = locationFake() })
    expect(w.find('[data-testid="sessions-load-error"]').exists()).toBe(true)
    expect(w.find('[data-testid="sessions-empty"]').exists()).toBe(false)
    expect(w.findAll('[data-session]')).toHaveLength(0)
    expect(where?.navigations.map((n) => new URL(n.url).pathname)).toEqual([expect.stringMatching(/\/login$/)])
    expect(sessionStorage.getItem('fg_access_token')).toBeNull()
  })

  it.each([403, 500])('a session list answered %s is an error with a retry, never an empty list', async (status) => {
    failSessions = status
    const w = await open('/settings/me/security')
    expect(w.find('[data-testid="sessions-load-error"]').exists()).toBe(true)
    expect(w.find('[data-testid="sessions-empty"]').exists()).toBe(false)
    expect(w.findAll('[data-session]')).toHaveLength(0)
    failSessions = 0
    await w.get('[data-testid="sessions-load-error"] button').trigger('click')
    await flushPromises()
    expect(w.findAll('[data-session]').map((r) => r.attributes('data-session'))).toEqual(['s1', 's2'])
  })
})

describe('opening the password change', () => {
  it('Change opens the inputs, Cancel closes them and forgets the input; nothing is sent', async () => {
    const w = await open('/settings/me/security')
    await w.get('[data-testid="password-open"]').trigger('click')
    await w.get('[data-testid="current-password"]').setValue(OLD_PASSWORD)
    await w.get('[data-testid="password-open"]').trigger('click') // now Cancel
    expect(w.find('[data-testid="current-password"]').exists()).toBe(false)
    await w.get('[data-testid="password-open"]').trigger('click')
    expect((w.get('[data-testid="current-password"]').element as HTMLInputElement).value).toBe('')
    expect(writesSince()).toEqual([])
  })
})

describe('the security screen has no TOTP control', () => {
  it('offers no TOTP setup or re-enrolment control and sends no TOTP or administrator request', async () => {
    const w = await open('/settings/me/security')
    await go('/settings/me/account')
    await go('/settings/me/security')
    expect(w.text()).not.toMatch(/TOTP|2단계|재등록|OTP/)
    expect(w.findAll('button').map((b) => b.attributes('data-testid'))).not.toEqual(
      expect.arrayContaining(['totp-setup', 'totp-reenrol', 'tfa-reset']),
    )
    expect(since().filter((r) => /\/totp|tfa-reset|\/users\//.test(r))).toEqual([])
  })
})

async function go(url: string): Promise<void> {
  await router.push(url)
  await flushPromises()
}
