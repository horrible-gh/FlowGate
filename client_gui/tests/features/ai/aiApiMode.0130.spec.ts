import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '@shared/i18n'
import { registerAppMessages } from '@/app/i18n'
import AiProviderEditDialog from '@/features/ai/providers/AiProviderEditDialog.vue'
import { detectApiService, GEMINI_BASE_URL, isValidApiBaseUrl } from '@/features/ai/providers/apiPresets'
import { isModePickable, isModeSupported } from '@/features/ai/providers/providerDisplay'
import { validateProvider } from '@/features/ai/providers/providerValidation'
import type { ProviderItem } from '@/features/ai/types'
import { mockCliCatalog } from './cliCatalogMock'

// flowgate.v02test.0130 F130: API mode — Claude / GPT / Gemini / 직접 입력 (OpenAI-compatible).

registerAppMessages(i18n)
const wrappers: VueWrapper[] = []
const $ = <T extends Element = HTMLElement>(selector: string) => document.querySelector(selector) as T | null
const value = (id: string) => $<HTMLInputElement>(`#${id}`)!.value
const save = () => $<HTMLButtonElement>('.dialog-actions .ui-btn--primary')!
const execOption = (v: string) => Array.from($<HTMLSelectElement>('#provider-exec')!.options).find((o) => o.value === v)!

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
async function open(provider: ProviderItem | null, props: Record<string, unknown> = {}) {
  const w = mount(AiProviderEditDialog, {
    props: { open: true, provider, owner: 'system', ownerChoices: ['system'], ...props },
    global: { plugins: [i18n] }, attachTo: document.body,
  })
  wrappers.push(w)
  await flushPromises()
  return w
}
const saved = (w: VueWrapper) => {
  const calls = (w.emitted('save') ?? []) as [ProviderItem][]
  return calls[calls.length - 1]?.[0]
}

beforeEach(() => {
  vi.restoreAllMocks()
  i18n.global.locale.value = 'ko'
  mockCliCatalog()
})
afterEach(() => {
  wrappers.splice(0).forEach((w) => w.unmount())
  document.body.innerHTML = ''
})

