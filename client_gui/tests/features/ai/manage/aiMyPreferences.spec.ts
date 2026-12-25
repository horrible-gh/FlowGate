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

// My own title AI (/me/ai-preferences), for every user, on the Other settings tab.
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

const selectValue = (wrapper: Awaited<ReturnType<typeof mountPanel>>) =>
  (wrapper.get('[data-test="my-title-ai-select"]').element as HTMLSelectElement).value
const sent = (method: string) => apiFake.requests.filter((request) => request.method === method)

describe('my title AI on the Other settings tab', () => {
  it.each([false, true])('admin=%s: shows my values only, in one column, with no system column or its note', async (admin) => {
    const wrapper = await mountPanel({ admin })
    expect(wrapper.find('[data-test="repeat-row"]').exists()).toBe(false)
    const titleRow = wrapper.get('[data-test="title-row"]')
    expect(wrapper.findAll('[role="columnheader"]')).toHaveLength(0)
    expect(titleRow.findAll('[role="cell"]')).toHaveLength(1)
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

  it('says my values could not load when they cannot be read or are not in the contract shape', async () => {
    let wrapper = await mountPanel({ prefs: notFound('no route') })
    expect(wrapper.find('[data-test="my-title-ai-card"]').exists()).toBe(false)
    expect(wrapper.get('[data-test="title-row"]').text()).toContain('불러오지 못했습니다')
    wrapper.unmount()
    wrapper = await mountPanel({ prefs: apiFake.ok({ settings: {} }) })
    expect(wrapper.get('[data-test="title-row"]').text()).toContain('불러오지 못했습니다')
    expect(wrapper.find('[data-test="my-title-ai-card"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('tells an administrator too that my values could not load, with no system editor in their place', async () => {
    const wrapper = await mountPanel({ admin: true, prefs: notFound('no route') })
    expect(apiFake.sequence()).toContain('GET /api/v1/me/ai-preferences')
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
    expect(apiFake.sequence().filter((request) => request !== 'GET /api/v1/me/capabilities')).toEqual(['GET /api/v1/me/ai-preferences'])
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

  it('shows the localized reason for flat contract errors', async () => {
    await expectLocalizedErrors('flat')
  })

  it('shows the localized reason for enveloped contract errors', async () => {
    await expectLocalizedErrors('envelope')
  })
})
