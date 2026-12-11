import { beforeEach, describe, expect, it } from 'vitest'
import AiProviderEditDialog from '@/features/ai/providers/AiProviderEditDialog.vue'
import { validateProvider } from '@/features/ai/providers/providerValidation'
import type { SystemAgent } from '@/features/settings/types'
import type { ProviderItem } from '@/features/ai/types'
import type { VueWrapper } from '@vue/test-utils'
import { apiFake } from '@testkit/network/apiFake'
import { mountApp } from '@testkit/mount/mountApp'
import { cliCatalogReplies } from '@testkit/seed/features/ai/cliCatalogReplies'
import { settle } from '@testkit/time/settle'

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

/** The Agent lists of both owners: the system list and my own list answer the same agents. */
function agentRoutes(agents: SystemAgent[]) {
  apiFake.on('GET /api/v1/system/agents', apiFake.ok({ agents }))
  apiFake.on('GET /api/v1/me/agents', apiFake.ok({ agents }))
}
const sentPaths = () => apiFake.sequence()

async function open(provider: ProviderItem | null, agents: SystemAgent[], props: Record<string, unknown> = {}) {
  agentRoutes(agents)
  const { wrapper: w } = await mountApp(AiProviderEditDialog, {
    props: { open: true, provider, owner: 'system', ownerChoices: ['system'], ...props },
  })
  await settle()
  return { w }
}
const $ = <T extends Element = HTMLElement>(selector: string) => document.querySelector(selector) as T | null
const agentSelect = () => $<HTMLSelectElement>('#provider-agent')!
const cells = () => Array.from(document.querySelectorAll<HTMLOptionElement>('#provider-agent option')).filter((o) => o.value)
const save = () => $<HTMLButtonElement>('.dialog-actions .ui-btn--primary')!
async function choose(id: string, v: string) {
  const el = $<HTMLSelectElement>(`#${id}`)!
  el.value = v
  el.dispatchEvent(new Event('change'))
  await settle()
}
async function type(id: string, v: string) {
  const el = $<HTMLInputElement>(`#${id}`)!
  el.value = v
  el.dispatchEvent(new Event('input'))
  await settle()
}
const saved = (w: VueWrapper) => {
  const calls = (w.emitted('save') ?? []) as [ProviderItem][]
  return calls[calls.length - 1]?.[0]
}
const unmountAll = (...wrappers: VueWrapper[]) => {
  wrappers.forEach((w) => w.unmount())
  document.body.innerHTML = ''
}

beforeEach(() => { cliCatalogReplies() })

describe('remote API connections of AI providers', () => {
  it('shows the target Agent next to Execution method with the curl hint', async () => {
    await open(null, [agent('a')])
    await choose('provider-exec', 'remote_api')
    expect(agentSelect().closest('.form-group')!.classList.contains('ghost')).toBe(false)
    expect($('#provider-exec')!.closest('.form-group')!.classList.contains('span-all')).toBe(false)
  })

  it('cannot pick an Agent that does not report ai_api, and says so when none can', async () => {
    const { w } = await open(null, [agent('a'), agent('noapi', noApi)])
    await choose('provider-exec', 'remote_api')
    expect(cells().map((c) => [c.value, c.disabled])).toEqual([['a', false], ['noapi', true]])
    unmountAll(w)
    const { w: v } = await open(null, [agent('noapi', noApi)])
    await choose('provider-exec', 'remote_api')
    expect(document.body.textContent).toContain('API를 실행할 수 있는(ai_api) 에이전트가 없습니다.')
    unmountAll(v)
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
    unmountAll(w)
  })

  it('drops a remote CLI pick without ai_api when switching to remote API', async () => {
    const { w } = await open(null, [agent('a'), agent('noapi', noApi)])
    await choose('provider-exec', 'remote_cli')
    await choose('provider-agent', 'noapi')
    expect(agentSelect().value).toBe('noapi')
    await choose('provider-exec', 'remote_api')
    expect(agentSelect().value).toBe('')
    unmountAll(w)
  })

  it('lets my AI use remote API with my Agents', async () => {
    const { w } = await open(null, [agent('me')], { owner: 'user', ownerChoices: ['user'] })
    await choose('provider-exec', 'remote_api')
    expect(sentPaths()).toContain('GET /api/v1/me/agents')
    expect(sentPaths()).not.toContain('GET /api/v1/system/agents')
    await type('provider-api-key', 'fake-key')
    await choose('provider-agent', 'me')
    save().click()
    expect(saved(w)).toMatchObject({ exec_type: 'api', exec_location: 'remote', target_agent_id: 'me' })
    unmountAll(w)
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
    // The key was not typed again, so the saved connection keeps its stored key (no key is sent).
    expect(saved(w)).toMatchObject({ exec_location: 'remote', target_agent_id: 'a', api_key: null })
    unmountAll(w)
  })
})

describe('remote API validation', () => {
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