describe('API base URL rule (same as the server)', () => {
  it.each(['https://api.anthropic.com', 'https://api.openai.com/v1', GEMINI_BASE_URL, 'http://127.0.0.1:11434/v1', 'http://[::1]:8000/v1'])(
    'accepts %s', (url) => expect(isValidApiBaseUrl(url)).toBe(true))
  it.each(['', 'api.openai.com/v1', 'ftp://x.test', 'https://', 'http://exa mple.test', 'https://u:p@x.test', 'https://x.test/v1?a=1', 'https://x.test#f', 'https://x.test:99999'])(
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

  it('enables 로컬 API and 원격 API in the window for a system AI', async () => {
    await open(null)
    expect(execOption('local_api').disabled).toBe(false)
    expect(execOption('remote_api').disabled).toBe(false)
  })

  it('lets my AI pick local API, says the server calls it, and warns that my local CLI never runs', async () => {
    const w = await open(null, { owner: 'user', ownerChoices: ['user'] })
    expect(execOption('local_api').disabled).toBe(false)
    expect(execOption('remote_api').disabled).toBe(false)
    expect(document.body.textContent).toContain('카드·대화의 AI 목록에 나오지 않습니다')
    await choose('provider-exec', 'local_api')
    expect(document.body.textContent).toContain('FlowGate 서버가 보냅니다')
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

describe('API window', () => {
  it('fills Claude by default, then each service, and saves the stored fields', async () => {
    const w = await open(null)
    await choose('provider-exec', 'local_api')
    expect(value('provider-api-service')).toBe('claude')
    expect(value('provider-base-url')).toBe('https://api.anthropic.com')
    expect(value('provider-model')).toBe('claude-sonnet-5-5')
    expect(value('provider-name')).toBe('Claude API')
    expect(document.body.textContent).toContain('/v1을 붙이지 마세요')
    expect(document.body.textContent).toContain('셸 명령을 실행하지 못합니다')
    expect(save().disabled).toBe(true) // no key yet
    await type('provider-api-key', 'fake-key')
    expect(save().disabled).toBe(false)

    await choose('provider-api-service', 'openai')
    expect([value('provider-base-url'), value('provider-model'), value('provider-name')])
      .toEqual(['https://api.openai.com/v1', 'gpt-5', 'GPT API'])

    await choose('provider-api-service', 'gemini')
    expect([value('provider-base-url'), value('provider-model')]).toEqual([GEMINI_BASE_URL, ''])
    expect(save().disabled).toBe(true) // Gemini model is typed by hand
    await type('provider-model', 'gemini-2.5-flash')
    save().click()
    expect(saved(w)).toMatchObject({
      exec_type: 'api', exec_location: 'local', kind: 'custom', name: 'Gemini API',
      api_base_url: GEMINI_BASE_URL, api_model: 'gemini-2.5-flash', api_key: 'fake-key', cli_command: null,
    })
  })

  it('custom (직접 입력) starts blank, requires URL and model, and rejects a malformed URL', async () => {
    const w = await open(null)
    await choose('provider-exec', 'local_api')
    await type('provider-api-key', 'any')
    await choose('provider-api-service', 'custom')
    expect([value('provider-base-url'), value('provider-model')]).toEqual(['', ''])
    expect(document.body.textContent).toContain('/chat/completions 앞까지')
    expect(document.body.textContent).toContain('아무 값이나')
    await type('provider-model', 'llama3')
    expect(save().disabled).toBe(true)
    await type('provider-base-url', 'localhost:11434/v1')
    expect(save().disabled).toBe(true)
    expect(document.body.textContent).toContain('http:// 또는 https://')
    await type('provider-base-url', 'http://localhost:11434/v1/')
    expect(save().disabled).toBe(false)
    save().click()
    expect(saved(w)).toMatchObject({ kind: 'custom', api_base_url: 'http://localhost:11434/v1/', api_model: 'llama3' })
  })

  it('never overwrites a typed model or URL when the service changes', async () => {
    await open(null)
    await choose('provider-exec', 'local_api')
    await type('provider-model', 'my-model')
    await type('provider-base-url', 'https://proxy.test')
    await choose('provider-api-service', 'openai')
    expect([value('provider-base-url'), value('provider-model')]).toEqual(['https://proxy.test', 'my-model'])
  })

  it('switching from Gemini to 직접 입력 replaces the auto name, but never a typed one', async () => {
    await open(null)
    await choose('provider-exec', 'local_api')
    await choose('provider-api-service', 'gemini')
    expect(value('provider-name')).toBe('Gemini API')
    await choose('provider-api-service', 'custom')
    expect(value('provider-name')).toBe('Custom API')
    await type('provider-name', 'DeepInfra')
    await choose('provider-api-service', 'gemini')
    expect(value('provider-name')).toBe('DeepInfra')
  })

  it('does not show required errors for API fields nobody has edited yet', async () => {
    await open(null)
    await choose('provider-exec', 'local_api')
    await choose('provider-api-service', 'custom')
    expect($('.form-error')).toBeNull()
    expect(save().disabled).toBe(true) // still blocked until filled
    await type('provider-model', 'x')
    await type('provider-model', '')
    expect($('.form-error')?.textContent).toContain(i18n.global.t('settings.ai.field.api_model'))
    expect($('.form-error')?.textContent).not.toContain(i18n.global.t('settings.ai.field.api_key'))
  })

  it('drops the "key needed" hint once a key is typed into a new connection', async () => {
    await open(null)
    await choose('provider-exec', 'local_api')
    const label = () => $('label[for="provider-api-key"]')!.textContent ?? ''
    expect(label()).toContain('API 키 설정 필요')
    await type('provider-api-key', 'secret')
    expect(label()).not.toContain('API 키 설정 필요')
  })

  it('opens a saved Gemini row as Gemini and keeps its key', async () => {
    const w = await open({ id: 'g', name: 'Mine', exec_type: 'api', exec_location: 'local', kind: 'custom', enabled: true,
      api_model: 'gemini-2.5-pro', api_base_url: GEMINI_BASE_URL, api_key_set: true })
    expect(value('provider-api-service')).toBe('gemini')
    expect(value('provider-name')).toBe('Mine')
    save().click()
    expect(saved(w)).toMatchObject({ name: 'Mine', kind: 'custom', api_key: null })
  })
})

describe('i18n', () => {
  const keys = ['gui.ai.providers.field_api_service', 'gui.ai.providers.api_service_custom', 'gui.ai.providers.api_base_url_hint_anthropic',
    'gui.ai.providers.api_base_url_hint_openai', 'gui.ai.providers.api_key_hint_custom', 'gui.ai.providers.api_shell_notice',
    'gui.ai.evaluation.reason.auth_failed', 'gui.ai.evaluation.reason.endpoint_not_found', 'gui.ai.evaluation.reason.model_not_found',
    'gui.ai.evaluation.reason.rate_limited', 'settings.ai.reason.invalid_url', 'settings.ai.reason.required_for_custom']
  it.each(['ko', 'en', 'ja'])('has the F130 %s texts', (locale) => {
    for (const key of keys) expect(i18n.global.te(key, locale), `${locale} ${key}`).toBe(true)
  })
})
