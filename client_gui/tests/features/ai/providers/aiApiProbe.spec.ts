import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import type { DOMWrapper } from '@vue/test-utils'
import i18n from '@shared/i18n'
import AiProvidersPanel from '@/features/ai/providers/AiProvidersPanel.vue'
import type { ProviderItem } from '@/features/ai/types'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake } from '@testkit/network/apiFake'
import { cliPresetAnswers } from '@testkit/seed/features/ai/cliPresetAnswers'
import { serveSeededUserRefresh, setCurrentUserWithCaps } from '@testkit/seed/shared/permissions/capabilities'
import { settle } from '@testkit/time/settle'

// The AI list gives a system API row a execution check button, and a failed test names its cause (API key error, model name error, ...)
// instead of a bare failure.

const systemAi: ProviderItem[] = [
  { id: 'sys-cli', name: 'Claude CLI', exec_type: 'cli', exec_location: 'local', kind: 'claude', enabled: true, cli_command: 'claude -p' },
  { id: 'sys-api', name: 'DeepInfra', exec_type: 'api', exec_location: 'local', kind: 'openai', enabled: true, api_key_set: true,
    api_base_url: 'https://api.deepinfra.com/v1/openai', api_model: 'zai-org/GLM-5.3-Flash' },
]

const SYSTEM_PROBE = 'POST /api/v1/system/ai-settings/test-provider'

async function mountPanel() {
  apiFake.on('GET /api/v1/system/ai-settings', apiFake.ok({ providers: systemAi, default_provider_id: 'sys-cli', updated_at: null }))
  apiFake.on('GET /api/v1/me/ai-providers', apiFake.ok({ providers: [], default_provider_id: null, updated_at: null }))
  const { wrapper } = await mountApp(AiProvidersPanel)
  await settle()
  return wrapper
}

const probeButton = (card: DOMWrapper<Element>) => card.find('button[aria-label="실행 확인"]')

beforeEach(() => {
  serveSeededUserRefresh()
  setCurrentUserWithCaps({ username: 'admin', email: null, isAdmin: true })
  apiFake.on('GET /api/v1/me/ai-order', apiFake.ok({ order: [] }))
  cliPresetAnswers()
})
afterEach(() => {
  setCurrentUserWithCaps(null)
})

describe('AI list: API connection test', () => {
  it('shows Check execution on a system API row and badges the cause of a failure', async () => {
    const probe = apiFake.on(SYSTEM_PROBE, apiFake.ok({ status: 'api_failed', reason: 'model_not_found' }))
    const wrapper = await mountPanel()
    const card = wrapper.findAll('.provider-card')[1]!
    expect(probeButton(card).exists()).toBe(true)
    await probeButton(card).trigger('click')
    await settle()
    expect(probe.requests).toHaveLength(1)
    expect(probe.requests[0]!.body).toMatchObject({ exec_type: 'api', provider_id: 'sys-api' })
    expect(wrapper.findAll('.provider-card')[1]!.text()).toContain('모델명 오류')
    expect(document.body.textContent).toContain('DeepInfra: 모델명 오류')
  })

  it('badges a key error and a success', async () => {
    const probe = apiFake.on(SYSTEM_PROBE, apiFake.ok({ status: 'api_failed', reason: 'auth_failed' }), apiFake.ok({ status: 'ok' }))
    const wrapper = await mountPanel()
    await probeButton(wrapper.findAll('.provider-card')[1]!).trigger('click')
    await settle()
    expect(wrapper.findAll('.provider-card')[1]!.text()).toContain('API 키 오류')
    await probeButton(wrapper.findAll('.provider-card')[1]!).trigger('click')
    await settle()
    expect(probe.requests).toHaveLength(2)
    expect(wrapper.findAll('.provider-card')[1]!.text()).toContain('실행 확인됨')
  })

  it('shows Check execution on my AI API rows (local and remote) and tries them on my route', async () => {
    const mine: ProviderItem[] = [
      { id: 'my-api', name: 'My GPT', exec_type: 'api', exec_location: 'local', kind: 'openai', enabled: true, api_key_set: true,
        api_base_url: 'https://api.openai.com/v1', api_model: 'gpt-5' },
      { id: 'my-cli', name: 'My CLI', exec_type: 'cli', exec_location: 'local', kind: 'claude', enabled: true, cli_command: 'claude -p' },
    ]
    apiFake.on('GET /api/v1/system/ai-settings', apiFake.ok({ providers: [], default_provider_id: null, updated_at: null }))
    apiFake.on('GET /api/v1/me/ai-providers', apiFake.ok({ providers: mine, default_provider_id: null, updated_at: null }))
    const system = apiFake.on(SYSTEM_PROBE, apiFake.ok({ status: 'ok' }))
    const probe = apiFake.on('POST /api/v1/me/ai-providers/my-api/test-provider', apiFake.ok({ status: 'api_failed', reason: 'api_base_url_blocked' }))
    const { wrapper } = await mountApp(AiProvidersPanel)
    await settle()
    const cards = wrapper.findAll('.provider-card')
    const apiCard = cards.find((card) => card.text().includes('My GPT'))!
    const cliCard = cards.find((card) => card.text().includes('My CLI'))!
    expect(probeButton(cliCard).exists()).toBe(false)
    await probeButton(apiCard).trigger('click')
    await settle()
    expect(probe.requests).toHaveLength(1)
    expect(system.requests).toHaveLength(0)
    expect(document.body.textContent).toContain('My GPT: 공개 주소가 아님')
  })

  it('falls back to a plain failure label for an unknown cause', async () => {
    apiFake.on(SYSTEM_PROBE, apiFake.ok({ status: 'api_failed', reason: 'something_new' }))
    const wrapper = await mountPanel()
    await probeButton(wrapper.findAll('.provider-card')[1]!).trigger('click')
    await settle()
    expect(wrapper.findAll('.provider-card')[1]!.text()).toContain(i18n.global.t('gui.ai.owned.probe_failed'))
  })
})
