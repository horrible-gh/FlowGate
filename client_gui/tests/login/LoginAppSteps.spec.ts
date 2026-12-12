import { beforeEach, describe, expect, it } from 'vitest'
import LoginApp from '@/login/LoginApp.vue'
import { useAuthStore } from '@/login/stores/auth'
import { locationFake, type LocationFake } from '@testkit/browser/locationFake'
import { apiFake } from '@testkit/network/apiFake'
import { httpError, unauthorized } from '@testkit/network/httpErrors'
import { mountApp } from '@testkit/mount/mountApp'
import { landingUrl, lockedAnswer, sentBodies, sentRequests, serveSignIn, signIn, tokenAnswer } from '@testkit/seed/login/signInReplies'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

// The steps of the sign-in page after the first form: errors, lock, one-time code, backup code, enrolment, password
// change and invitation. A finished sign-in leaves for /app; the move is recorded, nothing navigates.

let address: LocationFake

beforeEach(() => {
  window.history.replaceState(null, '', '/login')
  serveSignIn()
  address = locationFake()
})

async function openPage() {
  const { wrapper } = await mountApp(LoginApp)
  await settle()
  return wrapper
}

const landing = [{ kind: 'replace', url: landingUrl() }]

describe('the sign-in page steps', () => {
  it('asks for both fields at the card bottom before sending anything', async () => {
    const wrapper = await openPage()
    await wrapper.get('form').trigger('submit')
    await settle()

    expect(apiFake.sequence()).toEqual(['GET /auth/login-options'])
    const status = wrapper.get('[data-testid="login-status"]')
    expect(status.text()).toBe('사용자명과 비밀번호를 입력해 주세요.')
    expect(status.attributes('data-tone')).toBe('error')
    // The status block sits after the form and before the footer (the mockup puts it at the bottom of the card).
    const card = wrapper.get('.fg-login-card').element
    const order = [...card.querySelectorAll('form, [data-testid="login-status"], .fg-login-footer')]
    expect(order.map((element) => element.tagName.toLowerCase())).toEqual(['form', 'div', 'footer'])
  })

  it('signs in and leaves for /app', async () => {
    apiFake.on('POST /auth/login', apiFake.ok(tokenAnswer(1)))
    const wrapper = await openPage()

    await signIn(wrapper)

    expect(sentBodies('POST', '/auth/login')).toEqual([{ username: 'alice', password: 'secret', remember_me: false }])
    expect(address.navigations).toEqual(landing)
  })

  it('shows the error, the attempt count and the last-attempt warning at the bottom', async () => {
    // The server answers a wrong password with 400 (a 401 would start the api layer's session-ended redirect).
    apiFake.on('POST /auth/login', httpError(400, { detail: 'invalid_credentials' }))
    const wrapper = await openPage()

    await signIn(wrapper)
    let status = wrapper.get('[data-testid="login-status"]')
    expect(status.text()).toContain('사용자명 또는 비밀번호가 올바르지 않습니다.')
    expect(status.text()).toContain('로그인 시도 1/5회')
    expect(status.text()).not.toContain('15분')

    for (let attempt = 0; attempt < 3; attempt += 1) await signIn(wrapper)
    status = wrapper.get('[data-testid="login-status"]')
    expect(status.text()).toContain('로그인 시도 4/5회')
    expect(status.text()).toContain('1회 더 실패하면 15분간 잠깁니다.')
    expect(sentRequests('POST', '/auth/login')).toHaveLength(4)
  })

  it('shows the locked step on 423', async () => {
    const clock = fakeClock()
    apiFake.on('POST /auth/login', lockedAnswer(new Date(clock.now() + 90_000).toISOString()))
    const wrapper = await openPage()

    await signIn(wrapper)

    expect(wrapper.get('h1').text()).toBe('계정이 잠금되었습니다')
    expect(wrapper.find('[data-testid="locked-countdown"]').exists()).toBe(true)
  })

  // The server sends the unlock time inside `detail`; the account stays locked for another 90 seconds.
  it('the locked step counts down from the unlock time the server sends', async () => {
    const clock = fakeClock()
    apiFake.on('POST /auth/login', lockedAnswer(new Date(clock.now() + 90_000).toISOString()))
    const wrapper = await openPage()

    await signIn(wrapper)

    expect(wrapper.get('[data-testid="locked-countdown"]').text()).toBe('잠금 해제까지: 01:30')
  })

  it('goes to the one-time code step, and from there to the backup-code step', async () => {
    apiFake.on('POST /auth/login', apiFake.ok({ totp_required: true, temp_token: 't-1' }))
    apiFake.on('POST /auth/totp/backup', apiFake.ok(tokenAnswer(1)))
    const wrapper = await openPage()
    await signIn(wrapper)

    expect(wrapper.get('h1').text()).toBe('2단계 인증 (OTP)')
    expect(wrapper.findAll('.fg-login-totp-digit')).toHaveLength(6)

    await wrapper.get('[data-testid="totp-use-backup"]').trigger('click')
    expect(wrapper.get('h1').text()).toBe('백업 코드 입력')

    await wrapper.get('#fg-login-backup-code').setValue('ABCD-EFGH')
    await wrapper.get('form').trigger('submit')
    await settle(2)

    expect(sentBodies('POST', '/auth/totp/backup')).toEqual([{ temp_token: 't-1', backup_code: 'ABCD-EFGH' }])
    expect(address.navigations).toEqual(landing)
  })

  // The server answers a wrong one-time code with 401 invalid_code; the page stays on the code step.
  it('a wrong one-time code keeps the code step and shows the invalid-code message', async () => {
    apiFake.on('POST /auth/login', apiFake.ok({ totp_required: true, temp_token: 't-2' }))
    apiFake.on('POST /auth/totp', unauthorized('invalid_code'))
    const wrapper = await openPage()
    await signIn(wrapper)

    for (const [index, digit] of wrapper.findAll('.fg-login-totp-digit').entries()) await digit.setValue(String(index + 1))
    await settle(2)

    expect(sentBodies('POST', '/auth/totp')).toEqual([{ temp_token: 't-2', code: '123456' }])
    expect(wrapper.get('[data-testid="login-status"]').text()).toBe('인증 코드가 올바르지 않습니다.')
    expect(address.navigations).toEqual([])
  })

  // The server answers a wrong backup code with 401 invalid_backup_code; the page stays on the backup-code step.
  it('a wrong backup code keeps the backup-code step and shows the invalid-backup-code message', async () => {
    apiFake.on('POST /auth/login', apiFake.ok({ totp_required: true, temp_token: 't-3' }))
    apiFake.on('POST /auth/totp/backup', unauthorized('invalid_backup_code'))
    const wrapper = await openPage()
    await signIn(wrapper)
    await wrapper.get('[data-testid="totp-use-backup"]').trigger('click')

    await wrapper.get('#fg-login-backup-code').setValue('WXYZ-0000')
    await wrapper.get('form').trigger('submit')
    await settle(2)

    expect(sentBodies('POST', '/auth/totp/backup')).toEqual([{ temp_token: 't-3', backup_code: 'WXYZ-0000' }])
    expect(apiFake.sequence()).not.toContain('POST /auth/refresh')
    expect(wrapper.get('h1').text()).toBe('백업 코드 입력')
    expect(wrapper.find('#fg-login-backup-code').exists()).toBe(true)
    expect(wrapper.get('[data-testid="login-status"]').text()).toBe('백업 코드가 올바르지 않습니다.')
    expect(address.navigations).toEqual([])
  })

  it('shows the one-time code enrolment step the policy requires', async () => {
    apiFake.on('POST /auth/login', apiFake.ok({ totp_setup_required: true, temp_token: 'tmp-1' }))
    apiFake.on('POST /auth/totp/enroll', apiFake.ok({
      secret: 'ABCDEFGHIJKL', qr_uri: 'otpauth://totp/x', backup_codes: ['A-1', 'B-2'], temp_token: 'tmp-enrol',
    }))
    const wrapper = await openPage()
    await signIn(wrapper)
    expect(wrapper.get('h1').text()).toBe('2단계 인증 등록')

    await wrapper.get('[data-testid="totp-setup-start"]').trigger('click')
    await settle(2)

    expect(sentBodies('POST', '/auth/totp/enroll')).toEqual([{ temp_token: 'tmp-1' }])
    expect(wrapper.get('[data-testid="totp-setup-secret"]').text()).toBe('ABCD EFGH IJKL')
    expect(wrapper.get('[data-testid="totp-setup-backup"]').text()).toContain('A-1')
  })

  // The server answers an expired sign-in token at the enrolment start with 401 token_expired.
  it('an expired sign-in token at the enrolment start returns to the sign-in form with the expired-session message', async () => {
    apiFake.on('POST /auth/login', apiFake.ok({ totp_setup_required: true, temp_token: 'tmp-2' }))
    apiFake.on('POST /auth/totp/enroll', unauthorized('token_expired'))
    const wrapper = await openPage()
    await signIn(wrapper)
    await wrapper.get('[data-testid="totp-setup-start"]').trigger('click')
    await settle(2)

    expect(sentBodies('POST', '/auth/totp/enroll')).toEqual([{ temp_token: 'tmp-2' }])
    expect(apiFake.sequence()).not.toContain('POST /auth/refresh')
    expect(wrapper.get('h1').text()).toBe('FlowGate 로그인')
    expect(wrapper.get('[data-testid="login-status"]').text()).toBe('세션이 만료되었습니다. 다시 로그인해 주세요.')
    expect(address.navigations).toEqual([])
  })

  // The server tells a first sign-in with `first_login_required` beside the tokens (it sends no `pw_change_required`).
  it('a first sign-in shows the password change step instead of leaving for /app', async () => {
    apiFake.on('POST /auth/login', apiFake.ok(tokenAnswer(1, { firstLogin: true })))
    const wrapper = await openPage()
    await signIn(wrapper)

    expect(wrapper.get('h1').text()).toBe('비밀번호 변경 필수')
    expect(wrapper.find('#fg-login-current-password').exists()).toBe(false)
    expect(address.navigations).toEqual([])
  })

  // /app sends a session still on an issued password here, with the address it was opened at (hash included) as `next`.
  const resumeUrl = () =>
    `${window.location.origin}/login?password_change=required&next=${encodeURIComponent('/app/settings/manage/users#2fa=none')}`

  it('resumes the password change step /app sends back to, on the stored session', async () => {
    sessionStorage.setItem('fg_access_token', 'access-1')
    address = locationFake(resumeUrl())
    apiFake.on('GET /auth/me', apiFake.ok({ is_admin: false, roles: [], first_login_required: true }))
    apiFake.on('POST /auth/password/change', apiFake.ok({ message: 'Password changed successfully', first_login_required: false }))
    const wrapper = await openPage()
    await settle(2)

    // The server is asked first whether the stored session still needs the change.
    const [me] = sentRequests('GET', '/auth/me')
    expect(me?.authorization).toBe('Bearer access-1')
    expect(wrapper.get('h1').text()).toBe('비밀번호 변경 필수')
    expect(wrapper.find('#fg-login-current-password').exists()).toBe(false)

    await wrapper.get('#fg-login-new-password').setValue('Str0ng-Passw0rd!')
    await wrapper.get('#fg-login-confirm-password').setValue('Str0ng-Passw0rd!')
    await wrapper.get('form').trigger('submit')
    await settle(2)

    const [change] = sentRequests('POST', '/auth/password/change')
    expect(change?.body).toEqual({ new_password: 'Str0ng-Passw0rd!' })
    expect(change?.authorization).toBe('Bearer access-1')
    // Back at Manage > Users with its "no two-step sign-in" filter (#2fa=none) still on.
    expect(address.navigations).toEqual([{ kind: 'replace', url: landingUrl('/app/settings/manage/users#2fa=none') }])
  })

  // The same session already changed its password (in this tab or another one); the change address is opened again.
  it('a resumed change address whose session already changed its password returns to the requested address', async () => {
    sessionStorage.setItem('fg_access_token', 'access-1')
    address = locationFake(resumeUrl())
    apiFake.on('GET /auth/me', apiFake.ok({ is_admin: false, roles: [], first_login_required: false }))
    const wrapper = await openPage()
    await settle(2)

    expect(address.navigations).toEqual([{ kind: 'replace', url: landingUrl('/app/settings/manage/users#2fa=none') }])
    expect(wrapper.find('#fg-login-new-password').exists()).toBe(false)
    expect(sentRequests('POST', '/auth/password/change')).toEqual([])
    expect(sessionStorage.getItem('fg_access_token')).toBe('access-1')
  })

  // Without an answer the page cannot tell an issued password from a changed one: it asks for the current password,
  // which the server takes in both cases, instead of hiding it.
  it('a resumed change address without an answer from the server asks for the current password', async () => {
    sessionStorage.setItem('fg_access_token', 'access-1')
    address = locationFake(resumeUrl())
    apiFake.on('GET /auth/me', httpError(500, { detail: 'Internal error' }))
    const wrapper = await openPage()
    await settle(2)

    expect(wrapper.get('h1').text()).toBe('비밀번호 변경 필수')
    expect(wrapper.find('#fg-login-current-password').exists()).toBe(true)
    expect(address.navigations).toEqual([])
  })

  it('changes the password on the change step and leaves for /app', async () => {
    apiFake.on('POST /auth/password/change', apiFake.ok({ message: 'Password changed successfully', first_login_required: false }))
    const { wrapper, pinia } = await mountApp(LoginApp)
    await settle()
    const auth = useAuthStore(pinia)
    auth.state = 'PW_CHANGE_REQUIRED'
    await settle()

    expect(wrapper.get('h1').text()).toBe('비밀번호 변경 필수')
    expect(wrapper.find('#fg-login-current-password').exists()).toBe(true)
    expect(address.navigations).toEqual([])

    await wrapper.get('#fg-login-current-password').setValue('old')
    await wrapper.get('#fg-login-new-password').setValue('Str0ng-Passw0rd!')
    await wrapper.get('#fg-login-confirm-password').setValue('Str0ng-Passw0rd!')
    await wrapper.get('form').trigger('submit')
    await settle(2)

    expect(sentBodies('POST', '/auth/password/change')).toEqual([{ current_password: 'old', new_password: 'Str0ng-Passw0rd!' }])
    expect(address.navigations).toEqual(landing)
  })

  it('opens the invitation step from the invite link and returns to sign-in with a notice', async () => {
    // The page reads its address through the faked location, so the invite link goes there.
    address = locationFake(`${window.location.origin}/login?invite=tok-1`)
    apiFake.on('GET /auth/invite', apiFake.ok({ username: 'Han Seojun', email: 'han@x.io' }))
    apiFake.on('POST /auth/invite/accept', apiFake.ok({}))
    const wrapper = await openPage()

    expect(sentRequests('GET', '/auth/invite').map((request) => request.query)).toEqual([{ token: 'tok-1' }])
    expect(wrapper.get('h1').text()).toBe('초대 수락')
    expect(wrapper.text()).toContain('Han Seojun (han@x.io)')

    await wrapper.get('#fg-login-invite-password').setValue('Str0ng-Passw0rd!')
    await wrapper.get('#fg-login-invite-confirm').setValue('different')
    await wrapper.get('form').trigger('submit')
    await settle()
    expect(wrapper.get('[data-testid="login-status"]').text()).toBe('새 비밀번호가 일치하지 않습니다.')
    expect(sentRequests('POST', '/auth/invite/accept')).toEqual([])

    await wrapper.get('#fg-login-invite-confirm').setValue('Str0ng-Passw0rd!')
    await wrapper.get('form').trigger('submit')
    await settle(2)

    expect(sentBodies('POST', '/auth/invite/accept')).toEqual([{ token: 'tok-1', password: 'Str0ng-Passw0rd!' }])
    expect(wrapper.get('h1').text()).toBe('FlowGate 로그인')
    const status = wrapper.get('[data-testid="login-status"]')
    expect(status.text()).toBe('비밀번호가 설정되었습니다. 로그인하세요.')
    expect(status.attributes('data-tone')).toBe('success')
  })
})
