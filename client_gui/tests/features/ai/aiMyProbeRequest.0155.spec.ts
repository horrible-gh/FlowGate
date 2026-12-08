import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

// flowgate.v02test.0155 F155-12 re-rework: my AI's 실행 확인 through the real probeMyAi (no probeMyAi mock).
// Only the HTTP layer (@shared/api postRequest) is replaced, so the request body the screen really
// sends -- exec_type / exec_location of the row it shows -- is what these tests check.

const postRequest = vi.hoisted(() => vi.fn())
vi.mock('@shared/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@shared/api')>()),
  postRequest,
}))

import i18n from '@shared/i18n'
import { registerAppMessages } from '@/app/i18n'
import { setCurrentUserWithCaps as setCurrentUser } from '../../helpers/capabilities'
import AiProvidersPanel from '@/features/ai/providers/AiProvidersPanel.vue'
import * as api from '@/features/ai/api'
import * as settingsApi from '@/features/settings/api'
import type { ProviderItem } from '@/features/ai/types'
import { mockCliCatalog } from './cliCatalogMock'

registerAppMessages(i18n)

const myApi: ProviderItem = { id: 'my-api', name: 'My GPT', exec_type: 'api', exec_location: 'local', kind: 'openai',
  enabled: true, api_key_set: true, api_base_url: 'https://api.openai.com/v1', api_model: 'gpt-5' }
const myRemoteCli: ProviderItem = { id: 'my-rcli', name: 'My Remote CLI', exec_type: 'cli', exec_location: 'remote',
  kind: 'claude', enabled: true, cli_command: 'claude -p', target_agent_id: 'agt_1' }

describe('probeMyAi request body (F155)', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
    postRequest.mockReset()
    postRequest.mockResolvedValue({ data: { status: 'ok' } })
  })

  it('sends the API row the screen shows, with exec_location as a string', async () => {
    await api.probeMyAi(myApi)
    expect(postRequest).toHaveBeenCalledTimes(1)
    const [url, body] = postRequest.mock.calls[0]
    expect(url).toBe('/api/v1/me/ai-providers/my-api/test-provider')
    expect(body).toEqual({ exec_type: 'api', exec_location: 'local' })
  })

  it('sends a remote CLI row as remote, with the long remote CLI timeout', async () => {
    await api.probeMyAi(myRemoteCli)
    const [, body, config] = postRequest.mock.calls[0]
    expect(body).toEqual({ exec_type: 'cli', exec_location: 'remote' })
    expect(config).toEqual({ timeout: 130_000 })
  })

  it('sends local for a row without exec_location', async () => {
    await api.probeMyAi({ ...myApi, exec_location: undefined } as unknown as ProviderItem)
    expect(postRequest.mock.calls[0][1]).toEqual({ exec_type: 'api', exec_location: 'local' })
  })
})

describe('AI list: my remote CLI row whose saved connection changed (F155)', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
    postRequest.mockReset()
    i18n.global.locale.value = 'ko'
    mockCliCatalog()
  })
  afterEach(() => {
    setCurrentUser(null)
    document.body.innerHTML = ''
  })

  it('posts the shown row and words provider_changed as 「확인 불가 — 저장된 설정이 바뀌어 실행하지 않음」', async () => {
    vi.spyOn(api, 'fetchSystemAi').mockResolvedValue({ providers: [], default_provider_id: null, updated_at: null })
    vi.spyOn(api, 'fetchMyAi').mockResolvedValue({ providers: [myRemoteCli], default_provider_id: null, updated_at: null })
    vi.spyOn(settingsApi, 'listPersonalAgents').mockResolvedValue([])
    vi.spyOn(settingsApi, 'listSystemAgents').mockResolvedValue([])
    const system = vi.spyOn(api, 'probeSystemAi')
    postRequest.mockResolvedValue({ data: { status: 'skipped', reason: 'provider_changed' } })
    setCurrentUser({ username: 'admin', email: null, isAdmin: true })
    const wrapper = mount(AiProvidersPanel, { global: { plugins: [i18n] }, attachTo: document.body })
    await flushPromises()
    const card = wrapper.findAll('.provider-card').find((c) => c.text().includes('My Remote CLI'))!
    await card.find('button[aria-label="실행 확인"]').trigger('click')
    await flushPromises()
    expect(system).not.toHaveBeenCalled()
    const probeCall = postRequest.mock.calls.find(([url]) => String(url).includes('/test-provider'))!
    expect(probeCall[0]).toBe('/api/v1/me/ai-providers/my-rcli/test-provider')
    expect(probeCall[1]).toEqual({ exec_type: 'cli', exec_location: 'remote' })
    expect(document.body.textContent).toContain('My Remote CLI: 확인 불가 — 저장된 설정이 바뀌어 실행하지 않음')
    wrapper.unmount()
  })

  it('words a skipped API row in a toast too, and still announces no API success', async () => {
    vi.spyOn(api, 'fetchSystemAi').mockResolvedValue({ providers: [], default_provider_id: null, updated_at: null })
    vi.spyOn(api, 'fetchMyAi').mockResolvedValue({ providers: [myApi], default_provider_id: null, updated_at: null })
    vi.spyOn(settingsApi, 'listPersonalAgents').mockResolvedValue([])
    vi.spyOn(settingsApi, 'listSystemAgents').mockResolvedValue([])
    postRequest.mockResolvedValue({ data: { status: 'skipped', reason: 'provider_changed', exec_type: 'cli' } })
    setCurrentUser({ username: 'admin', email: null, isAdmin: true })
    const wrapper = mount(AiProvidersPanel, { global: { plugins: [i18n] }, attachTo: document.body })
    await flushPromises()
    const card = () => wrapper.findAll('.provider-card').find((c) => c.text().includes('My GPT'))!
    await card().find('button[aria-label="실행 확인"]').trigger('click')
    await flushPromises()
    const probeCall = postRequest.mock.calls.find(([url]) => String(url).includes('/test-provider'))!
    expect(probeCall[1]).toEqual({ exec_type: 'api', exec_location: 'local' })
    expect(document.body.textContent).toContain('My GPT: 확인 불가 — 저장된 설정이 바뀌어 실행하지 않음')
    // A successful API probe stays on the badge only (F130), as before.
    postRequest.mockResolvedValue({ data: { status: 'ok', exec_type: 'api' } })
    await card().find('button[aria-label="실행 확인"]').trigger('click')
    await flushPromises()
    expect(card().text()).toContain('실행 확인됨')
    expect(document.body.textContent).not.toContain('My GPT: 실행 확인됨')
    wrapper.unmount()
  })

  it('words a keyless API row (api_key_not_set) as 「확인 불가 — API 키가 설정되지 않음」', async () => {
    vi.spyOn(api, 'fetchSystemAi').mockResolvedValue({ providers: [], default_provider_id: null, updated_at: null })
    vi.spyOn(api, 'fetchMyAi').mockResolvedValue({ providers: [{ ...myApi, api_key_set: false }], default_provider_id: null, updated_at: null })
    vi.spyOn(settingsApi, 'listPersonalAgents').mockResolvedValue([])
    vi.spyOn(settingsApi, 'listSystemAgents').mockResolvedValue([])
    postRequest.mockResolvedValue({ data: { status: 'skipped', reason: 'api_key_not_set', exec_type: 'api' } })
    setCurrentUser({ username: 'admin', email: null, isAdmin: true })
    const wrapper = mount(AiProvidersPanel, { global: { plugins: [i18n] }, attachTo: document.body })
    await flushPromises()
    const card = wrapper.findAll('.provider-card').find((c) => c.text().includes('My GPT'))!
    await card.find('button[aria-label="실행 확인"]').trigger('click')
    await flushPromises()
    expect(document.body.textContent).toContain('확인 불가 — API 키가 설정되지 않음')
    wrapper.unmount()
  })
})

