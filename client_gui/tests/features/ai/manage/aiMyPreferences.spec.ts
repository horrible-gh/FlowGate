import { beforeEach, describe, expect, it } from 'vitest'
import i18n from '@shared/i18n'
import { registerAppMessages } from '@/app/i18n'
import AiOtherSettingsPanel from '@/features/ai/manage/AiOtherSettingsPanel.vue'
import * as api from '@/features/ai/api'
import type { MyAiPreferences, ProviderItem } from '@/features/ai/types'
import { serveSeededUserRefresh, setCurrentUserWithCaps as setCurrentUser } from '@testkit/seed/shared/permissions/capabilities'
import { apiFake, type Reply } from '@testkit/network/apiFake'
import { httpError, notFound } from '@testkit/network/httpErrors'
import { mountApp } from '@testkit/mount/mountApp'
import { settle } from '@testkit/time/settle'

registerAppMessages(i18n)

// My own repeat limit and title AI (/me/ai-preferences), for every user, on the Other settings tab.
const systemAi: ProviderItem[] = [
  { id: 'sys-a', name: 'System A', exec_type: 'api', kind: 'claude', enabled: true, exec_location: 'local' },
  { id: 'sys-off', name: 'System off', exec_type: 'cli', kind: 'claude', enabled: false, exec_location: 'local' },
]
const myAi: ProviderItem[] = [{ id: 'my-a', name: 'My A', exec_type: 'cli', kind: 'claude', enabled: true, exec_location: 'local' }]
const policy = { repeat_count_min: 1, repeat_count_max: 5, repeat_count_hard_max: 30 }
const basePrefs: MyAiPreferences = {
  title_provider: 'auto', title_provider_effective: 'executor',
  repeat_count_max: null, repeat_count_max_effective: 3, repeat_count_default: 5, repeat_count_min: 1, repeat_count_hard_max: 30,
}

beforeEach(() => {
  setCurrentUser({ username: 'member', email: null, isAdmin: false })
  serveSeededUserRefresh()
})

async function mountPanel({ admin = false, prefs = apiFake.ok(basePrefs), locale = 'ko' as 'ko' | 'en' | 'ja' }: {
  admin?: boolean
  prefs?: Reply
  locale?: 'ko' | 'en' | 'ja'
} = {}) {
  setCurrentUser({ username: admin ? 'admin' : 'member', email: null, isAdmin: admin })
  if (admin) {
    apiFake.on('GET /api/v1/system/ai-settings', apiFake.ok({ providers: systemAi, default_provider_id: 'sys-a', updated_at: null, execution_policy: policy }))
  } else {
    apiFake.on('GET /api/v1/system/ai-providers', apiFake.ok({ providers: systemAi, default_provider_id: 'sys-a' }))
  }
  apiFake.on('GET /api/v1/me/ai-providers', apiFake.ok({ providers: myAi, default_provider_id: null, updated_at: null }))
  apiFake.on('GET /api/v1/me/ai-order', apiFake.ok({ order: ['my-a', 'sys-a', 'sys-off'] }))
  apiFake.on('GET /api/v1/me/ai-preferences', prefs)
  const { wrapper } = await mountApp(AiOtherSettingsPanel, { locale })
  await settle(3)
  return wrapper
}

const value = (wrapper: Awaited<ReturnType<typeof mountPanel>>) => wrapper.get('[data-test="my-repeat-value"]').text()
const selectValue = (wrapper: Awaited<ReturnType<typeof mountPanel>>) =>
  (wrapper.get('[data-test="my-title-ai-select"]').element as HTMLSelectElement).value
const sent = (method: string) => apiFake.requests.filter((request) => request.method === method)

