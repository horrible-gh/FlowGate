import { beforeEach, describe, expect, it } from 'vitest'
import LoginApp from '@/login/LoginApp.vue'
import { apiFake } from '@testkit/network/apiFake'
import { forbidden, serviceUnavailable } from '@testkit/network/httpErrors'
import { mountApp } from '@testkit/mount/mountApp'
import { restoreConnection } from '@testkit/seed/shared/connectionRestore'
import { sentBodies, sentRequests, serveSignIn, signIn } from '@testkit/seed/login/signInReplies'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

// The sign-in page in the mockup's style: every sign-in step in one card, status and errors at the card bottom.

beforeEach(() => {
  window.history.replaceState(null, '', '/login')
  serveSignIn()
})

async function openPage() {
  const { wrapper } = await mountApp(LoginApp)
  await settle()
  return wrapper
}

describe('the sign-in page layout', () => {
  it('shows the mockup card with brand, title, fields, OS sign-in, help and the footer', async () => {
    const wrapper = await openPage()

    expect(wrapper.get('.fg-login-logo').text()).toBe('FG')
    expect(wrapper.get('.fg-login-wordmark').text()).toBe('FlowGate')
    expect(wrapper.get('h1').text()).toBe('FlowGate 로그인')
    expect(wrapper.get('label[for="fg-login-username"]').text()).toContain('사용자명 또는 이메일')
    expect(wrapper.get('#fg-login-password').attributes('type')).toBe('password')
    expect(wrapper.get('[data-testid="login-submit"]').text()).toBe('로그인')
    expect(wrapper.get('[data-testid="os-login"]').text()).toBe('OS 로그인')
    expect(wrapper.get('.fg-login-help').text()).toBe('비밀번호를 잊으셨나요? 관리자에게 문의하세요.')
    expect(wrapper.get('.fg-login-footer').text()).toBe('FlowGate v0.2')
    expect(wrapper.find('[data-testid="login-status"]').exists()).toBe(false)
  })

  it('has no workspace selector', async () => {
    const wrapper = await openPage()

    expect(wrapper.text()).not.toContain('워크스페이스')
    expect(wrapper.find('select').exists()).toBe(false)
  })

  it('shows and hides the password with the eye toggle', async () => {
    const wrapper = await openPage()
    const toggle = wrapper.get('[data-testid="password-toggle"]')
    expect(toggle.attributes('aria-label')).toBe('비밀번호 표시')

    await toggle.trigger('click')
    expect(wrapper.get('#fg-login-password').attributes('type')).toBe('text')
    expect(toggle.attributes('aria-pressed')).toBe('true')
    expect(toggle.attributes('aria-label')).toBe('비밀번호 숨기기')

    await toggle.trigger('click')
    expect(wrapper.get('#fg-login-password').attributes('type')).toBe('password')
  })

  it('switches KO/EN/JA and remembers the choice for /app', async () => {
    const wrapper = await openPage()
    const buttons = wrapper.findAll('.fg-login-lang')
    expect(buttons.map((button) => button.text())).toEqual(['KO', 'EN', 'JA'])
    expect(buttons[0]!.attributes('aria-pressed')).toBe('true')

    await buttons[1]!.trigger('click')
    expect(wrapper.get('h1').text()).toBe('FlowGate Sign In')
    expect(localStorage.getItem('preferred_locale')).toBe('en')
    expect(wrapper.findAll('.fg-login-lang')[1]!.attributes('aria-pressed')).toBe('true')

    await buttons[2]!.trigger('click')
    expect(wrapper.get('h1').text()).toBe('FlowGate ログイン')
    expect(localStorage.getItem('preferred_locale')).toBe('ja')
  })

  // The OS sign-in button follows GET /auth/login-options.
  it('turns OS sign-in off with a one-line reason when login-options says no', async () => {
    serveSignIn({ osLogin: false })
    const wrapper = await openPage()

    expect(sentRequests('GET', '/auth/login-options')).toHaveLength(1)
    expect(wrapper.get('[data-testid="os-login"]').attributes('disabled')).toBeDefined()
    expect(wrapper.get('[data-testid="os-login-unavailable"]').text()).toBe('이 서버에서는 OS 로그인을 쓸 수 없습니다.')
    await wrapper.get('[data-testid="os-login"]').trigger('click')
    await settle()
    expect(wrapper.find('[data-testid="os-login-mode"]').exists()).toBe(false)
    expect(apiFake.sequence()).toEqual(['GET /auth/login-options'])
  })

  it('switches to OS sign-in, sends /auth/os-login and can go back', async () => {
    serveSignIn({ osLogin: true })
    apiFake.on('POST /auth/os-login', apiFake.ok({ totp_required: true, temp_token: 't-os' }))
    const wrapper = await openPage()

    expect(wrapper.find('[data-testid="os-login-unavailable"]').exists()).toBe(false)
    await wrapper.get('[data-testid="os-login"]').trigger('click')
    expect(wrapper.get('[data-testid="os-login-mode"]').text()).toContain('OS 계정으로 로그인합니다')
    expect(wrapper.get('label[for="fg-login-username"]').text()).toContain('OS 계정 이름')
    expect(wrapper.get('[data-testid="login-submit"]').text()).toBe('OS 계정으로 로그인')

    await signIn(wrapper, 'CORP\\alice', 'os-secret')

    expect(sentBodies('POST', '/auth/os-login')).toEqual([{ username: 'CORP\\alice', password: 'os-secret' }])
    expect(wrapper.get('h1').text()).toBe('2단계 인증 (OTP)')
  })

  it('shows os_login_unavailable and returns to the FlowGate sign-in', async () => {
    // The 503 starts the connection recovery loop; the clock lets the test end it again.
    const clock = fakeClock()
    serveSignIn({ osLogin: true })
    apiFake.on('POST /auth/os-login', serviceUnavailable('os_login_unavailable'))
    const wrapper = await openPage()
    await wrapper.get('[data-testid="os-login"]').trigger('click')

    await signIn(wrapper, 'alice', 'x')
    expect(wrapper.get('[data-testid="login-status"]').text()).toBe('지금 이 서버에서는 OS 로그인을 쓸 수 없습니다. 관리자에게 문의하세요.')
    // The OS form cannot be sent again; going back still works.
    expect(wrapper.get('[data-testid="login-submit"]').attributes('disabled')).toBeDefined()
    await wrapper.get('form').trigger('submit')
    await settle()
    expect(sentRequests('POST', '/auth/os-login')).toHaveLength(1)
    expect(wrapper.get('[data-testid="os-login-back"]').attributes('disabled')).toBeUndefined()

    await wrapper.get('[data-testid="os-login-back"]').trigger('click')
    expect(wrapper.find('[data-testid="os-login-mode"]').exists()).toBe(false)
    expect(wrapper.get('[data-testid="login-submit"]').text()).toBe('로그인')
    expect(wrapper.get('[data-testid="os-login"]').attributes('disabled')).toBeDefined()

    await restoreConnection(clock)
  })

  it('shows account_inactive only for OS sign-in and keeps the server error for the FlowGate sign-in', async () => {
    serveSignIn({ osLogin: true })
    apiFake.on('POST /auth/login', forbidden('account_inactive'))
    apiFake.on('POST /auth/os-login', forbidden('account_inactive'))
    const wrapper = await openPage()

    await signIn(wrapper)
    expect(sentBodies('POST', '/auth/login')).toEqual([{ username: 'alice', password: 'secret', remember_me: false }])
    expect(wrapper.get('[data-testid="login-status"]').text()).toBe('서버 오류가 발생했습니다.')

    await wrapper.get('[data-testid="os-login"]').trigger('click')
    await signIn(wrapper, 'CORP\\alice', 'os-secret')
    expect(sentBodies('POST', '/auth/os-login')).toEqual([{ username: 'CORP\\alice', password: 'os-secret' }])
    expect(wrapper.get('[data-testid="login-status"]').text()).toBe('꺼진 계정입니다. 관리자에게 문의하세요.')
  })
})
