import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { beforeEach, describe, expect, it } from 'vitest'
import { defineComponent, h } from 'vue'
import { RouterView } from 'vue-router'
import api from '@shared/api'
import i18n from '@shared/i18n'
import { registerAppMessages } from '@/app/i18n'
import router from '@/app/router/index'
import { setCurrentUser } from '@/core/auth/currentUser'
import { apiFake } from '@testkit/network/apiFake'
import { callLog, signIn } from '@testkit/seed/features/settings/settingsReplies'

// The My settings hub and the account screen on the real /app router: the language buttons, the username and email
// shown as text, and no finished-card retention row. Reading and writing nothing on entry is part of the check.

registerAppMessages(i18n)

const Host = defineComponent({ render: () => h(RouterView) })
const USER = { username: 'member', email: 'member@flowgate.local', isAdmin: false }

let mark = 0
/** The requests received since the screen was opened. */
const since = (): string[] => callLog().slice(mark)
const writesSince = (): string[] => since().filter((call) => !call.startsWith('GET '))

async function open(url: string): Promise<VueWrapper> {
  window.history.replaceState({}, '', `/app${url}`)
  mark = apiFake.requests.length
  await router.replace(url)
  const w = mount(Host, { global: { plugins: [i18n, router], stubs: { teleport: true } } })
  await flushPromises()
  return w
}

async function go(url: string): Promise<void> {
  await router.push(url)
  await flushPromises()
}

beforeEach(async () => {
  i18n.global.locale.value = 'ko'
  localStorage.clear()
  sessionStorage.clear()
  signIn('token-me-account')
  apiFake.on('GET /api/v1/me/ai-roles', apiFake.ok({ setup_completed: false, selectable_count: 0, options: [], roles: {} }))
  apiFake.on('GET /api/v1/*', apiFake.ok({ settings: {} }))
  apiFake.on('PATCH /api/v1/*', apiFake.ok({ settings: {} }))
  setCurrentUser(USER)
  window.history.replaceState({}, '', '/app/')
  await router.replace('/')
})

describe('the My settings hub and its account screen', () => {
  it('a non-administrator sees the My settings card with exactly its screens, and reads nothing on entry', async () => {
    const hub = await open('/settings')
    expect(hub.findAll('[data-scope-card]').map((c) => c.attributes('data-scope-card'))).toEqual(['me'])
    expect(hub.get('[data-scope-card="me"]').findAll('.tag').map((t) => t.text())).toEqual(['계정 · 화면', '테마', '에이전트', '카드 실행 시간', '보안 · 세션'])
    expect(hub.get('[data-scope-card="me"] a').attributes('href')).toBe('/app/settings/me/account')
    expect(since()).toEqual([])
    await go('/settings/me/account')
    expect(hub.findAll('.subnav [data-subnav]').map((i) => i.attributes('data-subnav'))).toEqual(['account', 'theme', 'agents', 'card_run', 'security'])
    expect(hub.findAll('[data-scope]').map((t) => t.attributes('data-scope'))).toEqual(['me'])
  })

  it('shows the username and email as text with no input and no profile write', async () => {
    const w = await open('/settings/me/account')
    const profile = w.get('[data-card="profile"]')
    expect(w.get('[data-testid="me-username"]').text()).toBe('member')
    expect(w.get('[data-testid="me-email"]').text()).toBe('member@flowgate.local')
    expect(profile.findAll('input, select, textarea, [contenteditable], button')).toHaveLength(0)
    // The account screen shows what bootstrap already read; AI defaults belong elsewhere.
    expect(since()).toEqual([])
    expect(w.text()).not.toContain('AI 역할 기본값')
    expect(writesSince()).toEqual([])
  })

  it('switches ko, ja, en: the title, preferred_locale and the next request X-Locale follow; re-entry keeps it', async () => {
    const w = await open('/settings/me/account')
    const seen: string[] = []
    const original = api.defaults.adapter
    api.defaults.adapter = async (config) => {
      seen.push(String(config.headers.get('X-Locale')))
      return { data: {}, status: 200, statusText: 'OK', headers: {}, config }
    }
    try {
      expect(w.get('[data-locale="ko"]').attributes('aria-pressed')).toBe('true')
      for (const [code, title] of [['ja', 'アカウント · 画面'], ['en', 'Account · display']] as const) {
        await w.get(`[data-locale="${code}"]`).trigger('click')
        await flushPromises()
        expect(i18n.global.locale.value).toBe(code)
        expect(localStorage.getItem('preferred_locale')).toBe(code)
        expect(w.get('.fgs-phead h2').text()).toBe(title)
        expect(w.get(`[data-locale="${code}"]`).attributes('aria-pressed')).toBe('true')
        await api.get('/locale-probe')
      }
    } finally {
      api.defaults.adapter = original
    }
    expect(seen).toEqual(['ja', 'en'])
    // Re-entry: leave and come back, still English.
    apiFake.on('GET /auth/sessions', apiFake.ok({ sessions: [] }))
    await go('/settings/me/security')
    await go('/settings/me/account')
    expect(w.get('[data-locale="en"]').attributes('aria-pressed')).toBe('true')
    expect(w.get('.fgs-phead h2').text()).toBe('Account · display')
    expect(localStorage.getItem('preferred_locale')).toBe('en')
    // Switching the language wrote nothing to the server.
    expect(writesSince()).toEqual([])
  })

  it('the account screen has no retention control and reads or writes nothing for it', async () => {
    const w = await open('/settings/me/account')
    expect(w.find('[data-card="retention"]').exists()).toBe(false)
    expect(w.find('[data-testid="me-retention"]').exists()).toBe(false)
    expect(w.text()).not.toContain('완료 카드 유지 시간')
    expect(w.findAll('[data-card]').map((c) => c.attributes('data-card'))).toEqual(['profile', 'language'])
    expect(since()).toEqual([])
  })
})
