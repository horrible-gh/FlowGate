import { beforeEach, describe, expect, it } from 'vitest'
import i18n from '@shared/i18n'
import AiProviderEditDialog from '@/features/ai/providers/AiProviderEditDialog.vue'
import AiProvidersPanel from '@/features/ai/providers/AiProvidersPanel.vue'
import { validateProvider } from '@/features/ai/providers/providerValidation'
import { toWireProviders } from '@/features/ai/api'
import type { SystemAgent } from '@/features/settings/types'
import type { ProviderItem } from '@/features/ai/types'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake } from '@testkit/network/apiFake'
import { serverError } from '@testkit/network/httpErrors'
import { cliPresetAnswers } from '@testkit/seed/features/ai/cliPresetAnswers'
import { serveSeededUserRefresh, setCurrentUserWithCaps } from '@testkit/seed/shared/permissions/capabilities'
import { settle } from '@testkit/time/settle'

const ADMIN = { username: 'admin', email: null, isAdmin: true }

const agent = (id: string, over: Partial<SystemAgent> = {}): SystemAgent => ({
  agent_id: id, name: `Agent ${id}`, enabled: true, location: 'remote', connection_mode: 'agent_pull',
  local_executable_path: null, configured_capabilities: { ai_cli: true, ai_api: false, storage: false },
  reported_capabilities: { ai_cli: true, ai_api: null, storage: null },
  effective_capabilities: { ai_cli: true, ai_api: false, storage: false },
  registration_status: 'registered', credential_status: 'active', has_registration_history: true,
  enrollment_status: 'none', enrollment_expires_at: null, online_status: 'online', last_seen_at: null,
  agent_version: null, protocol_version: 1, protocol_compatibility: 'compatible',
  last_rejected_protocol_version: null, last_protocol_rejection_at: null, os: null, architecture: null,
  ...over,
} as SystemAgent)
const remote = (target: string | null = null): ProviderItem => ({
  id: 'r1', name: 'R', exec_type: 'cli', exec_location: 'remote', kind: 'custom', enabled: true,
  cli_command: 'fake-cli', target_agent_id: target,
})
const local: ProviderItem = { id: 'l1', name: 'L', exec_type: 'cli', exec_location: 'local', kind: 'custom', enabled: true, cli_command: 'fake-cli' }

// The Agent lists answer the same agents for either owner.
function agentRoutes(agents: SystemAgent[]) {
  apiFake.on('GET /api/v1/me/agents', apiFake.ok({ agents }))
  apiFake.on('GET /api/v1/system/agents', apiFake.ok({ agents }))
}

async function open(provider: ProviderItem | null, agents: SystemAgent[]) {
  agentRoutes(agents)
  const { wrapper } = await mountApp(AiProviderEditDialog, { props: { open: true, provider } })
  await settle()
  return wrapper
}
// The target Agent is a combo box: one option per Agent, name only.
const agentSelect = () => document.querySelector('#provider-agent') as HTMLSelectElement
const cells = () => Array.from(document.querySelectorAll<HTMLOptionElement>('#provider-agent option')).filter((o) => o.value)
const pickAgent = (id: string) => {
  agentSelect().value = id
  agentSelect().dispatchEvent(new Event('change'))
}
const setMode = (value: string) => {
  const select = document.querySelector('#provider-exec') as HTMLSelectElement
  select.value = value
  select.dispatchEvent(new Event('change'))
}
const save = () => document.querySelector('.dialog-actions .ui-btn--primary') as HTMLButtonElement

beforeEach(() => {
  serveSeededUserRefresh()
  cliPresetAnswers()
})

