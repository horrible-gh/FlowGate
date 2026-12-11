import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import AiProviderEditDialog from '@/features/ai/providers/AiProviderEditDialog.vue'
import { validateProvider } from '@/features/ai/providers/providerValidation'
import type { ProviderItem } from '@/features/ai/types'
import { cliPresetAnswers } from '@testkit/seed/features/ai/cliPresetAnswers'
import { serveSeededUserRefresh, setCurrentUserWithCaps } from '@testkit/seed/shared/permissions/capabilities'
import { mountApp } from '@testkit/mount/mountApp'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'

const cli = (id: string): ProviderItem => ({ id, name: id, exec_type: 'cli', kind: 'custom', enabled: true, cli_command: 'fake-cli' })
const apiItem: ProviderItem = { id: 'api', name: 'API', exec_type: 'api', kind: 'custom', enabled: true, api_model: 'fake-model', api_base_url: 'https://fake.test/v1', api_key_set: true }

function input(selector: string, value: string) {
  const el = document.querySelector(selector) as HTMLInputElement
  el.value = value
  el.dispatchEvent(new Event('input'))
}
const saveButton = () => document.querySelector('.dialog-actions .ui-btn--primary') as HTMLButtonElement

async function dialog(provider: ProviderItem | null = apiItem) {
  const { wrapper } = await mountApp(AiProviderEditDialog, { props: { open: true, provider } })
  return wrapper
}

beforeEach(() => {
  serveSeededUserRefresh()
  setCurrentUserWithCaps({ username: 'admin', email: null, isAdmin: true })
  cliPresetAnswers()
})
afterEach(() => {
  setCurrentUserWithCaps(null)
})

describe('provider field rules', () => {
  it.each([
    ['empty CLI command', 'cli_command', '', 'required_for_cli'],
    ['over-long CLI command', 'cli_command', 'x'.repeat(4001), 'too_long'],
    ['over-long name', 'name', 'x'.repeat(101), 'too_long'],
  ])('rejects an %s', (_label, field, value, reason) => {
    expect(validateProvider({ ...cli('cli'), [field]: value })).toContainEqual({ field, reason })
  })
  it.each([
    ['empty API model', 'api_model', ' ', 'required_for_api'],
    ['over-long API model', 'api_model', 'x'.repeat(201), 'too_long'],
    ['over-long API base URL', 'api_base_url', 'x'.repeat(501), 'too_long'],
    ['over-long API key', 'api_key', 'x'.repeat(1001), 'too_long'],
  ])('rejects a malformed %s', (_label, field, value, reason) => {
    expect(validateProvider({ ...apiItem, [field]: value })).toContainEqual({ field, reason })
  })
  it('accepts exact field lengths and counts Unicode like the server', () => {
    expect(validateProvider({ ...cli('cli'), name: '😀'.repeat(100), cli_command: 'x'.repeat(4000) })).toEqual([])
    expect(validateProvider({ ...apiItem, api_model: 'x'.repeat(200), api_base_url: 'https://h.test/' + 'x'.repeat(485), api_key: 'x'.repeat(1000) })).toEqual([])
  })
  it('prevents an empty command/model from emitting a save and enables valid input', async () => {
    const w = await dialog(null)
    // Wait until the first kind's command is composed, so the kind change starts from a settled form.
    await waitUntil(() => (document.querySelector('.command-preview')?.textContent ?? '').includes('--model'))
    // Custom starts with the command typed by hand (the other kinds compose it).
    const kind = document.querySelector('#provider-kind') as HTMLSelectElement
    kind.value = 'custom'
    kind.dispatchEvent(new Event('change'))
    await settle()
    input('#provider-command', '')
    input('#provider-name', 'CLI')
    await settle()
    expect(saveButton().disabled).toBe(true)
    input('#provider-command', 'fake-cli')
    await settle()
    expect(saveButton().disabled).toBe(false)
    saveButton().click()
    await settle()
    expect(w.emitted('save')?.[0][0]).toMatchObject({ cli_command: 'fake-cli' })
    await w.setProps({ provider: { ...apiItem, api_model: '' } })
    expect(saveButton().disabled).toBe(true)
    expect(document.querySelector('.dialog-form')?.textContent).toContain('모델')
    input('#provider-model', 'fake-model')
    await settle()
    expect(saveButton().disabled).toBe(false)
  })
})

describe('provider API key intent', () => {
  it('emits null to keep, new text to replace, and empty text only for explicit clear', async () => {
    const w = await dialog()
    saveButton().click()
    await settle()
    expect(w.emitted('save')?.[0][0]).toMatchObject({ api_key: null })
    input('#provider-api-key', 'fake-replacement')
    await settle()
    saveButton().click()
    await settle()
    expect(w.emitted('save')?.[1][0]).toMatchObject({ api_key: 'fake-replacement' })
    const clear = document.querySelector('.dialog-form input[type=checkbox]') as HTMLInputElement
    clear.click()
    await settle()
    expect((document.querySelector('#provider-api-key') as HTMLInputElement).disabled).toBe(true)
    saveButton().click()
    await settle()
    expect(w.emitted('save')?.[2][0]).toMatchObject({ api_key: '' })
    await w.setProps({ open: false })
    await w.setProps({ open: true })
    expect((document.querySelector('.dialog-form input[type=checkbox]') as HTMLInputElement).checked).toBe(false)
    saveButton().click()
    await settle()
    expect(w.emitted('save')?.[3][0]).toMatchObject({ api_key: null })
  })
})
