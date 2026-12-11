import { beforeEach, describe, expect, it } from 'vitest'
import type { VueWrapper } from '@vue/test-utils'
import i18n from '@shared/i18n'
import AiProviderEditDialog from '@/features/ai/providers/AiProviderEditDialog.vue'
import { GEMINI_BASE_URL } from '@/features/ai/providers/apiPresets'
import type { ProviderItem } from '@/features/ai/types'
import { mountApp } from '@testkit/mount/mountApp'
import { cliPresetAnswers } from '@testkit/seed/features/ai/cliPresetAnswers'
import { settle } from '@testkit/time/settle'

// The API connection window: Claude / GPT / Gemini / manual input (OpenAI-compatible).

const $ = <T extends Element = HTMLElement>(selector: string) => document.querySelector(selector) as T | null
const value = (id: string) => $<HTMLInputElement>(`#${id}`)!.value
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
async function open(provider: ProviderItem | null) {
  const { wrapper } = await mountApp(AiProviderEditDialog, {
    props: { open: true, provider, owner: 'system', ownerChoices: ['system'] },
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

describe('API window', () => {
  it('fills Claude by default, then each service, and saves the stored fields', async () => {
    const w = await open(null)
    await choose('provider-exec', 'local_api')
    expect(value('provider-api-service')).toBe('claude')
    expect(value('provider-base-url')).toBe('https://api.anthropic.com')
    expect(value('provider-model')).toBe('claude-sonnet-5-5')
    expect(value('provider-name')).toBe('Claude API')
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

  it('custom (Manual entry) starts blank, requires URL and model, and rejects a malformed URL', async () => {
    const w = await open(null)
    await choose('provider-exec', 'local_api')
    await type('provider-api-key', 'any')
    await choose('provider-api-service', 'custom')
    expect([value('provider-base-url'), value('provider-model')]).toEqual(['', ''])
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

  it('the Claude API connection shows its base URL placeholder and no extra guidance', async () => {
    await open(null)
    await choose('provider-exec', 'local_api')
    expect(value('provider-api-service')).toBe('claude')
    expect($<HTMLInputElement>('#provider-base-url')!.placeholder).toBe('https://api.anthropic.com')
    expect(document.body.textContent).not.toContain('/v1을 붙이지 마세요')
    expect(document.body.textContent).not.toContain('셸 명령을 실행하지 못합니다')
  })

  it('manual API entry shows the bare https:// placeholder and no extra guidance', async () => {
    await open(null)
    await choose('provider-exec', 'local_api')
    await type('provider-api-key', 'any')
    await choose('provider-api-service', 'custom')
    expect(value('provider-api-service')).toBe('custom')
    expect($<HTMLInputElement>('#provider-base-url')!.placeholder).toBe('https://')
    expect(document.body.textContent).not.toContain('/chat/completions 앞까지')
    expect(document.body.textContent).not.toContain('아무 값이나')
  })

  it('never overwrites a typed model or URL when the service changes', async () => {
    await open(null)
    await choose('provider-exec', 'local_api')
    await type('provider-model', 'my-model')
    await type('provider-base-url', 'https://proxy.test')
    await choose('provider-api-service', 'openai')
    expect([value('provider-base-url'), value('provider-model')]).toEqual(['https://proxy.test', 'my-model'])
  })

  it('switching from Gemini to Manual entry replaces the auto name, but never a typed one', async () => {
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
    await type('provider-api-key', 'secret')
    expect(label()).not.toContain('API 키 설정 필요')
  })

  it('opens a saved Gemini row as Gemini and keeps its key', async () => {
    const w = await open({
      id: 'g', name: 'Mine', exec_type: 'api', exec_location: 'local', kind: 'custom', enabled: true,
      api_model: 'gemini-2.5-pro', api_base_url: GEMINI_BASE_URL, api_key_set: true,
    })
    expect(value('provider-api-service')).toBe('gemini')
    expect(value('provider-name')).toBe('Mine')
    save().click()
    // Nothing typed into the key field: the stored key stays on the server, so the saved key is empty.
    expect(saved(w)).toMatchObject({ name: 'Mine', kind: 'custom', api_key: null })
  })
})

describe('i18n', () => {
  const keys = ['gui.ai.providers.field_api_service', 'gui.ai.providers.api_service_custom',
    'gui.ai.evaluation.reason.auth_failed', 'gui.ai.evaluation.reason.endpoint_not_found', 'gui.ai.evaluation.reason.model_not_found',
    'gui.ai.evaluation.reason.rate_limited', 'settings.ai.reason.invalid_url', 'settings.ai.reason.required_for_custom']
  it.each(['ko', 'en', 'ja'])('has the API connection %s texts', (locale) => {
    for (const key of keys) expect(i18n.global.te(key, locale), `${locale} ${key}`).toBe(true)
  })
})