describe('remote CLI target Agent field', () => {
  it('keeps the cell empty for local CLI and shows the field for remote CLI', async () => {
    const w = await open(local, [agent('a')])
    expect(agentSelect().closest('.form-group')!.classList.contains('ghost')).toBe(true)
    expect(cells()).toHaveLength(0)
    await w.setProps({ provider: remote('a') })
    await settle()
    expect(agentSelect().closest('.form-group')!.classList.contains('ghost')).toBe(false)
    expect(cells()).toHaveLength(1)
  })

  it('keeps the saved Agent selected and sends target_agent_id on save', async () => {
    const w = await open(remote('b'), [agent('a'), agent('b')])
    expect(agentSelect().value).toBe('b')
    save().click()
    await settle()
    expect(w.emitted('save')![0][0]).toMatchObject({ exec_location: 'remote', target_agent_id: 'b' })
  })

  it('does not send the value for local CLI', async () => {
    const w = await open({ ...local, target_agent_id: 'x' }, [agent('a')])
    save().click()
    await settle()
    expect(w.emitted('save')![0][0]).not.toHaveProperty('target_agent_id')
  })

  it('shows the name only, online as a dot, and cannot pick an Agent that is offline or cannot run CLI', async () => {
    await open(remote(null), [
      agent('a'),
      agent('down', { online_status: 'offline' }),
      agent('off', { enabled: false }),
      agent('rev', { registration_status: 'revoked', credential_status: 'revoked' }),
      agent('nocli', { effective_capabilities: { ai_cli: false, ai_api: false, storage: false } }),
    ])
    const options = cells()
    expect(options.map((c) => c.textContent?.trim())).toEqual(['● Agent a', '○ Agent down', '○ Agent off', '○ Agent rev', '● Agent nocli'])
    expect(options.map((c) => c.disabled)).toEqual([false, true, true, true, true])
  })

  it('selects nothing automatically with one Agent and blocks save until one is picked', async () => {
    await open(remote(null), [agent('a')])
    expect(agentSelect().value).toBe('')
    expect(save().disabled).toBe(true)
    pickAgent('a')
    await settle()
    expect(save().disabled).toBe(false)
  })

  it('shows one line for zero Agents and for a saved Agent that is gone', async () => {
    const first = await open(remote(null), [])
    expect(document.body.textContent).toContain('사용할 수 있는 에이전트가 없습니다.')
    first.unmount()
    await open(remote('gone'), [agent('a')])
    expect(document.body.textContent).toContain('저장된 에이전트를 찾을 수 없습니다.')
    expect(agentSelect().value).toBe('')
    expect(save().disabled).toBe(true)
  })

  it('uses system Agents for a system AI and my Agents for my AI', async () => {
    const system = apiFake.on('GET /api/v1/system/agents', apiFake.ok({ agents: [agent('sys')] }))
    apiFake.on('GET /api/v1/me/agents', apiFake.ok({ agents: [agent('me')] }))
    await mountApp(AiProviderEditDialog, { props: { open: true, provider: remote('sys'), owner: 'system' } })
    await settle()
    expect(system.requests.length).toBeGreaterThan(0)
    expect(cells().map((c) => c.textContent)).toEqual([expect.stringContaining('Agent sys')])
  })

  it('requires the Agent for remote CLI only', () => {
    const base = { name: 'n', kind: 'custom', exec_type: 'cli' as const, cli_command: 'x' }
    expect(validateProvider({ ...base, exec_location: 'remote' })).toEqual([{ field: 'target_agent_id', reason: 'required_for_remote_cli' }])
    expect(validateProvider({ ...base, exec_location: 'remote', target_agent_id: 'a' })).toEqual([])
    expect(validateProvider({ ...base, exec_location: 'local' })).toEqual([])
  })

  it.each(['ko', 'en', 'ja'])('has the %s texts', (locale) => {
    i18n.global.locale.value = locale as 'ko'
    for (const key of [
      'gui.ai.providers.field_target_agent', 'gui.ai.providers.agent_load_failed',
      'gui.ai.providers.agent_none', 'gui.ai.providers.agent_missing', 'settings.ai.field.target_agent_id',
      'settings.ai.reason.required_for_remote_cli', 'settings.ai.reason.invalid_target_agent', 'settings.ai.reason.target_agent_unavailable',
    ]) expect(i18n.global.te(key, locale), `${locale} ${key}`).toBe(true)
  })
})

const ownerBtn = (label: string) => Array.from(document.querySelectorAll<HTMLButtonElement>('.segmented button')).find((b) => b.textContent!.includes(label))!

async function openNewRemote() {
  const { wrapper } = await mountApp(AiProviderEditDialog, {
    props: { open: true, provider: null, owner: 'system', ownerChoices: ['system', 'user'] },
  })
  await settle()
  setMode('remote_cli')
  const name = document.querySelector('#provider-name') as HTMLInputElement
  name.value = 'N'
  name.dispatchEvent(new Event('input'))
  await settle()
  return wrapper
}

