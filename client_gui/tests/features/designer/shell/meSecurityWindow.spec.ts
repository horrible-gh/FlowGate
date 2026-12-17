import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'
import i18n from '@shared/i18n'
import { registerAppMessages } from '@/app/i18n'
import { setCurrentUser } from '@/core/auth/currentUser'
import type { AuthSession } from '@/features/settings/meApi'
import DesignerTaskbar from '@/features/designer/shell/DesignerTaskbar.vue'
import { SettingsWindows } from '@/features/settings'
import { elementSize } from '@testkit/browser/elementSize'
import { locationFake } from '@testkit/browser/locationFake'
import { apiFake } from '@testkit/network/apiFake'
import { settle } from '@testkit/time/settle'
import { callLog, lastBody, signIn, writeLog } from '@testkit/seed/features/settings/settingsReplies'

// The Designer's security window: the menu card opens the password change and my sign-in sessions over the
// Designer, and brings that one window back instead of opening a second.

registerAppMessages(i18n)

let rows: AuthSession[] = []
const session = (id: string, current: boolean): AuthSession => ({
  session_id: id, device_label: current ? 'Chrome · Windows' : 'Firefox · Linux', ip_display: '10.0.0.' + id.slice(1),
  created_at: '2026-11-20T00:00:00Z', last_used_at: '2026-11-22T00:00:00Z', is_current: current,
}) as AuthSession

const clickAction = (action: string) => (document.querySelector(`[data-modeless-action="${action}"]`) as HTMLButtonElement).click()
const body = () => document.querySelector('[data-test="me-security-window"]')
const click = async (selector: string) => {
  (document.querySelector(selector) as HTMLElement).click()
  await flushPromises()
}
const sessionReads = () => callLog().filter((call) => call === 'GET /auth/sessions').length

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
  setCurrentUser({ username: 'me', email: null, isAdmin: false })
  rows = [session('s1', true), session('s2', false), session('s3', false)]
  apiFake.on('GET /api/v1/*', apiFake.ok({ settings: {} }))
  apiFake.on('PATCH /api/v1/*', apiFake.ok({ settings: {} }))
  apiFake.on('GET /auth/sessions', () => apiFake.ok({ sessions: rows.map((r) => ({ ...r })) }))
  apiFake.on('DELETE /auth/sessions/:id', (request) => {
    const id = request.path.split('/').pop()!
    rows = rows.filter((r) => r.session_id !== id)
    return apiFake.ok({ session_id: id })
  })
  apiFake.on('POST /auth/sessions/revoke-others', () => {
    const before = rows.length
    rows = rows.filter((r) => r.is_current)
    return apiFake.ok({ revoked_count: before - rows.length })
  })
  apiFake.on('POST /auth/password/change', apiFake.ok({ message: 'changed' }))
  apiFake.on('POST /auth/logout', apiFake.ok({}))
})

afterEach(() => {
  setCurrentUser(null)
  i18n.global.locale.value = 'ko'
})

