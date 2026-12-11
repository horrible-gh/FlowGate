import { afterEach, describe, expect, it } from 'vitest'
import { apiFake } from '@testkit/network/apiFake'
import { settle } from '@testkit/time/settle'
import { mountApp } from '@testkit/mount/mountApp'
import { serveSeededUserRefresh, setCurrentUserWithCaps } from '@testkit/seed/shared/permissions/capabilities'
import AiOtherSettingsPanel from '@/features/ai/manage/AiOtherSettingsPanel.vue'
import { fetchTitleProvider, saveTitleProvider } from '@/features/ai/api'
import type { ProviderItem } from '@/features/ai/types'

const systemAi: ProviderItem[] = [
  { id: 'sys-a', name: 'System A', exec_type: 'api', kind: 'claude', enabled: true, exec_location: 'local' },
]
const policy = { repeat_count_min: 1, repeat_count_max: 5, repeat_count_hard_max: 30 }
const prefs = {
  title_provider: 'auto', title_provider_effective: 'executor',
  repeat_count_max: null, repeat_count_max_effective: 5, repeat_count_default: 5, repeat_count_min: 1, repeat_count_hard_max: 30,
}

async function mountPanel(admin: boolean) {
  setCurrentUserWithCaps({ username: admin ? 'admin' : 'member', email: null, isAdmin: admin })
  serveSeededUserRefresh()
  if (admin) apiFake.on('GET /api/v1/system/ai-settings', apiFake.ok({ providers: systemAi, default_provider_id: 'sys-a', updated_at: null, execution_policy: policy }))
  else apiFake.on('GET /api/v1/system/ai-providers', apiFake.ok({ providers: systemAi, default_provider_id: 'sys-a' }))
  apiFake.on('GET /api/v1/me/ai-providers', apiFake.ok({ providers: [], default_provider_id: null, updated_at: null }))
  apiFake.on('GET /api/v1/me/ai-order', apiFake.ok({ order: [] }))
  const titleSetting = apiFake.on('GET /api/v1/system/settings', apiFake.ok({ settings: [] }))
  apiFake.on('GET /api/v1/me/ai-preferences', apiFake.ok({ ...prefs }))
  const { wrapper } = await mountApp(AiOtherSettingsPanel)
  await settle()
  return { wrapper, titleSetting }
}

describe('the title AI is not in the other settings tab', () => {
  afterEach(() => setCurrentUserWithCaps(null))

  it.each([true, false])('admin=%s: only my own title AI select, the system value is neither shown nor read', async (admin) => {
    const { wrapper, titleSetting } = await mountPanel(admin)
    expect(wrapper.findAll('select')).toHaveLength(1)
    expect(wrapper.find('[data-test="my-title-ai-select"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="title-ai-select"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="title-ai-card"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="system-title-readonly"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('시스템')
    await settle()
    expect(titleSetting.requests).toHaveLength(0)
  })
})

describe('the ai_title_provider contract', () => {
  it('reads only the ai_title_provider row of GET /system/settings', async () => {
    const settings = apiFake.on('GET /api/v1/system/settings',
      apiFake.ok({
        settings: [
          { setting_key: 'ai_repeat_count_max', setting_value: '5', value_type: 'integer' },
          { setting_key: 'ai_title_provider', setting_value: 'sys-a', value_type: 'string' },
        ],
      }),
      apiFake.ok({ settings: [] }))
    await expect(fetchTitleProvider()).resolves.toBe('sys-a')
    await settle()
    expect(settings.requests.map((r) => r.path)).toEqual(['/api/v1/system/settings'])
    await expect(fetchTitleProvider()).resolves.toBeNull()
  })

  it('saves the value alone on PATCH /system/settings', async () => {
    const patch = apiFake.on('PATCH /api/v1/system/settings', apiFake.ok({}))
    await saveTitleProvider('executor')
    await settle()
    expect(patch.requests[0].body).toEqual({ updates: { ai_title_provider: 'executor' } })
  })
})