// Every reason the two probes (provider_probe.py: probe_provider / probe_user_api) can answer with on a row
// that toasts (an API row or a remote CLI row) has its own wording in ko / en / ja, so no toast or badge
// falls back to the bare 「확인 불가」 / 「실행 실패」.
describe('probe reason wording is complete in ko / en / ja (F155)', () => {
  const skipped = ['internal_error', 'provider_changed', 'provider_unavailable', 'provider_not_found',
    'provider_disabled', 'not_api', 'api_key_not_set', 'remote_cli_unsupported']
  const failed = ['timeout', 'transport_failed', 'provider_launch_failed', 'execution_failed', 'auth_failed',
    'endpoint_not_found', 'model_not_found', 'rate_limited', 'empty_response', 'output_limit_reached',
    'reasoning_only', 'output_truncated', 'api_base_url_blocked',
    'remote_agent_failed', 'remote_cli_failed', 'remote_agent_unassigned', 'remote_agent_unavailable',
    'remote_agent_offline', 'remote_agent_no_response', 'remote_agent_rejected',
    'remote_agent_failed_before_start', 'remote_agent_workdir_unset', 'remote_api_curl_missing',
    'ai_api_capability_missing', 'ai_cli_capability_missing']

  it.each(['ko', 'en', 'ja'])('%s words every skipped and failed reason', (locale) => {
    const te = (key: string) => i18n.global.te(key, locale)
    const unwordedSkip = skipped.filter((r) => !te(`gui.ai.evaluation.reason.${r}`) && !te(`gui.ai.errors.${r}`))
    const unwordedFail = failed.filter((r) => !te(`gui.ai.evaluation.reason.${r}`))
    expect(unwordedSkip).toEqual([])
    expect(unwordedFail).toEqual([])
  })
})

// AI Evaluation stores an Agent-side failure under its own code (evaluation/service.py _failure_reason), so every
// failure code of the remote leg (ai/invoke/engine/providers/remote.py) needs wording too. remote_result_unavailable
// once reached the screen as a bare code.
describe('evaluation wording covers every remote failure code in ko / en / ja (F155)', () => {
  const remote = ['remote_agent_unassigned', 'remote_agent_unavailable', 'remote_agent_offline',
    'remote_api_base_unreachable', 'remote_agent_workdir_unverified', 'remote_agent_workdir_unset',
    'remote_previous_job_unsettled', 'remote_job_refused', 'remote_agent_no_response', 'remote_agent_rejected',
    'remote_termination_unconfirmed', 'remote_result_unavailable', 'remote_job_watch_failed',
    'remote_agent_mismatch', 'remote_cancelled_before_start', 'remote_agent_failed_before_start',
    'remote_fast_fail', 'unknown_variable', 'remote_api_curl_missing', 'ai_api_capability_missing']

  it.each(['ko', 'en', 'ja'])('%s words every remote failure code', (locale) => {
    const unworded = remote.filter((r) => !i18n.global.te(`gui.ai.evaluation.reason.${r}`, locale))
    expect(unworded).toEqual([])
  })
})