describe('the Designer security window', () => {
  it('puts the card last in the settings group, after the account card', async () => {
    const { wrapper } = await openTaskbar()
    await flushPromises()
    await openMenu(wrapper)
    const settings = wrapper.get(`.menu-group-row[aria-label="${i18n.global.t('gui.taskbar.group_settings')}"]`)
    expect(settings.findAll('.menu-card').map((c) => c.attributes('data-card'))).toEqual(['preferences', 'theme', 'agents', 'account', 'security'])
    expect(wrapper.get('[data-card="security"]').text()).toContain(i18n.global.t('gui.taskbar.security'))
    expect(wrapper.get('[data-card="security"]').attributes('data-card-state')).toBe('closed')
    // Nothing is read for the window until its card is pressed.
    expect(sessionReads()).toBe(0)
  })

  it('opens the password row and my sessions over the Designer, without the settings page frame and without leaving the page', async () => {
    const { wrapper, router } = await openTaskbar()
    await flushPromises()
    await openMenu(wrapper)
    await wrapper.get('[data-card="security"]').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/')
    expect(wrapper.find('[role="menu"]').exists()).toBe(false)
    expect(document.querySelectorAll('[data-test="me-security-window"]')).toHaveLength(1)
    expect(document.querySelector('.ui-modeless-title')?.textContent?.trim()).toBe(i18n.global.t('gui.taskbar.security_window'))
    expect(sessionReads()).toBe(1)
    expect([...body()!.querySelectorAll('[data-session]')].map((n) => n.getAttribute('data-session'))).toEqual(['s1', 's2', 's3'])
    expect(body()!.querySelector('[data-session="s1"] [data-testid="session-current"]')).not.toBeNull()
    expect(body()!.querySelector('[data-session="s1"] [data-testid="revoke-session"]')).toBeNull()
    expect(body()!.querySelector('[data-testid="password-open"]')).not.toBeNull()
    expect(body()!.querySelector('[data-testid="current-password"]')).toBeNull()
    expect(body()!.querySelector('.settings-shell-view, .fgs-layout, .fgs-nav')).toBeNull()
  })

  it('ends another session from the window and re-reads the list; the current one is only offered sign-out', async () => {
    const where = locationFake()
    const { wrapper } = await openTaskbar()
    await flushPromises()
    await openMenu(wrapper)
    await wrapper.get('[data-card="security"]').trigger('click')
    await flushPromises()
    await click('[data-test="me-security-window"] [data-session="s2"] [data-testid="revoke-session"]')
    expect(callLog()).toContain('DELETE /auth/sessions/s2')
    expect(sessionReads()).toBe(2)
    expect([...body()!.querySelectorAll('[data-session]')].map((n) => n.getAttribute('data-session'))).toEqual(['s1', 's3'])
    // Signing out the others asks first: cancel sends nothing, confirm sends the one request.
    await click('[data-test="me-security-window"] [data-testid="revoke-others"]')
    await click('[data-testid="confirm-cancel"]')
    expect(callLog()).not.toContain('POST /auth/sessions/revoke-others')
    await click('[data-test="me-security-window"] [data-testid="revoke-others"]')
    await click('[data-testid="confirm-ok"]')
    expect(callLog().filter((call) => call === 'POST /auth/sessions/revoke-others')).toHaveLength(1)
    expect([...body()!.querySelectorAll('[data-session]')].map((n) => n.getAttribute('data-session'))).toEqual(['s1'])
    expect(body()!.querySelector('[data-testid="revoke-others"]')).toBeNull()
    expect(where.navigations).toEqual([])
    await click('[data-test="me-security-window"] [data-testid="logout-current"]')
    await settle(3)
    expect(callLog()).toContain('POST /auth/logout')
    expect(where.navigations.map((n) => n.url)).toEqual([expect.stringMatching(/\/login$/)])
  })

  it('changes the password from the window: a mismatch sends nothing, a match sends the one request', async () => {
    const { wrapper } = await openTaskbar()
    await flushPromises()
    await openMenu(wrapper)
    await wrapper.get('[data-card="security"]').trigger('click')
    await flushPromises()
    await click('[data-test="me-security-window"] [data-testid="password-open"]')
    const fill = async (testid: string, value: string) => {
      const input = body()!.querySelector(`[data-testid="${testid}"]`) as HTMLInputElement
      input.value = value
      input.dispatchEvent(new Event('input'))
      await flushPromises()
    }
    const submit = async () => {
      body()!.querySelector('form[data-card="password"]')!.dispatchEvent(new Event('submit', { cancelable: true }))
      await flushPromises()
    }
    await fill('current-password', 'OldP@ssw0rd123')
    await fill('new-password', 'NewP@ssw0rd123')
    await fill('confirm-password', 'Different123')
    await submit()
    expect(writeLog()).toEqual([])
    expect(body()!.querySelector('[data-testid="password-error"]')!.textContent).toContain(i18n.global.t('gui.settings.self.security.mismatch'))
    await fill('confirm-password', 'NewP@ssw0rd123')
    await submit()
    expect(writeLog()).toEqual(['POST /auth/password/change'])
    expect(lastBody('POST', '/auth/password/change')).toEqual({ current_password: 'OldP@ssw0rd123', new_password: 'NewP@ssw0rd123' })
    expect(body()!.querySelector('[data-testid="password-done"]')).not.toBeNull()
  })

  it('keeps one window through minimize and restore, and closes back to a card with no dot', async () => {
    const { wrapper } = await openTaskbar()
    await flushPromises()
    await openMenu(wrapper)
    const card = () => wrapper.get('[data-card="security"]')
    await card().trigger('click')
    await flushPromises()
    clickAction('minimize')
    await flushPromises()
    expect(wrapper.findAll('.minimized-item')).toHaveLength(1)
    expect(wrapper.get('.minimized-item svg').attributes('aria-hidden')).toBe('true')
    expect(wrapper.get('.minimized-item').text()).toBe(String(i18n.global.t('gui.taskbar.security_window')))
    await openMenu(wrapper)
    expect(card().attributes('data-card-state')).toBe('minimized')
    expect(card().find('[data-test="menu-card-dot"]').exists()).toBe(true)
    expect(wrapper.get('[data-card="account"]').attributes('data-card-state')).toBe('closed')
    await card().trigger('click')
    await flushPromises()
    expect(document.querySelectorAll('[data-test="me-security-window"]')).toHaveLength(1)
    expect(wrapper.find('.minimized-item').exists()).toBe(false)
    // The list is not read again by minimize and restore.
    expect(sessionReads()).toBe(1)
    clickAction('close')
    await flushPromises()
    expect(body()).toBeNull()
    await openMenu(wrapper)
    expect(card().attributes('data-card-state')).toBe('closed')
    expect(card().find('[data-test="menu-card-dot"]').exists()).toBe(false)
  })
})
