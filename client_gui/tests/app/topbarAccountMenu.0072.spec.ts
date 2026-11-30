import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'
import i18n from '@shared/i18n'
import Topbar from '@/app/components/Topbar.vue'
import { registerAppMessages } from '@/app/i18n'
import { setCurrentUserWithCaps as setCurrentUser } from '../helpers/capabilities'

// 0072-T: the main screen's top-right avatar opens the account menu; log out calls the
// existing logout() (mocked here — its POST /auth/logout → clean-up → /login path is covered
// by the settings tests) without the Designer header's confirmation step.
const signOut = vi.hoisted(() => vi.fn(async () => {}))
vi.mock('@/core/auth/logout', () => ({ logout: signOut }))
registerAppMessages(i18n)

let wrapper: ReturnType<typeof mount> | undefined

async function setup() {
  setCurrentUser({ username: 'admin', email: 'admin@example.com', isAdmin: true })
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/', component: { template: '<div />' } },
      { path: '/app', name: 'app', component: { template: '<div />' } },
      { path: '/settings/me/account', name: 'settings-me-account', component: { template: '<div />' } },
      { path: '/settings/me/security', name: 'settings-me-security', component: { template: '<div />' } },
    ],
  })
  await router.push('/app')
  wrapper = mount(Topbar, { attachTo: document.body, global: { plugins: [i18n, router] } })
  await flushPromises()
  return { router, w: wrapper }
}

beforeEach(() => {
  signOut.mockClear()
  i18n.global.locale.value = 'ko'
})

afterEach(() => {
  wrapper?.unmount()
  wrapper = undefined
  vi.restoreAllMocks()
  setCurrentUser(null)
})

describe('Topbar account menu (0072-T)', () => {
  it('makes the avatar and name a menu button that lists the three account items', async () => {
    const { w } = await setup()
    const trigger = w.get('button.gui-user')
    expect(trigger.attributes('aria-haspopup')).toBe('menu')
    expect(trigger.attributes('aria-expanded')).toBe('false')
    expect(trigger.attributes('aria-label')).toBe('사용자 admin')

    await trigger.trigger('click')

    expect(trigger.attributes('aria-expanded')).toBe('true')
    expect(trigger.attributes('aria-controls')).toBe('topbar-account-menu')
    const menu = w.get('#topbar-account-menu')
    expect(menu.attributes('role')).toBe('menu')
    expect(menu.text()).toContain('admin@example.com')
    expect(w.findAll('[role="menuitem"]').map((b) => b.text())).toEqual(['내 프로필', '비밀번호 변경', '로그아웃'])
  })

  it('logs out in two clicks (avatar → 로그아웃) through the existing logout(), with no confirmation', async () => {
    const { w } = await setup()
    const confirm = vi.spyOn(window, 'confirm')

    await w.get('button.gui-user').trigger('click')
    await w.get('[data-test="topbar-account-logout"]').trigger('click')
    await flushPromises()

    expect(signOut).toHaveBeenCalledTimes(1)
    expect(confirm).not.toHaveBeenCalled()
    expect(w.find('[role="menu"]').exists()).toBe(false)
  })

  it('opens my profile and change password in personal settings', async () => {
    const { router, w } = await setup()

    await w.get('button.gui-user').trigger('click')
    await w.get('[data-test="topbar-account-profile"]').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/settings/me/account')
    expect(w.find('[role="menu"]').exists()).toBe(false)

    await w.get('button.gui-user').trigger('click')
    await w.get('[data-test="topbar-account-password"]').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/settings/me/security')
    expect(signOut).not.toHaveBeenCalled()
  })

  it('opens from the keyboard and moves with arrows, Home, and Escape', async () => {
    const { w } = await setup()
    const trigger = w.get('button.gui-user')

    await trigger.trigger('keydown', { key: 'ArrowDown' })
    await flushPromises()
    expect(document.activeElement).toBe(w.get('[data-test="topbar-account-profile"]').element)

    await w.get('[role="menu"]').trigger('keydown', { key: 'ArrowUp' })
    expect(document.activeElement).toBe(w.get('[data-test="topbar-account-logout"]').element)

    await w.get('[role="menu"]').trigger('keydown', { key: 'Home' })
    expect(document.activeElement).toBe(w.get('[data-test="topbar-account-profile"]').element)

    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
    await flushPromises()
    expect(trigger.attributes('aria-expanded')).toBe('false')
    expect(w.find('[role="menu"]').exists()).toBe(false)
    expect(document.activeElement).toBe(trigger.element)
  })

  it('closes on an outside click and toggles on the button', async () => {
    const { w } = await setup()
    const trigger = w.get('button.gui-user')

    await trigger.trigger('click')
    expect(w.find('[role="menu"]').exists()).toBe(true)
    document.body.dispatchEvent(new Event('pointerdown', { bubbles: true }))
    await flushPromises()
    expect(w.find('[role="menu"]').exists()).toBe(false)

    await trigger.trigger('click')
    expect(w.find('[role="menu"]').exists()).toBe(true)
    await trigger.trigger('click')
    await flushPromises()
    expect(w.find('[role="menu"]').exists()).toBe(false)
  })

  it.each([
    ['ko', '로그아웃'],
    ['en', 'Log out'],
    ['ja', 'ログアウト'],
  ])('uses the existing log-out label in %s', async (locale, label) => {
    const { w } = await setup()
    i18n.global.locale.value = locale as 'ko' | 'en' | 'ja'
    await w.get('button.gui-user').trigger('click')
    expect(w.get('[data-test="topbar-account-logout"]').text()).toBe(label)
  })
})
