import { afterEach, describe, expect, it } from 'vitest'
import type { RouteRecordRaw } from 'vue-router'
import Topbar from '@/app/components/Topbar.vue'
import { useCurrentUser } from '@/core/auth/currentUser'
import { locationFake } from '@testkit/browser/locationFake'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake } from '@testkit/network/apiFake'
import { setCurrentUserWithCaps } from '@testkit/seed/shared/permissions/capabilities'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'

const blank = { render: () => null }

const accountRoutes: RouteRecordRaw[] = [
  { path: '/', component: blank },
  { path: '/app', name: 'app', component: blank },
  { path: '/settings/me/account', name: 'settings-me-account', component: blank },
  { path: '/settings/me/security', name: 'settings-me-security', component: blank },
]

type Language = 'ko' | 'en' | 'ja'

// The person is signed in before the Topbar draws, the way the app has them from its first screen.
async function openTopbar(options: { locale?: Language; username?: string; email?: string } = {}) {
  setCurrentUserWithCaps({ username: options.username ?? 'admin', email: options.email ?? 'admin@example.com', isAdmin: true })
  const { wrapper, router } = await mountApp(Topbar, { route: '/app', routes: accountRoutes, locale: options.locale })
  await settle()
  return { wrapper, router: router!, trigger: wrapper.get('button.gui-user') }
}

afterEach(() => {
  setCurrentUserWithCaps(null)
})

