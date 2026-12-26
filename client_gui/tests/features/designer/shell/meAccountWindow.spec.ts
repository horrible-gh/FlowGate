import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'
import i18n from '@shared/i18n'
import { registerAppMessages } from '@/app/i18n'
import { setCurrentUser } from '@/core/auth/currentUser'
import { openMeWindow } from '@/core/overlay/settingsWindows'
import DesignerTaskbar from '@/features/designer/shell/DesignerTaskbar.vue'
import { SettingsWindows } from '@/features/settings'
import { elementSize } from '@testkit/browser/elementSize'
import { apiFake } from '@testkit/network/apiFake'
import { signIn, writeLog } from '@testkit/seed/features/settings/settingsReplies'

// The Designer's account window: it opens my sign-in information and the display language over the
// Designer, and brings that one window back instead of opening a second. No finished-card retention row.

registerAppMessages(i18n)

const clickAction = (action: string) => (document.querySelector(`[data-modeless-action="${action}"]`) as HTMLButtonElement).click()
const body = () => document.querySelector('[data-test="me-account-window"]')

async function openTaskbar() {
  elementSize(HTMLElement.prototype, { width: 1100 })
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/', component: { template: '<div />' } }] })
  const wrapper: VueWrapper = mount(DesignerTaskbar, { global: { plugins: [i18n, router] }, attachTo: document.body })
  mount(SettingsWindows, { global: { plugins: [i18n, router] }, attachTo: document.body })
  return { wrapper, router }
}

async function openMenu(wrapper: VueWrapper) {
  await wrapper.get('.menu-trigger').trigger('click')
  await flushPromises()
}

async function openWindow() {
  openMeWindow('account')
  await flushPromises()
}

beforeEach(() => {
  i18n.global.locale.value = 'ko'
  signIn('token')
  setCurrentUser({ username: 'me', email: 'me@flowgate.local', isAdmin: false })
  apiFake.on('GET /api/v1/*', apiFake.ok({ settings: {} }))
  apiFake.on('PATCH /api/v1/*', apiFake.ok({ settings: {} }))
})

afterEach(() => {
  setCurrentUser(null)
  i18n.global.locale.value = 'ko'
})

describe('the Designer account window', () => {
  it('has no item in the menu: the account screen is in the Settings tab', async () => {
    const { wrapper } = await openTaskbar()
    await flushPromises()
    await openMenu(wrapper)
    expect(wrapper.findAll('[data-card]').length).toBeGreaterThan(0)
    expect(wrapper.find('[data-card="account"]').exists()).toBe(false)
  })

  it('opens my sign-in information and the language buttons over the Designer, with no request of its own', async () => {
    const { wrapper, router } = await openTaskbar()
    await flushPromises()
    const before = apiFake.requests.length
    await openWindow()
    expect(router.currentRoute.value.path).toBe('/')
    expect(wrapper.find('[role="menu"]').exists()).toBe(false)
    expect(document.querySelectorAll('[data-test="me-account-window"]')).toHaveLength(1)
    expect(document.querySelector('.ui-modeless-title')?.textContent?.trim()).toBe(i18n.global.t('gui.taskbar.account_window'))
    expect(body()!.querySelector('[data-testid="me-username"]')!.textContent).toBe('me')
    expect(body()!.querySelector('[data-testid="me-email"]')!.textContent).toBe('me@flowgate.local')
    expect([...body()!.querySelectorAll('[data-locale]')].map((n) => n.getAttribute('data-locale'))).toEqual(['ko', 'ja', 'en'])
    // The retention row is gone.
    expect(body()!.querySelector('[data-card="retention"], #me-retention')).toBeNull()
    // No settings navigation or page frame inside the window, and nothing was read or written for it.
    expect(body()!.querySelector('.settings-shell-view, .fgs-layout, .fgs-nav')).toBeNull()
    expect(apiFake.requests.length).toBe(before)
    expect(writeLog()).toEqual([])
  })

  it('switches the display language from the window: the title, the card and preferred_locale follow', async () => {
    await openTaskbar()
    await flushPromises()
    await openWindow()
    ;(body()!.querySelector('[data-locale="en"]') as HTMLButtonElement).click()
    await flushPromises()
    expect(i18n.global.locale.value).toBe('en')
    expect(localStorage.getItem('preferred_locale')).toBe('en')
    expect(body()!.querySelector('[data-locale="en"]')!.getAttribute('aria-pressed')).toBe('true')
    expect(document.querySelector('.ui-modeless-title')?.textContent?.trim()).toBe('My settings · Account')
    expect(writeLog()).toEqual([])
  })

  it('keeps one window through minimize and restore, and closes', async () => {
    const { wrapper } = await openTaskbar()
    await flushPromises()
    await openWindow()
    clickAction('minimize')
    await flushPromises()
    expect(wrapper.findAll('.minimized-item')).toHaveLength(1)
    expect(wrapper.get('.minimized-item').text()).toBe(String(i18n.global.t('gui.taskbar.account_window')))
    await openWindow()
    expect(document.querySelectorAll('[data-test="me-account-window"]')).toHaveLength(1)
    expect(wrapper.find('.minimized-item').exists()).toBe(false)
    clickAction('close')
    await flushPromises()
    expect(body()).toBeNull()
  })
})
