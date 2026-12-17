import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'
import i18n from '@shared/i18n'
import { registerAppMessages } from '@/app/i18n'
import { setCurrentUser } from '@/core/auth/currentUser'
import DesignerTaskbar from '@/features/designer/shell/DesignerTaskbar.vue'
import { SettingsWindows } from '@/features/settings'
import { elementSize } from '@testkit/browser/elementSize'
import { apiFake } from '@testkit/network/apiFake'
import { signIn, writeLog } from '@testkit/seed/features/settings/settingsReplies'

// The Designer's account window: the menu card opens my sign-in information and the display language over the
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
  it('puts the card after the theme and agents cards in the settings group', async () => {
    const { wrapper } = await openTaskbar()
    await flushPromises()
    await openMenu(wrapper)
    const cards = wrapper.get(`.menu-group-row[aria-label="${i18n.global.t('gui.taskbar.group_cards')}"]`)
    expect(cards.findAll('.menu-card').map((c) => c.attributes('data-card'))).toEqual(['card-basic', 'card-work', 'card-test'])
    const settings = wrapper.get(`.menu-group-row[aria-label="${i18n.global.t('gui.taskbar.group_settings')}"]`)
    expect(settings.findAll('.menu-card').map((c) => c.attributes('data-card'))).toEqual(['preferences', 'theme', 'agents', 'account', 'security'])
    expect(wrapper.get('[data-card="account"]').text()).toContain(i18n.global.t('gui.taskbar.account'))
    expect(wrapper.get('[data-card="account"]').attributes('data-card-state')).toBe('closed')
  })

  it('opens my sign-in information and the language buttons over the Designer, with no request of its own', async () => {
    const { wrapper, router } = await openTaskbar()
    await flushPromises()
    const before = apiFake.requests.length
    await openMenu(wrapper)
    await wrapper.get('[data-card="account"]').trigger('click')
    await flushPromises()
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
    const { wrapper } = await openTaskbar()
    await flushPromises()
    await openMenu(wrapper)
    await wrapper.get('[data-card="account"]').trigger('click')
    await flushPromises()
    ;(body()!.querySelector('[data-locale="en"]') as HTMLButtonElement).click()
    await flushPromises()
    expect(i18n.global.locale.value).toBe('en')
    expect(localStorage.getItem('preferred_locale')).toBe('en')
    expect(body()!.querySelector('[data-locale="en"]')!.getAttribute('aria-pressed')).toBe('true')
    expect(document.querySelector('.ui-modeless-title')?.textContent?.trim()).toBe('My settings · Account')
    expect(writeLog()).toEqual([])
  })

  it('keeps one window through minimize and restore, and closes back to a card with no dot', async () => {
    const { wrapper } = await openTaskbar()
    await flushPromises()
    await openMenu(wrapper)
    const card = () => wrapper.get('[data-card="account"]')
    await card().trigger('click')
    await flushPromises()
    clickAction('minimize')
    await flushPromises()
    expect(wrapper.findAll('.minimized-item')).toHaveLength(1)
    expect(wrapper.get('.minimized-item').text()).toBe(String(i18n.global.t('gui.taskbar.account_window')))
    await openMenu(wrapper)
    expect(card().attributes('data-card-state')).toBe('minimized')
    expect(card().find('[data-test="menu-card-dot"]').exists()).toBe(true)
    expect(wrapper.get('[data-card="agents"]').attributes('data-card-state')).toBe('closed')
    await card().trigger('click')
    await flushPromises()
    expect(document.querySelectorAll('[data-test="me-account-window"]')).toHaveLength(1)
    expect(wrapper.find('.minimized-item').exists()).toBe(false)
    clickAction('close')
    await flushPromises()
    expect(body()).toBeNull()
    await openMenu(wrapper)
    expect(card().attributes('data-card-state')).toBe('closed')
    expect(card().find('[data-test="menu-card-dot"]').exists()).toBe(false)
  })
})
