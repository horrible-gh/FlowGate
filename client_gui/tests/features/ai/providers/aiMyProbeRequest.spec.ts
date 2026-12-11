import { describe, expect, it } from 'vitest'
import i18n from '@shared/i18n'
import AiProvidersPanel from '@/features/ai/providers/AiProvidersPanel.vue'
import * as api from '@/features/ai/api'
import type { ProviderItem } from '@/features/ai/types'
import { serveSeededUserRefresh, setCurrentUserWithCaps as setCurrentUser } from '@testkit/seed/shared/permissions/capabilities'
import { apiFake } from '@testkit/network/apiFake'
import { mountApp } from '@testkit/mount/mountApp'
import { cliCatalogReplies } from '@testkit/seed/features/ai/cliCatalogReplies'
import { restoreConnection } from '@testkit/seed/shared/connectionRestore'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

// My AI's execution check through the real probeMyAi, answered by the network fake.
// The request the screen really sends (exec_type / exec_location of the row it shows) is what these tests check.

const myApi: ProviderItem = { id: 'my-api', name: 'My GPT', exec_type: 'api', exec_location: 'local', kind: 'openai',
  enabled: true, api_key_set: true, api_base_url: 'https://api.openai.com/v1', api_model: 'gpt-5' }
const myRemoteCli: ProviderItem = { id: 'my-rcli', name: 'My Remote CLI', exec_type: 'cli', exec_location: 'remote',
  kind: 'claude', enabled: true, cli_command: 'claude -p', target_agent_id: 'agt_1' }

const probes = () => apiFake.requests.filter((request) => request.path.includes('/test-provider'))

describe('probeMyAi request body', () => {
  it('sends the API row the screen shows, with exec_location as a string', async () => {
    apiFake.on('POST /api/v1/me/ai-providers/my-api/test-provider', apiFake.ok({ status: 'ok' }))
    await api.probeMyAi(myApi)
    await settle()
    expect(probes()).toHaveLength(1)
    expect(probes()[0].path).toBe('/api/v1/me/ai-providers/my-api/test-provider')
    expect(probes()[0].body).toEqual({ exec_type: 'api', exec_location: 'local' })
  })

  it('sends a remote CLI row as remote, with the long remote CLI timeout', async () => {
    const clock = fakeClock()
    apiFake.on('POST /api/v1/me/ai-providers/my-rcli/test-provider', apiFake.hold().reply)
    let settled = false
    const probe = api.probeMyAi(myRemoteCli).catch((error: unknown) => { settled = true; return error })
    await settle()
    expect(probes()[0].body).toEqual({ exec_type: 'cli', exec_location: 'remote' })
    // The remote CLI probe gives its Agent 130 s before the request times out (130_000 ms in the screen's API adapter).
    await clock.advance(129_999)
    await settle()
    expect(settled).toBe(false)
    await clock.advance(1)
    await settle()
    expect(settled).toBe(true)
    await probe
    await restoreConnection(clock)
  })

  it('sends local for a row without exec_location', async () => {
    apiFake.on('POST /api/v1/me/ai-providers/my-api/test-provider', apiFake.ok({ status: 'ok' }))
    await api.probeMyAi({ ...myApi, exec_location: undefined } as unknown as ProviderItem)
    await settle()
    expect(probes()[0].body).toEqual({ exec_type: 'api', exec_location: 'local' })
  })
})

async function mountAiList(list: ProviderItem[]) {
  setCurrentUser({ username: 'admin', email: null, isAdmin: true })
  serveSeededUserRefresh()
  apiFake.on('GET /api/v1/system/ai-settings', apiFake.ok({ providers: [], default_provider_id: null, updated_at: null }))
  apiFake.on('GET /api/v1/me/ai-providers', apiFake.ok({ providers: list, default_provider_id: null, updated_at: null }))
  apiFake.on('GET /api/v1/me/ai-order', apiFake.ok({ order: [] }))
  apiFake.on('GET /api/v1/me/agents', apiFake.ok({ agents: [] }))
  apiFake.on('GET /api/v1/system/agents', apiFake.ok({ agents: [] }))
  cliCatalogReplies()
  const { wrapper } = await mountApp(AiProvidersPanel)
  await settle()
  return wrapper
}

describe('AI list: my remote CLI row whose saved connection changed', () => {
  it('posts the shown row and words provider_changed as 「Unable to check — Stored settings changed, execution not attempted」', async () => {
    apiFake.on('POST /api/v1/me/ai-providers/my-rcli/test-provider', apiFake.ok({ status: 'skipped', reason: 'provider_changed' }))
    const wrapper = await mountAiList([myRemoteCli])
    const card = wrapper.findAll('.provider-card').find((c) => c.text().includes('My Remote CLI'))!
    await card.find('button[aria-label="실행 확인"]').trigger('click')
    await settle()
    expect(apiFake.sequence()).not.toContain('POST /api/v1/system/ai-settings/test-provider')
    expect(probes()[0].path).toBe('/api/v1/me/ai-providers/my-rcli/test-provider')
    expect(probes()[0].body).toEqual({ exec_type: 'cli', exec_location: 'remote' })
    expect(document.body.textContent).toContain('My Remote CLI: 확인 불가 — 저장된 설정이 바뀌어 실행하지 않음')
    wrapper.unmount()
  })

  it('words a skipped API row in a toast too, and still announces no API success', async () => {
    apiFake.on('POST /api/v1/me/ai-providers/my-api/test-provider',
      apiFake.ok({ status: 'skipped', reason: 'provider_changed', exec_type: 'cli' }),
      apiFake.ok({ status: 'ok', exec_type: 'api' }))
    const wrapper = await mountAiList([myApi])
    const card = () => wrapper.findAll('.provider-card').find((c) => c.text().includes('My GPT'))!
    await card().find('button[aria-label="실행 확인"]').trigger('click')
    await settle()
    expect(probes()[0].body).toEqual({ exec_type: 'api', exec_location: 'local' })
    expect(document.body.textContent).toContain('My GPT: 확인 불가 — 저장된 설정이 바뀌어 실행하지 않음')
    // A successful API probe stays on the badge only, as before.
    await card().find('button[aria-label="실행 확인"]').trigger('click')
    await settle()
    expect(card().text()).toContain('실행 확인됨')
    expect(document.body.textContent).not.toContain('My GPT: 실행 확인됨')
    wrapper.unmount()
  })

  it('words a keyless API row (api_key_not_set) as 「Unable to check — API Key is not configured」', async () => {
    apiFake.on('POST /api/v1/me/ai-providers/my-api/test-provider',
      apiFake.ok({ status: 'skipped', reason: 'api_key_not_set', exec_type: 'api' }))
    const wrapper = await mountAiList([{ ...myApi, api_key_set: false }])
    const card = wrapper.findAll('.provider-card').find((c) => c.text().includes('My GPT'))!
    await card.find('button[aria-label="실행 확인"]').trigger('click')
    await settle()
    expect(document.body.textContent).toContain('확인 불가 — API 키가 설정되지 않음')
    wrapper.unmount()
  })
})

// Every reason the two probes (provider_probe.py: probe_provider / probe_user_api) can answer with on a row
// that toasts (an API row or a remote CLI row) has its own wording in ko / en / ja, so no toast or badge
// falls back to the bare 「확인 불가」 / 「실행 실패」.
describe('probe reason wording is complete in ko / en / ja', () => {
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
describe('evaluation wording covers every remote failure code in ko / en / ja', () => {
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