describe('Topbar without a person signed in', () => {
  it('renders no switch back to the earlier GUI generation', async () => {
    const { wrapper } = await mountApp(Topbar, { route: '/' })

    expect(wrapper.find('.gui-brand').exists()).toBe(true)
    expect(wrapper.find('.gui-switch-btn').exists()).toBe(false)
    expect(wrapper.find('.header-nav').exists()).toBe(false)
  })

  it('shows the FlowGate brand as a link home with its tagline', async () => {
    const { wrapper } = await mountApp(Topbar, { route: '/' })

    const brand = wrapper.get('a.gui-brand')
    expect(brand.attributes('href')).toBe('/')
    expect(brand.attributes('aria-label')).toBe('FlowGate 대시보드로 이동')
    expect(wrapper.get('.gui-brand-title').text()).toBe('FlowGate')
    expect(wrapper.get('.gui-brand-sub').text()).toBe('Turn Ideas into Working Flow')
    expect(wrapper.findAll('.gui-brandmark i')).toHaveLength(3)
  })

  it('renders no search field or Ctrl + K hint', async () => {
    const { wrapper } = await mountApp(Topbar, { route: '/' })

    expect(wrapper.find('.gui-brand').exists()).toBe(true)
    expect(wrapper.find('input').exists()).toBe(false)
    expect(wrapper.find('[role="search"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('Ctrl + K')
  })

  it('renders the icon-only notification bell as a disabled button with an accessible name', async () => {
    const { wrapper } = await mountApp(Topbar, { route: '/' })

    const bell = wrapper.get('button.gui-bell')
    expect(bell.attributes('disabled')).toBeDefined()
    expect(bell.attributes('aria-label')).toBe('알림 (준비 중)')
  })

  it('shows the signed-in user from the auth state and nothing invented while it is unknown', async () => {
    const { wrapper } = await mountApp(Topbar, { route: '/' })
    expect(wrapper.find('.gui-brand').exists()).toBe(true)
    expect(wrapper.find('.gui-user').exists()).toBe(false)

    setCurrentUserWithCaps({ username: 'kim.flowgate', email: null, isAdmin: true })
    await settle()

    expect(wrapper.get('.gui-avatar').text()).toBe('K')
    expect(wrapper.get('.gui-user-name').text()).toBe('kim.flowgate')
    expect(wrapper.get('.gui-user-name').attributes('title')).toBe('kim.flowgate')
    expect(wrapper.get('.gui-user-sub').text()).toBe('관리자')

    setCurrentUserWithCaps({ username: 'lee', email: null, isAdmin: false })
    await settle()
    expect(wrapper.get('.gui-user-sub').text()).toBe('사용자')
  })
})

describe('Topbar account menu', () => {
  it('makes the avatar and name a menu button that lists the three account items', async () => {
    const { wrapper, trigger } = await openTopbar()
    expect(trigger.attributes('aria-haspopup')).toBe('menu')
    expect(trigger.attributes('aria-expanded')).toBe('false')
    expect(trigger.attributes('aria-label')).toBe('사용자 admin')

    await trigger.trigger('click')

    expect(trigger.attributes('aria-expanded')).toBe('true')
    expect(trigger.attributes('aria-controls')).toBe('topbar-account-menu')
    const menu = wrapper.get('#topbar-account-menu')
    expect(menu.attributes('role')).toBe('menu')
    expect(menu.text()).toContain('admin@example.com')
    expect(wrapper.findAll('[role="menuitem"]').map((item) => item.text())).toEqual(['내 프로필', '비밀번호 변경', '로그아웃'])
  })

  it('logs out in two clicks through the real logout call and closes the menu without asking for confirmation', async () => {
    const logoutCall = apiFake.hold()
    const logoutRoute = apiFake.on('POST /auth/logout', logoutCall.reply)
    locationFake()
    const { wrapper, trigger } = await openTopbar()

    await trigger.trigger('click')
    await wrapper.get('[data-test="account-logout"]').trigger('click')
    await settle()

    expect(logoutRoute.requests).toHaveLength(1)
    expect(wrapper.find('[role="menu"]').exists()).toBe(false)

    logoutCall.release(apiFake.ok({}))
    await settle()
  })

  it('opens my profile and change password in personal settings', async () => {
    const logoutRoute = apiFake.on('POST /auth/logout', apiFake.ok({}))
    const { wrapper, router, trigger } = await openTopbar()

    await trigger.trigger('click')
    await wrapper.get('[data-test="account-profile"]').trigger('click')
    await settle()
    expect(router.currentRoute.value.path).toBe('/settings/me/account')
    expect(wrapper.find('[role="menu"]').exists()).toBe(false)

    await trigger.trigger('click')
    await wrapper.get('[data-test="account-password"]').trigger('click')
    await settle()
    expect(router.currentRoute.value.path).toBe('/settings/me/security')
    expect(logoutRoute.requests).toEqual([])
  })

  it('opens from the keyboard and moves with arrows, Home, and Escape', async () => {
    const { wrapper, trigger } = await openTopbar()

    await trigger.trigger('keydown', { key: 'ArrowDown' })
    await settle()
    expect(document.activeElement).toBe(wrapper.get('[data-test="account-profile"]').element)

    await wrapper.get('[role="menu"]').trigger('keydown', { key: 'ArrowUp' })
    expect(document.activeElement).toBe(wrapper.get('[data-test="account-logout"]').element)

    await wrapper.get('[role="menu"]').trigger('keydown', { key: 'Home' })
    expect(document.activeElement).toBe(wrapper.get('[data-test="account-profile"]').element)

    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
    await settle()
    expect(trigger.attributes('aria-expanded')).toBe('false')
    expect(wrapper.find('[role="menu"]').exists()).toBe(false)
    expect(document.activeElement).toBe(trigger.element)
  })

  it('closes on an outside click and toggles on the button', async () => {
    const { wrapper, trigger } = await openTopbar()

    await trigger.trigger('click')
    expect(wrapper.find('[role="menu"]').exists()).toBe(true)
    document.body.dispatchEvent(new Event('pointerdown', { bubbles: true }))
    await settle()
    expect(wrapper.find('[role="menu"]').exists()).toBe(false)

    await trigger.trigger('click')
    expect(wrapper.find('[role="menu"]').exists()).toBe(true)
    await trigger.trigger('click')
    await settle()
    expect(wrapper.find('[role="menu"]').exists()).toBe(false)
  })

  it.each([
    ['ko', '로그아웃'],
    ['en', 'Log out'],
    ['ja', 'ログアウト'],
  ] as const)('uses the existing log-out label in %s', async (locale, label) => {
    const { wrapper, trigger } = await openTopbar({ locale })
    await trigger.trigger('click')
    expect(wrapper.get('[data-test="account-logout"]').text()).toBe(label)
  })

  it('signs out on the first click with one server call, the stored sign-in dropped, and then the login page', async () => {
    const logoutRoute = apiFake.on('POST /auth/logout', apiFake.ok({}))
    const moves = locationFake('http://localhost/app/')
    const { wrapper } = await openTopbar({ username: 'kim.flowgate', email: 'kim@example.com' })
    localStorage.setItem('fg_refresh_token', 'refresh-me')
    sessionStorage.setItem('fg_access_token', 'access-me')
    localStorage.setItem('flowgate.user.kim.flowgate.recent', 'x')

    await wrapper.get('[data-test="topbar-user"]').trigger('click')
    await wrapper.get('[data-test="account-logout"]').trigger('click')
    await waitUntil(() => moves.navigations.length > 0)

    expect(logoutRoute.requests.map((request) => request.body)).toEqual([{ refresh_token: 'refresh-me' }])
    expect(moves.navigations).toEqual([{ kind: 'href', url: 'http://localhost/login' }])
    expect(localStorage.getItem('fg_refresh_token')).toBeNull()
    expect(sessionStorage.getItem('fg_access_token')).toBeNull()
    expect(localStorage.getItem('flowgate.user.kim.flowgate.recent')).toBeNull()
    expect(useCurrentUser().user.value).toBeNull()
  })
})
