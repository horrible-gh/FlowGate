import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'
import i18n from '@shared/i18n'
import Topbar from '@/app/components/Topbar.vue'
import { registerAppMessages } from '@/app/i18n'
import { useCurrentUser } from '@/core/auth/currentUser'
import { setCurrentUserWithCaps as setCurrentUser } from '../helpers/capabilities'

// The main screen Topbar's 로그아웃 runs the real core/auth logout() right away: the server call,
// the stored tokens dropped, then /login. Only the transport (serverLogout) is replaced.
// The menu itself is covered by topbarAccountMenu.0072.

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
  return { w: wrapper, trigger: wrapper.get('[data-test="topbar-user"]') }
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

describe('main screen Topbar log out (F90-40)', () => {
  it('logs out on the first click: server logout, tokens gone, then /login', async () => {
    const { w, trigger } = await setup()
    localStorage.setItem('fg_refresh_token', 'refresh-me')
    sessionStorage.setItem('fg_access_token', 'access-me')
    localStorage.setItem('flowgate.user.kim.flowgate.recent', 'x')
    const location = captureLocation()
    try {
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
})
