import { beforeEach, describe, expect, it } from 'vitest'
import type { VueWrapper } from '@vue/test-utils'
import i18n from '@shared/i18n'
import AiProviderEditDialog from '@/features/ai/providers/AiProviderEditDialog.vue'
import type { SystemAgent } from '@/features/settings/types'
import type { ProviderItem } from '@/features/ai/types'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake } from '@testkit/network/apiFake'
import { serverError } from '@testkit/network/httpErrors'
import { cliPresetAnswers } from '@testkit/seed/features/ai/cliPresetAnswers'
import { fakeClock, type FakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

const CLAUDE = 'claude --model claude-opus-5-5 --effort high --dangerously-skip-permissions -p -'
const CODEX_61 = 'codex --ask-for-approval never --sandbox danger-full-access exec --skip-git-repo-check --json --model gpt-6.1-sol -c model_reasoning_effort=high -'
const GEMINI_45 = 'agy --output-format stream-json --dangerously-skip-permissions --model gemini-3.8-flash-medium --print-timeout 45m'

let clock: FakeClock
let answers: ReturnType<typeof cliPresetAnswers>

const $ = <T extends Element = HTMLElement>(selector: string) => document.querySelector(selector) as T | null
const select = (id: string) => $<HTMLSelectElement>(`#${id}`)!
const options = (id: string) => Array.from(select(id).options).filter((o) => !o.hidden).map((o) => ({ value: o.value, label: o.textContent?.trim(), disabled: o.disabled }))
// Version / Model / Reasoning effort are Combobox inputs: the whole list renders only while the field is open.
async function comboOptions(id: string) {
  select(id).dispatchEvent(new Event('click'))
  await settle()
  const items = Array.from(select(id).closest('.ui-combobox')!.querySelectorAll<HTMLElement>('.ui-combobox-option')).map((o) => ({ value: o.textContent?.trim(), label: o.textContent?.trim() }))
  select(id).dispatchEvent(new Event('blur'))
  await settle()
  return items
}
const field = (id: string) => select(id).closest('.form-group') as HTMLElement
const save = () => $<HTMLButtonElement>('.dialog-actions .ui-btn--primary')!
const nameInput = () => $<HTMLInputElement>('#provider-name')!
const command = () => $<HTMLTextAreaElement>('#provider-command')
const preview = () => $('.command-preview')
const link = (text: string) => Array.from(document.querySelectorAll<HTMLButtonElement>('.link-btn')).find((b) => b.textContent?.trim() === text)

async function choose(id: string, value: string) {
  select(id).value = value
  const input = select(id).tagName === 'INPUT'
  select(id).dispatchEvent(new Event(input ? 'input' : 'change'))
  if (input) await clock.advance(350)
  await settle()
}
async function open(provider: ProviderItem | null, props: Record<string, unknown> = {}) {
  const { wrapper } = await mountApp(AiProviderEditDialog, { props: { open: true, provider, ...props } })
  await settle()
  return wrapper
}
const saved = (w: VueWrapper) => {
  const calls = (w.emitted('save') ?? []) as [ProviderItem][]
  return calls[calls.length - 1]?.[0]
}

beforeEach(() => {
  clock = fakeClock()
  answers = cliPresetAnswers()
  apiFake.on('GET /api/v1/me/agents', apiFake.ok({ agents: [] }))
})

describe('connection editor layout', () => {
  it('orders the body Name → Execution method → Model configuration → Command and groups the four model fields in one card', async () => {
    await open(null)
    const group = $('.model-group')!
    expect(group.querySelector('.group-title')!.textContent?.trim()).toBe('모델 구성')
    for (const id of ['provider-kind', 'provider-version', 'provider-model-name', 'provider-effort']) {
      expect(group.contains(select(id)), id).toBe(true)
    }
    // Kind on its own line, Version / Model / Reasoning effort together on the next one.
    expect(field('provider-kind').closest('.model-row')).toBeNull()
    const row = field('provider-version').closest('.model-row')!
    expect(['provider-version', 'provider-model-name', 'provider-effort'].every((id) => row.contains(select(id)))).toBe(true)
    const order = [nameInput(), select('provider-exec'), group, preview()!]
    for (let i = 1; i < order.length; i++) {
      expect(order[i - 1].compareDocumentPosition(order[i]) & Node.DOCUMENT_POSITION_FOLLOWING, String(i)).toBeTruthy()
    }
    expect(document.querySelectorAll('.switch-label, .switch-cell')).toHaveLength(0)
  })

  it('puts Enabled status in the title row with a Enabled / Disabled label and saves it', async () => {
    const w = await open(null)
    const toggle = $<HTMLButtonElement>('.dialog-header .ui-toggle')!
    // The switch is now the first focusable, but opening still starts on the name.
    expect(document.activeElement).toBe(nameInput())
    expect(toggle.getAttribute('aria-label')).toBe('사용 여부')
    expect($('.header-switch-state')!.textContent?.trim()).toBe('사용')
    toggle.click()
    await settle()
    expect($('.header-switch-state')!.textContent?.trim()).toBe('사용 안 함')
    expect(document.querySelectorAll('.dialog-form .ui-toggle')).toHaveLength(0)
    save().click()
    expect(saved(w)!.enabled).toBe(false)
  })

  it('gives Execution method the full row for local CLI and shares it with the target Agent for remote CLI', async () => {
    await open(null)
    expect(field('provider-exec').classList.contains('span-all')).toBe(true)
    await choose('provider-exec', 'remote_cli')
    expect(field('provider-exec').classList.contains('span-all')).toBe(false)
  })

  it('lists the execution modes by name only, CLI first, with local and remote API pickable', async () => {
    await open(null)
    expect(options('provider-exec')).toEqual([
      { value: 'local_cli', label: '로컬 CLI', disabled: false },
      { value: 'remote_cli', label: '원격 CLI', disabled: false },
      { value: 'local_api', label: '로컬 API', disabled: false },
      { value: 'remote_api', label: '원격 API', disabled: false },
    ])
  })

  it('hides the agent cell for local CLI and shows it for remote CLI', async () => {
    await open(null)
    expect(field('provider-agent').classList.contains('ghost')).toBe(true)
    await choose('provider-exec', 'remote_cli')
    expect(field('provider-agent').classList.contains('ghost')).toBe(false)
  })

  it('takes kinds and their lists from the server catalog', async () => {
    await open(null)
    expect(answers.catalog.requests.length).toBeGreaterThan(0)
    expect(options('provider-kind').map((o) => o.label)).toEqual(['Claude', 'Codex', 'Gemini', '사용자 정의'])
    await choose('provider-kind', 'codex')
    expect((await comboOptions('provider-version')).map((o) => o.value)).toEqual(['6.2', '6.1'])
    expect((await comboOptions('provider-model-name')).map((o) => o.label)).toEqual(['luna', 'terra', 'sol', 'astra'])
    expect((await comboOptions('provider-effort')).map((o) => o.value)).toEqual(['low', 'medium', 'high', 'xhigh'])
  })

  it('has no description text, placeholder or auto/manual mark next to the name', async () => {
    await open(null)
    expect(document.querySelectorAll('.dialog-form [placeholder]:not([placeholder=""])')).toHaveLength(0)
    expect(nameInput().closest('.form-group')!.querySelector('.command-chip')).toBeNull()
    // The only line is the mode note under Execution mode, not the name.
    expect(document.querySelector('.dialog-form small:not(.mode-note)')).toBeNull()
    expect(nameInput().closest('.form-group')!.querySelector('small')).toBeNull()
  })
})

describe('opening a saved connection', () => {
  const saved0 = (over: Partial<ProviderItem>): ProviderItem => ({
    id: 'p1', name: 'Codex GPT-6.1 Sol', exec_type: 'cli', exec_location: 'local', kind: 'codex', enabled: true, cli_command: CODEX_61, ...over,
  })

  it('opens a composed command as its combo values and keeps it unchanged on save', async () => {
    const w = await open(saved0({}))
    expect(answers.parse.requests[0]?.body).toEqual({ cli_command: CODEX_61, kind: 'codex' })
    expect(select('provider-kind').value).toBe('codex')
    expect(select('provider-version').value).toBe('6.1')
    expect(select('provider-model-name').value).toBe('sol')
    expect(select('provider-effort').value).toBe('high')
    expect(command()).toBeNull()
    expect(preview()!.textContent?.trim()).toBe(CODEX_61)
    save().click()
    expect(saved(w)).toMatchObject({ kind: 'codex', name: 'Codex GPT-6.1 Sol', cli_command: CODEX_61 })
  })

  it('keeps a name with something added and offers the auto name', async () => {
    const w = await open(saved0({ name: 'Codex GPT-6.1 Sol (AG)' }))
    expect(nameInput().value).toBe('Codex GPT-6.1 Sol (AG)')
    expect(link('자동 이름으로')).toBeDefined()
    await choose('provider-effort', 'xhigh')
    expect(nameInput().value).toBe('Codex GPT-6.1 Sol (AG)')
    save().click()
    expect(saved(w)!.cli_command).toContain('model_reasoning_effort=xhigh')
  })

  it.each([
    ['copilot', 'copilot', 'copilot --allow-all-tools --model gpt-6.1 -p -'],
    ['custom', 'custom', 'my-cli --flag'],
    ['hand-edited claude', 'claude', `${CLAUDE} --verbose`],
  ])('opens %s as Custom and saves kind and command as they were', async (_label, kind, cli) => {
    const w = await open(saved0({ name: 'Mine', kind, cli_command: cli }))
    expect(select('provider-kind').value).toBe('custom')
    expect(command()!.value).toBe(cli)
    expect(preview()!.textContent?.trim()).toBe(cli)
    expect($('.command-edit-btn')).toBeNull()
    save().click()
    expect(saved(w)).toMatchObject({ kind, name: 'Mine', cli_command: cli })
  })

  it('carries a saved Gemini timeout into a recomposed command', async () => {
    const w = await open(saved0({ name: 'Gemini 3.8 Flash', kind: 'gemini', cli_command: GEMINI_45 }))
    expect(select('provider-kind').value).toBe('gemini')
    await choose('provider-model-name', 'pro')
    save().click()
    expect(saved(w)).toMatchObject({
      name: 'Gemini 3.8 Pro',
      cli_command: 'agy --output-format stream-json --dangerously-skip-permissions --model gemini-3.8-pro-medium --print-timeout 45m',
    })
    expect(saved(w)!.cli_command).toContain('--print-timeout 45m')
  })

  it('falls back to Custom when the catalog cannot be loaded, and still saves the command as it was', async () => {
    apiFake.on('GET /api/v1/ai-settings/cli-model-catalog', serverError())
    const w = await open(saved0({}))
    expect(select('provider-kind').value).toBe('custom')
    expect(document.body.textContent).toContain('목록 불러오기 실패')
    save().click()
    expect(saved(w)).toMatchObject({ kind: 'codex', cli_command: CODEX_61 })
  })
})

describe('target Agent combo', () => {
  const agent = (id: string, online: boolean): SystemAgent => ({
    agent_id: id, name: id, enabled: true, location: 'remote', registration_status: 'registered', credential_status: 'active',
    enrollment_status: 'none', protocol_compatibility: 'compatible', online_status: online ? 'online' : 'offline',
    effective_capabilities: { ai_cli: true, ai_api: false, storage: false },
  } as SystemAgent)

  it('shows Agent names with the state as a dot and offline ones cannot be picked', async () => {
    const list = [agent('agent-249', true), agent('my-agent', false)]
    apiFake.on('GET /api/v1/me/agents', apiFake.ok({ agents: list }))
    apiFake.on('GET /api/v1/system/agents', apiFake.ok({ agents: list }))
    await open(null)
    await choose('provider-exec', 'remote_cli')
    expect(options('provider-agent').filter((o) => o.value)).toEqual([
      { value: 'agent-249', label: '● agent-249', disabled: false },
      { value: 'my-agent', label: '○ my-agent', disabled: true },
    ])
  })
})

describe('i18n', () => {
  const added = ['field_executable', 'field_command', 'field_version', 'field_model', 'field_effort', 'name_auto_reset',
    'command_reset', 'command_auto', 'command_edited', 'command_custom', 'catalog_load_failed', 'compose_failed', 'executable_invalid',
    'group_model', 'command_preview', 'command_edit', 'command_edit_close']
  const removed = ['gui.ai.providers.placeholder_name', 'gui.ai.providers.placeholder_cli_command', 'gui.ai.providers.agent_loading',
    'gui.ai.providers.agent_reason_disabled', 'gui.ai.providers.agent_reason_revoked', 'gui.ai.providers.agent_reason_no_cli',
    'gui.ai.providers.placeholder_api_key', 'gui.ai.providers.placeholder_keep_key', 'gui.ai.providers.api_key_needed_hint',
    'gui.ai.modes.local_hint', 'gui.ai.modes.remote_hint', 'gui.ai.modes.unsupported']
  it.each(['ko', 'en', 'ja'])('has the new %s texts and no longer the unused ones', (locale) => {
    for (const key of added) expect(i18n.global.te(`gui.ai.providers.${key}`, locale), `${locale} ${key}`).toBe(true)
    for (const key of removed) expect(i18n.global.te(key, locale), `${locale} ${key}`).toBe(false)
  })
})