describe('owner switch on a new remote CLI', () => {
  it('clears the pick and list at once and blocks save until the new owner list arrives', async () => {
    const mine = apiFake.hold()
    apiFake.on('GET /api/v1/system/agents', apiFake.ok({ agents: [agent('sys')] }))
    apiFake.on('GET /api/v1/me/agents', mine.reply)
    const w = await openNewRemote()
    pickAgent('sys')
    await settle()
    expect(save().disabled).toBe(false)
    ownerBtn(i18n.global.t('gui.ai.owned.owner_user')).click()
    await settle()
    expect(cells()).toHaveLength(0)
    expect(save().disabled).toBe(true)
    save().click()
    expect(w.emitted('save')).toBeUndefined()
    mine.release(apiFake.ok({ agents: [agent('me')] }))
    await settle()
    expect(cells().map((c) => c.textContent)).toEqual([expect.stringContaining('Agent me')])
    expect(agentSelect().value).toBe('')
    expect(save().disabled).toBe(true)
    pickAgent('me')
    await settle()
    save().click()
    expect(w.emitted('save')![0][0]).toMatchObject({ target_agent_id: 'me' })
    expect(w.emitted('save')![0][1]).toBe('user')
  })

  it('keeps nothing selected and blocks save when the new owner list fails', async () => {
    apiFake.on('GET /api/v1/system/agents', apiFake.ok({ agents: [agent('sys')] }))
    apiFake.on('GET /api/v1/me/agents', serverError())
    const w = await openNewRemote()
    pickAgent('sys')
    await settle()
    ownerBtn(i18n.global.t('gui.ai.owned.owner_user')).click()
    await settle()
    expect(cells()).toHaveLength(0)
    expect(document.body.textContent).toContain(i18n.global.t('gui.ai.providers.agent_load_failed'))
    expect(save().disabled).toBe(true)
    save().click()
    expect(w.emitted('save')).toBeUndefined()
  })

  it('ignores a late response of the previous owner', async () => {
    const sys = apiFake.hold()
    apiFake.on('GET /api/v1/system/agents', sys.reply)
    apiFake.on('GET /api/v1/me/agents', apiFake.ok({ agents: [agent('me')] }))
    await openNewRemote()
    ownerBtn(i18n.global.t('gui.ai.owned.owner_user')).click()
    await settle()
    sys.release(apiFake.ok({ agents: [agent('sys')] }))
    await settle()
    expect(cells().map((c) => c.textContent)).toEqual([expect.stringContaining('Agent me')])
  })
})

describe('final save request goes through panel and API', () => {
  const remoteItem: ProviderItem = {
    id: 'r1', name: 'R', exec_type: 'cli', exec_location: 'remote', kind: 'custom', enabled: true,
    cli_command: 'fake-cli', target_agent_id: 'a',
  }
  // Stateful fake server: a re-read returns what the last PUT stored.
  async function panelWith(item: ProviderItem) {
    setCurrentUserWithCaps(ADMIN)
    let stored: ProviderItem[] = [item]
    apiFake.on('GET /api/v1/system/ai-settings', () => apiFake.ok({ providers: stored, default_provider_id: item.id, updated_at: null }))
    apiFake.on('GET /api/v1/me/ai-providers', apiFake.ok({ providers: [], default_provider_id: null, updated_at: null }))
    apiFake.on('GET /api/v1/me/ai-order', apiFake.ok({ order: [] }))
    apiFake.on('GET /api/v1/system/agents', apiFake.ok({ agents: [agent('a'), agent('b')] }))
    apiFake.on('GET /api/v1/me/agents', apiFake.ok({ agents: [] }))
    const put = apiFake.on('PUT /api/v1/system/ai-settings', (request) => {
      stored = (request.body as { providers: ProviderItem[] }).providers
      return apiFake.ok({ providers: stored, default_provider_id: item.id, updated_at: null })
    })
    await mountApp(AiProvidersPanel)
    await settle()
    return { put }
  }
  const editBtn = () => document.querySelector(`button[aria-label="${i18n.global.t('gui.common.edit')}"]`) as HTMLButtonElement

  it('does not put target_agent_id when a remote CLI is switched to local CLI', async () => {
    const { put } = await panelWith(remoteItem)
    editBtn().click()
    await settle()
    setMode('local_cli')
    await settle()
    save().click()
    await settle()
    expect(put.requests).toHaveLength(1)
    const sent = (put.requests[0]!.body as { providers: ProviderItem[] }).providers[0]!
    expect(sent).toMatchObject({ id: 'r1', exec_location: 'local' })
    expect(sent).not.toHaveProperty('target_agent_id')
  })

  it('keeps the Agent in the request and after re-entry for a saved remote CLI', async () => {
    const { put } = await panelWith(remoteItem)
    editBtn().click()
    await settle()
    pickAgent('b')
    await settle()
    save().click()
    await settle()
    expect((put.requests[0]!.body as { providers: ProviderItem[] }).providers[0]!.target_agent_id).toBe('b')
    editBtn().click()
    await settle()
    expect(agentSelect().value).toBe('b')
  })

  it('strips the field for every local item in the wire list, and keeps it for remote API', () => {
    const wire = toWireProviders([
      { ...remoteItem, exec_location: 'local' }, { ...remoteItem, exec_type: 'api', exec_location: 'local' },
      { ...remoteItem, exec_type: 'api' }, remoteItem,
    ])
    expect(wire.map((p) => 'target_agent_id' in p)).toEqual([false, false, true, true])
  })
})
