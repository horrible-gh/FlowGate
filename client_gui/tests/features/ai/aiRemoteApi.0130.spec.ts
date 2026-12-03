import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '@shared/i18n'
import { registerAppMessages } from '@/app/i18n'
import AiProviderEditDialog from '@/features/ai/providers/AiProviderEditDialog.vue'
import { validateProvider } from '@/features/ai/providers/providerValidation'
import * as settingsApi from '@/features/settings/api'
import type { SystemAgent } from '@/features/settings/types'
import type { ProviderItem } from '@/features/ai/types'
import { mockCliCatalog } from './cliCatalogMock'

// flowgate.v02test.0130 F130: remote API — the chosen Agent PC calls the API (system AI and my AI).

registerAppMessages(i18n)
const wrappers: VueWrapper[] = []
const agent = (id: string, over: Partial<SystemAgent> = {}): SystemAgent => ({
  agent_id: id, name: `Agent ${id}`, enabled: true, location: 'remote', connection_mode: 'agent_pull',
  local_executable_path: null, configured_capabilities: { ai_cli: true, ai_api: true, storage: false },
  reported_capabilities: { ai_cli: true, ai_api: true, storage: null },
  effective_capabilities: { ai_cli: true, ai_api: true, storage: false },
  registration_status: 'registered', credential_status: 'active', has_registration_history: true,
  enrollment_status: 'none', enrollment_expires_at: null, online_status: 'online', last_seen_at: null,
  agent_version: null, protocol_version: 1, protocol_compatibility: 'compatible',
  last_rejected_protocol_version: null, last_protocol_rejection_at: null, os: 'windows', architecture: null,
  ...over,
} as SystemAgent)
const noApi = { effective_capabilities: { ai_cli: true, ai_api: false, storage: false } }

async function open(provider: ProviderItem | null, agents: SystemAgent[], props: Record<string, unknown> = {}) {
  const personal = vi.spyOn(settingsApi, 'listPersonalAgents').mockResolvedValue(agents)
  const system = vi.spyOn(settingsApi, 'listSystemAgents').mockResolvedValue(agents)
  const w = mount(AiProviderEditDialog, {
    props: { open: true, provider, owner: 'system', ownerChoices: ['system'], ...props },
    global: { plugins: [i18n] }, attachTo: document.body,
  })
  wrappers.push(w)
  await flushPromises()
  return { w, personal, system }
}
const $ = <T extends Element = HTMLElement>(selector: string) => document.querySelector(selector) as T | null
const agentSelect = () => $<HTMLSelectElement>('#provider-agent')!
const cells = () => Array.from(document.querySelectorAll<HTMLOptionElement>('#provider-agent option')).filter((o) => o.value)
const save = () => $<HTMLButtonElement>('.dialog-actions .ui-btn--primary')!
async function choose(id: string, v: string) {
  const el = $<HTMLSelectElement>(`#${id}`)!
  el.value = v
  el.dispatchEvent(new Event('change'))
  await flushPromises()
}
async function type(id: string, v: string) {
  const el = $<HTMLInputElement>(`#${id}`)!
  el.value = v
  el.dispatchEvent(new Event('input'))
  await flushPromises()
}
const saved = (w: VueWrapper) => {
  const calls = (w.emitted('save') ?? []) as [ProviderItem][]
  return calls[calls.length - 1]?.[0]
}

beforeEach(() => { vi.restoreAllMocks(); i18n.global.locale.value = 'ko'; mockCliCatalog() })
afterEach(() => { wrappers.splice(0).forEach((w) => w.unmount()); document.body.innerHTML = '' })

describe('remote API (F130)', () => {
  it('shows the target Agent next to 실행 방식 with the curl hint', async () => {
    await open(null, [agent('a')])
    await choose('provider-exec', 'remote_api')
    expect(agentSelect().closest('.form-group')!.classList.contains('ghost')).toBe(false)
    expect($('#provider-exec')!.closest('.form-group')!.classList.contains('span-all')).toBe(false)
    expect(document.body.textContent).toContain('curl')
    expect(document.body.textContent).toContain('셸 명령을 실행하지 못합니다')
  })

  it('cannot pick an Agent that does not report ai_api, and says so when none can', async () => {
    await open(null, [agent('a'), agent('noapi', noApi)])
    await choose('provider-exec', 'remote_api')
    expect(cells().map((c) => [c.value, c.disabled])).toEqual([['a', false], ['noapi', true]])
    document.body.innerHTML = ''
    wrappers.splice(0).forEach((w) => w.unmount())
    await open(null, [agent('noapi', noApi)])
    await choose('provider-exec', 'remote_api')
    expect(document.body.textContent).toContain('API를 실행할 수 있는(ai_api) 에이전트가 없습니다.')
  })

  it('blocks save until an Agent is picked and sends target_agent_id with the API fields', async () => {
    const { w } = await open(null, [agent('a')])
    await choose('provider-exec', 'remote_api')
    await type('provider-api-key', 'fake-key')
    expect(save().disabled).toBe(true)
    await choose('provider-agent', 'a')
    expect(save().disabled).toBe(false)
    save().click()
    expect(saved(w)).toMatchObject({
      exec_type: 'api', exec_location: 'remote', kind: 'claude', target_agent_id: 'a',
      api_base_url: 'https://api.anthropic.com', api_model: 'claude-sonnet-5-5', api_key: 'fake-key',
    })
  })

  it('drops a remote CLI pick without ai_api when switching to remote API', async () => {
    await open(null, [agent('a'), agent('noapi', noApi)])
    await choose('provider-exec', 'remote_cli')
    await choose('provider-agent', 'noapi')
    expect(agentSelect().value).toBe('noapi')
    await choose('provider-exec', 'remote_api')
    expect(agentSelect().value).toBe('')
  })

  it('lets my AI use remote API with my Agents', async () => {
    const { w, personal, system } = await open(null, [agent('me')], { owner: 'user', ownerChoices: ['user'] })
    await choose('provider-exec', 'remote_api')
    expect(personal).toHaveBeenCalled()
    expect(system).not.toHaveBeenCalled()
    await type('provider-api-key', 'fake-key')
    await choose('provider-agent', 'me')
    save().click()
    expect(saved(w)).toMatchObject({ exec_type: 'api', exec_location: 'remote', target_agent_id: 'me' })
  })

  it('keeps a saved remote API connection and its Agent when editing', async () => {
    const row: ProviderItem = {
      id: 'p1', name: 'Remote Claude', exec_type: 'api', exec_location: 'remote', kind: 'claude', enabled: true,
      api_base_url: 'https://api.anthropic.com', api_model: 'claude-sonnet-5-5', api_key_set: true, target_agent_id: 'a',
    }
    const { w } = await open(row, [agent('a')])
    expect(($('#provider-exec') as HTMLSelectElement).value).toBe('remote_api')
    expect(agentSelect().value).toBe('a')
    save().click()
    expect(saved(w)).toMatchObject({ exec_location: 'remote', target_agent_id: 'a', api_key: null })
  })
})

describe('remote API validation (F130)', () => {
  const api: ProviderItem = {
    id: 'a', name: 'A', exec_type: 'api', exec_location: 'remote', kind: 'openai', enabled: true,
    api_model: 'm', api_base_url: 'https://x.test/v1', api_key: 'k',
  }
  it('needs a target Agent', () => {
    expect(validateProvider(api)).toContainEqual({ field: 'target_agent_id', reason: 'required_for_remote_api' })
    expect(validateProvider({ ...api, target_agent_id: 'agt' })).toEqual([])
    expect(validateProvider({ ...api, exec_location: 'local' })).toEqual([])
  })
})
