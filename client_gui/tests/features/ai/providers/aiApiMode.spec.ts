import { beforeEach, describe, expect, it } from 'vitest'
import type { VueWrapper } from '@vue/test-utils'
import AiProviderEditDialog from '@/features/ai/providers/AiProviderEditDialog.vue'
import { detectApiService, GEMINI_BASE_URL, isValidApiBaseUrl } from '@/features/ai/providers/apiPresets'
import { isModePickable, isModeSupported } from '@/features/ai/providers/providerDisplay'
import { validateProvider } from '@/features/ai/providers/providerValidation'
import type { ProviderItem } from '@/features/ai/types'
import { mountApp } from '@testkit/mount/mountApp'
import { cliPresetAnswers } from '@testkit/seed/features/ai/cliPresetAnswers'
import { settle } from '@testkit/time/settle'

// The API connection mode: Claude / GPT / Gemini / manual input (OpenAI-compatible).

const $ = <T extends Element = HTMLElement>(selector: string) => document.querySelector(selector) as T | null
const save = () => $<HTMLButtonElement>('.dialog-actions .ui-btn--primary')!
const execOption = (v: string) => Array.from($<HTMLSelectElement>('#provider-exec')!.options).find((o) => o.value === v)!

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
async function open(provider: ProviderItem | null, props: Record<string, unknown> = {}) {
  const { wrapper } = await mountApp(AiProviderEditDialog, {
    props: { open: true, provider, owner: 'system', ownerChoices: ['system'], ...props },
  })
  await settle()
  return wrapper
}
const saved = (w: VueWrapper) => {
  const calls = (w.emitted('save') ?? []) as [ProviderItem][]
  return calls[calls.length - 1]?.[0]
}

beforeEach(() => {
  cliPresetAnswers()
})

describe('API base URL rule (same as the server)', () => {
  it.each(['https://api.anthropic.com', 'https://api.openai.com/v1', GEMINI_BASE_URL, 'http://127.0.0.1:11434/v1', 'http://[::1]:8000/v1'])(
    'accepts %s', (url) => expect(isValidApiBaseUrl(url)).toBe(true))
  it.each(['', 'api.openai.com/v1', 'ftp://x.test', 'https://', 'http://exa mple.test', 'https://user:fake-pw@x.test', 'https://x.test/v1?a=1', 'https://x.test#f', 'https://x.test:99999'])(
    'rejects %s', (url) => expect(isValidApiBaseUrl(url)).toBe(false))
})

describe('API service detection', () => {
  it('opens a saved row as the service it was filled from', () => {
    expect(detectApiService('claude', 'https://proxy.test')).toBe('claude')
    expect(detectApiService('openai', null)).toBe('openai')
    expect(detectApiService('custom', GEMINI_BASE_URL + '/')).toBe('gemini')
    expect(detectApiService('custom', 'https://openrouter.ai/api/v1')).toBe('custom')
  })
})

describe('API validation', () => {
  const api: ProviderItem = { id: 'a', name: 'A', exec_type: 'api', kind: 'custom', enabled: true, api_model: 'm', api_base_url: 'https://x.test/v1', api_key: 'k' }
  it('needs a base URL for custom, a valid URL, and a key for a new connection', () => {
    expect(validateProvider(api)).toEqual([])
    expect(validateProvider({ ...api, api_base_url: ' ' })).toContainEqual({ field: 'api_base_url', reason: 'required_for_custom' })
    expect(validateProvider({ ...api, kind: 'openai', api_base_url: '' })).toEqual([])
    expect(validateProvider({ ...api, api_base_url: 'x.test/v1' })).toContainEqual({ field: 'api_base_url', reason: 'invalid_url' })
    expect(validateProvider({ ...api, api_key: '' })).toContainEqual({ field: 'api_key', reason: 'required_for_api' })
    expect(validateProvider({ ...api, api_key: '', api_key_set: true })).toEqual([])
  })
})

describe('execution modes', () => {
  it('lets a system AI and my AI pick local and remote API', () => {
    expect(isModePickable('local', 'api', 'system')).toBe(true)
    expect(isModePickable('remote', 'api', 'system')).toBe(true)
    expect(isModePickable('local', 'api', 'user')).toBe(true)
    expect(isModePickable('remote', 'api', 'user')).toBe(true)
    expect(isModePickable('remote', 'cli', 'user')).toBe(true)
    expect(isModeSupported({ exec_type: 'api', exec_location: 'local' })).toBe(true)
    expect(isModeSupported({ exec_type: 'api', exec_location: 'remote' })).toBe(true)
  })

  it('enables Local API and Remote API in the window for a system AI', async () => {
    await open(null)
    expect(execOption('local_api').disabled).toBe(false)
    expect(execOption('remote_api').disabled).toBe(false)
  })

  it('lets my AI pick local API, says the server calls it, and warns that my local CLI never runs', async () => {
    const w = await open(null, { owner: 'user', ownerChoices: ['user'] })
    expect(execOption('local_api').disabled).toBe(false)
    expect(execOption('remote_api').disabled).toBe(false)
    await choose('provider-exec', 'local_api')
    expect(document.body.textContent).not.toContain('카드·대화의 AI 목록에 나오지 않습니다')
    await type('provider-api-key', 'fake-key')
    save().click()
    expect(saved(w)).toMatchObject({ exec_type: 'api', exec_location: 'local', kind: 'claude' })
    expect(saved(w)).not.toHaveProperty('target_agent_id')
  })

  it('shows neither note for a system AI', async () => {
    await open(null)
    expect(document.body.textContent).not.toContain('카드·대화의 AI 목록에 나오지 않습니다')
    await choose('provider-exec', 'local_api')
    expect(document.body.textContent).not.toContain('FlowGate 서버가 보냅니다')
  })
})