describe('my repeat limit and title AI (Other settings tab)', () => {
  it.each([false, true])('admin=%s: shows my values only, in one column, with no system column or its note', async (admin) => {
    const wrapper = await mountPanel({ admin })
    const repeatRow = wrapper.get('[data-test="repeat-row"]')
    const titleRow = wrapper.get('[data-test="title-row"]')
    expect(wrapper.findAll('[role="columnheader"]')).toHaveLength(0)
    expect(repeatRow.findAll('[role="cell"]')).toHaveLength(1)
    expect(titleRow.findAll('[role="cell"]')).toHaveLength(1)
    expect(repeatRow.get('.repeat-info b').text()).toBe('최대 반복 횟수')
    expect(repeatRow.find('[data-test="my-repeat-card"]').exists()).toBe(true)
    expect(value(wrapper)).toBe('3')
    expect(titleRow.get('.repeat-info b').text()).toBe('제목 짓기 AI')
    expect(titleRow.find('[data-test="my-title-ai-card"]').exists()).toBe(true)
    expect(selectValue(wrapper)).toBe('executor') // A stored 'auto' shows as the AI that answered
    expect(wrapper.find('[data-test^="system-"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="title-ai-card"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('시스템 (관리자)')
    expect(wrapper.text()).not.toContain('관리자가 아니면')
    expect(apiFake.sequence()).not.toContain('GET /api/v1/system/settings')
    wrapper.unmount()
  })

  it('lists Same AI that replied (default), Off, a separator, then the enabled AI I can use in my order — no Auto', async () => {
    const wrapper = await mountPanel()
    const options = wrapper.findAll('[data-test="my-title-ai-select"] option')
    expect(options.map((o) => o.text())).toEqual(['답한 AI 그대로', '끄기', '──────────', 'My A', 'System A'])
    expect(options.map((o) => (o.element as HTMLOptionElement).value).slice(0, 2)).toEqual(['executor', 'off'])
    expect(options.map((o) => (o.element as HTMLOptionElement).value)).not.toContain('auto')
    expect((options[2].element as HTMLOptionElement).disabled).toBe(true)
    wrapper.unmount()
  })

  it('saves a title AI choice at once and puts the previous back when the save fails', async () => {
    apiFake.on('PATCH /api/v1/me/ai-preferences',
      apiFake.ok({ ...basePrefs, title_provider: 'sys-a', title_provider_effective: 'sys-a' }),
      httpError(422, { ok: false, error: { code: 'invalid_title_provider' } }))
    let wrapper = await mountPanel()
    await wrapper.get('[data-test="my-title-ai-select"]').setValue('sys-a')
    await settle(3)
    expect(sent('PATCH')).toHaveLength(1)
    expect(sent('PATCH')[0].body).toEqual({ title_provider: 'sys-a' })
    expect(selectValue(wrapper)).toBe('sys-a')
    wrapper.unmount()

    wrapper = await mountPanel()
    await wrapper.get('[data-test="my-title-ai-select"]').setValue('off')
    await settle(3)
    expect(sent('PATCH')).toHaveLength(2)
    expect(selectValue(wrapper)).toBe('executor')
    expect(document.body.textContent).toContain(String(i18n.global.t('gui.ai.errors.invalid_title_provider')))
    wrapper.unmount()
  })

  it('steps my repeat limit within 1 ~ 30 (no system ceiling) and saves each change at once', async () => {
    apiFake.on('PATCH /api/v1/me/ai-preferences', (request) => {
      const update = request.body as { repeat_count_max?: number | null }
      return apiFake.ok({
        ...basePrefs, repeat_count_max: update.repeat_count_max ?? null, repeat_count_max_effective: update.repeat_count_max ?? 5,
      })
    })
    const wrapper = await mountPanel({ prefs: apiFake.ok({ ...basePrefs, repeat_count_max: 5, repeat_count_max_effective: 5 }) })
    await wrapper.get('[data-test="my-repeat-increase"]').trigger('click')
    await settle(3)
    expect(sent('PATCH').at(-1)?.body).toEqual({ repeat_count_max: 6 }) // above the default 5
    expect(value(wrapper)).toBe('6')
    expect((wrapper.get('[data-test="my-repeat-increase"]').element as HTMLButtonElement).disabled).toBe(false)
    await wrapper.get('[data-test="my-repeat-decrease"]').trigger('click')
    await settle(3)
    expect(sent('PATCH').at(-1)?.body).toEqual({ repeat_count_max: 5 })
    expect(value(wrapper)).toBe('5')
    wrapper.unmount()
  })

  it('stops at 30', async () => {
    const wrapper = await mountPanel({ prefs: apiFake.ok({ ...basePrefs, repeat_count_max: 30, repeat_count_max_effective: 30 }) })
    expect((wrapper.get('[data-test="my-repeat-increase"]').element as HTMLButtonElement).disabled).toBe(true)
    await wrapper.get('[data-test="my-repeat-increase"]').trigger('click')
    await settle(3)
    expect(sent('PATCH')).toHaveLength(0)
    expect(value(wrapper)).toBe('30')
    wrapper.unmount()
  })

  it('goes back to the system default (null) and hides the reset while no value of my own is set', async () => {
    apiFake.on('PATCH /api/v1/me/ai-preferences', apiFake.ok({ ...basePrefs, repeat_count_max: null, repeat_count_max_effective: 5 }))
    const wrapper = await mountPanel({ prefs: apiFake.ok({ ...basePrefs, repeat_count_max: 2, repeat_count_max_effective: 2 }) })
    const reset = wrapper.get('[data-test="my-repeat-reset"]')
    expect(reset.text()).toBe('기본값으로')
    await reset.trigger('click')
    await settle(3)
    expect(sent('PATCH').at(-1)?.body).toEqual({ repeat_count_max: null })
    expect(value(wrapper)).toBe('5')
    expect(wrapper.find('[data-test="my-repeat-reset"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('puts the previous repeat limit back when the save is refused', async () => {
    apiFake.on('PATCH /api/v1/me/ai-preferences', httpError(422, { ok: false, error: { code: 'repeat_count_out_of_range' } }))
    const wrapper = await mountPanel()
    await wrapper.get('[data-test="my-repeat-decrease"]').trigger('click')
    await settle(3)
    expect(value(wrapper)).toBe('3')
    expect(document.body.textContent).toContain(String(i18n.global.t('gui.ai.errors.repeat_count_out_of_range')))
    wrapper.unmount()
  })

  it('says my values could not load when they cannot be read or are not in the contract shape', async () => {
    let wrapper = await mountPanel({ prefs: notFound('no route') })
    expect(wrapper.find('[data-test="my-repeat-card"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="my-title-ai-card"]').exists()).toBe(false)
    expect(wrapper.get('[data-test="repeat-row"]').text()).toContain('불러오지 못했습니다')
    wrapper.unmount()
    wrapper = await mountPanel({ prefs: apiFake.ok({ settings: {} }) })
    expect(wrapper.find('[data-test="my-repeat-card"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('tells an administrator too that my values could not load, with no system editor in their place', async () => {
    const wrapper = await mountPanel({ admin: true, prefs: notFound('no route') })
    expect(apiFake.sequence()).toContain('GET /api/v1/me/ai-preferences')
    expect(wrapper.find('[data-test="my-repeat-card"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="my-title-ai-card"]').exists()).toBe(false)
    expect(wrapper.get('[data-test="title-row"]').text()).toContain('불러오지 못했습니다')
    expect(wrapper.find('[data-test="system-repeat-card"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('names the new choices in English and Japanese', async () => {
    let wrapper = await mountPanel({ locale: 'en' })
    expect(wrapper.findAll('[data-test="my-title-ai-select"] option').map((o) => o.text()).slice(0, 2)).toEqual(['Same AI that answered', 'Off'])
    wrapper.unmount()
    wrapper = await mountPanel({ locale: 'ja' })
    expect(wrapper.findAll('[data-test="my-title-ai-select"] option').map((o) => o.text()).slice(0, 2)).toEqual(['回答したAIのまま', 'オフ'])
    wrapper.unmount()
  })
})

describe('/me/ai-preferences contract', () => {
  it('reads GET /api/v1/me/ai-preferences', async () => {
    apiFake.on('GET /api/v1/me/ai-preferences', apiFake.ok(basePrefs))
    await expect(api.fetchMyAiPreferences()).resolves.toEqual(basePrefs)
    await settle(3)
    expect(apiFake.sequence().filter((request) => request !== 'GET /auth/me')).toEqual(['GET /api/v1/me/ai-preferences'])
  })

  it('sends only the changed field on PATCH /api/v1/me/ai-preferences', async () => {
    apiFake.on('PATCH /api/v1/me/ai-preferences', apiFake.ok(basePrefs))
    await api.saveMyAiPreferences({ repeat_count_max: null })
    await api.saveMyAiPreferences({ title_provider: 'off' })
    await settle(3)
    expect(sent('PATCH').map((request) => [request.path, request.body])).toEqual([
      ['/api/v1/me/ai-preferences', { repeat_count_max: null }],
      ['/api/v1/me/ai-preferences', { title_provider: 'off' }],
    ])
  })

  async function expectLocalizedErrors(shape: 'flat' | 'envelope') {
    i18n.global.locale.value = 'ko'
    const refused = (code: string, extra: Record<string, unknown> = {}) => httpError(422,
      shape === 'flat' ? { code, ...extra } : { ok: false, error: { code } })
    apiFake.on('PATCH /api/v1/me/ai-preferences',
      refused('repeat_count_out_of_range', { max: 30 }),
      refused('invalid_title_provider'))
    await expect(api.saveMyAiPreferences({ repeat_count_max: 99 })).rejects.toThrow(
      String(i18n.global.t('gui.ai.errors.repeat_count_out_of_range')),
    )
    await expect(api.saveMyAiPreferences({ title_provider: 'x' })).rejects.toThrow(
      String(i18n.global.t('gui.ai.errors.invalid_title_provider')),
    )
  }

  it.fails('product bug: flat preference errors lose the server code and localized reason', async () => {
    await expectLocalizedErrors('flat')
  })

  it('shows the localized reason for enveloped contract errors', async () => {
    await expectLocalizedErrors('envelope')
  })
})
