import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'
import i18n from '@shared/i18n'
import Topbar from '@/app/components/Topbar.vue'
import { registerAppMessages } from '@/app/i18n'
import { useCurrentUser } from '@/core/auth/currentUser'
import { setCurrentUserWithCaps as setCurrentUser } from '../helpers/capabilities'

// flowgate.v02test.0090 F90-40 (0078-T): the main screen Topbar's user area opens the same account
// menu as the Designer Header (내 프로필 · 비밀번호 변경 · 로그아웃), and 로그아웃 after the confirmation
// runs the real core/auth logout(): the server call, the stored tokens dropped, then /login.
// Only the transport (serverLogout) is replaced.

const server = vi.hoisted(() => ({ logout: vi.fn(async () => {}) }))
vi.mock('@shared/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@shared/api')>()),
  serverLogout: server.logout,
}))

registerAppMessages(i18n)

let wrapper: VueWrapper | undefined

async function setup() {
  setCurrentUser({ username: 'kim.flowgate', email: 'kim@example.com', isAdmin: true })
  const router = createRouter({ history: createMemoryHistory(), routes: [
    { path: '/', name: 'dashboard', component: { template: '<div />' } },
    { path: '/settings/me/account', name: 'settings-me-account', component: { template: '<div />' } },
    { path: '/settings/me/security', name: 'settings-me-security', component: { template: '<div />' } },
  ] })
  await router.push('/')
  wrapper = mount(Topbar, { attachTo: document.body, global: { plugins: [i18n, router] } })
  return { router, w: wrapper, trigger: wrapper.get('[data-test="topbar-user"]') }
}

// jsdom cannot navigate, so location.href is captured the way meSettings.0076.spec.ts does it.
function captureLocation() {
  const realLocation = window.location
  let href = ''
  Object.defineProperty(window, 'location', {
    configurable: true,
    value: {
      ...realLocation,
      get href() { return href || realLocation.href },
      set href(value: string) { href = value },
    },
  })
  return { href: () => href, restore: () => Object.defineProperty(window, 'location', { configurable: true, value: realLocation }) }
}

beforeEach(() => {
  i18n.global.locale.value = 'ko'
  server.logout.mockClear()
})

afterEach(() => {
  wrapper?.unmount()
  wrapper = undefined
  vi.restoreAllMocks()
  setCurrentUser(null)
  localStorage.clear()
  sessionStorage.clear()
})

describe('main screen Topbar account menu (F90-40)', () => {
  it('turns the user area into a menu button that still shows the name and the role', async () => {
    const { trigger } = await setup()
    expect(trigger.element.tagName).toBe('BUTTON')
    expect(trigger.classes()).toContain('gui-user')
    expect(trigger.attributes('aria-haspopup')).toBe('menu')
    expect(trigger.attributes('aria-expanded')).toBe('false')
    expect(trigger.attributes('aria-controls')).toBeUndefined()
    expect(trigger.attributes('aria-label')).toBe('계정 메뉴: kim.flowgate')
    expect(trigger.get('.gui-avatar').text()).toBe('K')
    expect(trigger.get('.gui-user-name').text()).toBe('kim.flowgate')
    expect(trigger.get('.gui-user-sub').text()).toBe('관리자')
  })

  it('opens the same three items as the Designer, under the signed-in identity', async () => {
    const { w, trigger } = await setup()
    await trigger.trigger('click')
    expect(trigger.attributes('aria-expanded')).toBe('true')
    expect(trigger.attributes('aria-controls')).toBe('gui-account-menu')
    const menu = w.get('#gui-account-menu')
    expect(menu.attributes('role')).toBe('menu')
    expect(menu.text()).toContain('kim@example.com')
    expect(w.findAll('[role="menuitem"]').map((b) => b.text())).toEqual(['내 프로필', '비밀번호 변경', '로그아웃'])
  })

  it('sends 내 프로필 and 비밀번호 변경 to the personal settings pages', async () => {
    const { router, w, trigger } = await setup()
    await trigger.trigger('click')
    await w.get('[data-test="account-profile"]').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.name).toBe('settings-me-account')
    expect(w.find('[role="menu"]').exists()).toBe(false)
    await trigger.trigger('click')
    await w.get('[data-test="account-password"]').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.name).toBe('settings-me-security')
  })

  it('logs out only after the confirmation: server logout, tokens gone, then /login', async () => {
    const { w, trigger } = await setup()
    localStorage.setItem('fg_refresh_token', 'refresh-me')
    sessionStorage.setItem('fg_access_token', 'access-me')
    localStorage.setItem('flowgate.user.kim.flowgate.recent', 'x')
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false)
    const location = captureLocation()
    try {
      await trigger.trigger('click')
      await w.get('[data-test="account-logout"]').trigger('click')
      await flushPromises()
      expect(confirm).toHaveBeenCalledWith('로그아웃하시겠습니까?')
      expect(server.logout).not.toHaveBeenCalled()
      expect(location.href()).toBe('')
      expect(localStorage.getItem('fg_refresh_token')).toBe('refresh-me')

      confirm.mockReturnValue(true)
      await trigger.trigger('click')
      await w.get('[data-test="account-logout"]').trigger('click')
      await flushPromises()
      expect(server.logout).toHaveBeenCalledTimes(1)
      expect(location.href()).toBe('/login')
      expect(localStorage.getItem('fg_refresh_token')).toBeNull()
      expect(sessionStorage.getItem('fg_access_token')).toBeNull()
      expect(localStorage.getItem('flowgate.user.kim.flowgate.recent')).toBeNull()
      expect(useCurrentUser().user.value).toBeNull()
    } finally {
      location.restore()
    }
  })

  it('moves with the arrow keys, returns focus on Escape and closes on an outside click', async () => {
    const { w, trigger } = await setup()
    await trigger.trigger('keydown', { key: 'ArrowDown' })
    await flushPromises()
    expect(document.activeElement).toBe(w.get('[data-test="account-profile"]').element)
    await w.get('[role="menu"]').trigger('keydown', { key: 'ArrowDown' })
    expect(document.activeElement).toBe(w.get('[data-test="account-password"]').element)
    await w.get('[role="menu"]').trigger('keydown', { key: 'ArrowUp' })
    await w.get('[role="menu"]').trigger('keydown', { key: 'ArrowUp' })
    expect(document.activeElement).toBe(w.get('[data-test="account-logout"]').element)
    await w.get('[role="menu"]').trigger('keydown', { key: 'Home' })
    expect(document.activeElement).toBe(w.get('[data-test="account-profile"]').element)
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
    await flushPromises()
    expect(trigger.attributes('aria-expanded')).toBe('false')
    expect(document.activeElement).toBe(trigger.element)
    await trigger.trigger('click')
    expect(w.find('[role="menu"]').exists()).toBe(true)
    document.body.dispatchEvent(new Event('pointerdown', { bubbles: true }))
    await flushPromises()
    expect(w.find('[role="menu"]').exists()).toBe(false)
  })

  it.each([
    ['en', 'Account menu: kim.flowgate', 'My profile', 'Log out'],
    ['ja', 'アカウントメニュー: kim.flowgate', 'プロフィール', 'ログアウト'],
  ])('translates the trigger name and the menu in %s', async (locale, aria, profile, out) => {
    const { w, trigger } = await setup()
    i18n.global.locale.value = locale as 'en' | 'ja'
    await flushPromises()
    expect(trigger.attributes('aria-label')).toBe(aria)
    await trigger.trigger('click')
    expect(w.get('[data-test="account-profile"]').text()).toBe(profile)
    expect(w.get('[data-test="account-logout"]').text()).toBe(out)
  })
})
