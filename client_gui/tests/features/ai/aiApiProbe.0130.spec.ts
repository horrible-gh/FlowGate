import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '@shared/i18n'
import { registerAppMessages } from '@/app/i18n'
import { setCurrentUserWithCaps as setCurrentUser } from '../../helpers/capabilities'
import AiProvidersPanel from '@/features/ai/providers/AiProvidersPanel.vue'
import * as api from '@/features/ai/api'
import type { ProviderItem } from '@/features/ai/types'
import { mockCliCatalog } from './cliCatalogMock'

// flowgate.v02test.0130 F130: a system API row gets the 실행 확인 button in the AI list, and a failed
// test names its cause (API 키 오류, 모델명 오류, ...) instead of a bare failure.

registerAppMessages(i18n)

const systemAi: ProviderItem[] = [
  { id: 'sys-cli', name: 'Claude CLI', exec_type: 'cli', exec_location: 'local', kind: 'claude', enabled: true, cli_command: 'claude -p' },
  { id: 'sys-api', name: 'DeepInfra', exec_type: 'api', exec_location: 'local', kind: 'openai', enabled: true, api_key_set: true,
    api_base_url: 'https://api.deepinfra.com/v1/openai', api_model: 'zai-org/GLM-5.3-Flash' },
]

async function mountPanel() {
  vi.spyOn(api, 'fetchSystemAi').mockResolvedValue({ providers: systemAi, default_provider_id: 'sys-cli', updated_at: null })
  vi.spyOn(api, 'fetchMyAi').mockResolvedValue({ providers: [], default_provider_id: null, updated_at: null })
  setCurrentUser({ username: 'admin', email: null, isAdmin: true })
  const wrapper = mount(AiProvidersPanel, { global: { plugins: [i18n] }, attachTo: document.body })
  await flushPromises()
  return wrapper
}

const probeButton = (card: ReturnType<ReturnType<typeof mount>['find']>) => card.find('button[aria-label="실행 확인"]')

describe('AI list: API connection test (F130)', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
    i18n.global.locale.value = 'ko'
    mockCliCatalog()
  })
  afterEach(() => {
    setCurrentUser(null)
    document.body.innerHTML = ''
  })

  it('shows 실행 확인 on a system API row and badges the cause of a failure', async () => {
    const probe = vi.spyOn(api, 'probeSystemAi').mockResolvedValue({ status: 'api_failed', reason: 'model_not_found' })
    const wrapper = await mountPanel()
    const card = wrapper.findAll('.provider-card')[1]
    expect(probeButton(card).exists()).toBe(true)
    await probeButton(card).trigger('click')
    await flushPromises()
    expect(probe).toHaveBeenCalledWith(expect.objectContaining({ id: 'sys-api', exec_type: 'api' }))
    expect(wrapper.findAll('.provider-card')[1].text()).toContain('모델명 오류')
    expect(document.body.textContent).toContain('DeepInfra: 모델명 오류')
    wrapper.unmount()
  })

  it('badges a key error and a success', async () => {
    const probe = vi.spyOn(api, 'probeSystemAi').mockResolvedValueOnce({ status: 'api_failed', reason: 'auth_failed' })
    const wrapper = await mountPanel()
    await probeButton(wrapper.findAll('.provider-card')[1]).trigger('click')
    await flushPromises()
    expect(wrapper.findAll('.provider-card')[1].text()).toContain('API 키 오류')
    probe.mockResolvedValueOnce({ status: 'ok' })
    await probeButton(wrapper.findAll('.provider-card')[1]).trigger('click')
    await flushPromises()
    expect(wrapper.findAll('.provider-card')[1].text()).toContain('실행 확인됨')
    wrapper.unmount()
  })

  it('falls back to a plain failure label for an unknown cause', async () => {
    vi.spyOn(api, 'probeSystemAi').mockResolvedValue({ status: 'api_failed', reason: 'something_new' })
    const wrapper = await mountPanel()
    await probeButton(wrapper.findAll('.provider-card')[1]).trigger('click')
    await flushPromises()
    expect(wrapper.findAll('.provider-card')[1].text()).toContain(i18n.global.t('gui.ai.owned.probe_failed'))
    wrapper.unmount()
  })
})
