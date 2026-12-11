import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import i18n from '@shared/i18n'
import AiProvidersPanel from '@/features/ai/providers/AiProvidersPanel.vue'
import AiProviderEditDialog from '@/features/ai/providers/AiProviderEditDialog.vue'
import type { ProviderItem } from '@/features/ai/types'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import { cliPresetAnswers } from '@testkit/seed/features/ai/cliPresetAnswers'
import { serveSeededUserRefresh, setCurrentUserWithCaps } from '@testkit/seed/shared/permissions/capabilities'
import { settle } from '@testkit/time/settle'

// The AI list: system AI and my AI in one list. The project modes (inherit / custom / disabled) were retired with
// project-owned AI.

const MEMBER = { username: 'member', email: null, isAdmin: false }
const ADMIN = { username: 'admin', email: null, isAdmin: true }

const systemAi: ProviderItem[] = [
  { id: 'sys-1', name: 'Claude Sonnet 5', exec_type: 'cli', kind: 'claude', enabled: true, cli_command: 'claude -p' },
  { id: 'sys-2', name: 'GPT-4o', exec_type: 'api', kind: 'openai', enabled: true, api_key_set: true },
]

const myAi: ProviderItem[] = [
  { id: 'my-1', name: 'My Gemini', exec_type: 'api', kind: 'gemini', enabled: true, api_key_set: false },
  { id: 'my-2', name: 'My Haiku', exec_type: 'cli', kind: 'claude', enabled: true, cli_command: 'claude -p' },
]

const EMPTY_MINE = { providers: [], default_provider_id: null, updated_at: null }

// A non-administrator reads system AI with the visible-list endpoint and my AI with my own list.
function mockLists() {
  const system = apiFake.on('GET /api/v1/system/ai-providers', apiFake.ok({ providers: systemAi, default_provider_id: 'sys-1' }))
  const mine = apiFake.on('GET /api/v1/me/ai-providers', apiFake.ok({ providers: myAi, default_provider_id: null, updated_at: null }))
  return { system, mine }
}

async function mountPanel(locale: 'ko' | 'en' | 'ja' = 'ko') {
  const { wrapper } = await mountApp(AiProvidersPanel, { locale })
  await settle()
  return wrapper
}

const cardNames = (wrapper: Awaited<ReturnType<typeof mountPanel>>) =>
  wrapper.findAll('.provider-card').map((card) => card.find('.name-title-row b').text())

beforeEach(() => {
  serveSeededUserRefresh()
  apiFake.on('GET /api/v1/me/ai-order', apiFake.ok({ order: [] }))
  cliPresetAnswers()
})

describe('AiProvidersPanel', () => {
  beforeEach(() => {
    setCurrentUserWithCaps(MEMBER)
  })

  afterEach(() => {
    setCurrentUserWithCaps(null)
  })

  it('lists system AI first and then my AI in one list', async () => {
    const lists = mockLists()
    const wrapper = await mountPanel()

    expect(cardNames(wrapper)).toEqual(['Claude Sonnet 5', 'GPT-4o', 'My Gemini *', 'My Haiku'])
    expect(wrapper.findAll('.provider-card').map((card) => card.text()).join(' ')).not.toContain('sys-1')
    expect(wrapper.findAll('.provider-card').map((card) => card.text()).join(' ')).not.toContain('my-1')
    const owners = wrapper.findAll('.provider-card .mode-icon.owner').map((icon) => icon.attributes('aria-label'))
    expect(owners).toEqual(['시스템', '시스템', '내 AI', '내 AI'])
    // A non-administrator reads system AI with the system (not admin-only) endpoint.
    expect(lists.system.requests.length).toBeGreaterThan(0)
  })

  // A non-administrator has no owner filter (system AI and my AI in one list); the search stays.
  it('shows a non-administrator no owner filter and filters by search query', async () => {
    mockLists()
    const wrapper = await mountPanel()

    expect(wrapper.find('.segmented').exists()).toBe(false)
    expect(cardNames(wrapper)).toEqual(['Claude Sonnet 5', 'GPT-4o', 'My Gemini *', 'My Haiku'])

    await wrapper.find('.detail-search input').setValue('sonnet')
    expect(cardNames(wrapper)).toEqual(['Claude Sonnet 5'])
    await wrapper.find('.detail-search input').setValue('sys-2')
    expect(cardNames(wrapper)).toEqual(['GPT-4o'])
    expect(wrapper.find('.provider-card').text()).not.toContain('sys-2')
  })

  it('keeps system AI read-only for a non-administrator and saves my AI as a whole list', async () => {
    mockLists()
    const saveMine = apiFake.on('PUT /api/v1/me/ai-providers', apiFake.ok({ ...EMPTY_MINE, providers: myAi }))
    const saveSystem = apiFake.on('PUT /api/v1/system/ai-settings', apiFake.ok({ providers: systemAi, default_provider_id: 'sys-1', updated_at: null }))
    const wrapper = await mountPanel()

    const cards = wrapper.findAll('.provider-card')
    // A system AI it cannot change shows neither the switch nor the lock.
    expect(cards[0].find('.read-only-hint').exists()).toBe(false)
    expect(cards[0].find('.ui-toggle').exists()).toBe(false)
    expect(cards[0].find('.row-actions button').exists()).toBe(false)
    expect(cards[2].find('.read-only-hint').exists()).toBe(false)

    await cards[2].find('.ui-toggle').trigger('click')
    await settle()
    expect(saveMine.requests).toHaveLength(1)
    expect(saveMine.requests[0]!.body).toEqual({ providers: [{ ...myAi[0], enabled: false }, myAi[1]] })
    expect(saveSystem.requests).toHaveLength(0)
  })

  it('reorders any card into my own order from the keyboard and disables reordering while searching', async () => {
    mockLists()
    // System AI and my AI share one order of mine; it is saved as my order, not as either list.
    const saveOrder = apiFake.on('PUT /api/v1/me/ai-order', (request) => apiFake.ok({
      order: (request.body as { order: string[] }).order, system_order_changed: false,
    }))
    const saveMine = apiFake.on('PUT /api/v1/me/ai-providers', apiFake.ok(EMPTY_MINE))
    const saveSystem = apiFake.on('PUT /api/v1/system/ai-settings', apiFake.ok({ providers: systemAi, default_provider_id: 'sys-1', updated_at: null }))
    const wrapper = await mountPanel()

    const grips = wrapper.findAll('button.grip')
    expect(grips).toHaveLength(4)
    // My first AI moves above the last system AI.
    await grips[2]!.trigger('keydown', { key: 'ArrowUp' })
    await settle()
    expect(saveOrder.requests).toHaveLength(1)
    expect(saveOrder.requests[0]!.body).toEqual({ order: ['sys-1', 'my-1', 'sys-2', 'my-2'] })
    expect(cardNames(wrapper)).toEqual(['Claude Sonnet 5', 'My Gemini *', 'GPT-4o', 'My Haiku'])
    expect(saveMine.requests).toHaveLength(0)
    expect(saveSystem.requests).toHaveLength(0)

    await wrapper.find('.detail-search input').setValue('my')
    expect(wrapper.findAll('button.grip')).toHaveLength(0)
    expect(wrapper.findAll('.grip--static').length).toBeGreaterThan(0)
  })

  it('surfaces a missing API key on my AI', async () => {
    mockLists()
    const wrapper = await mountPanel()

    const cards = wrapper.findAll('.provider-card')
    expect(cards[2]!.get('.name-title-row b').text()).toBe('My Gemini *')
    expect(cards[1]!.get('.name-title-row b').text()).toBe('GPT-4o')
  })

  it('lets an administrator change the system default', async () => {
    setCurrentUserWithCaps(ADMIN)
    apiFake.on('GET /api/v1/system/ai-settings', apiFake.ok({ providers: systemAi, default_provider_id: 'sys-1', updated_at: null }))
    apiFake.on('GET /api/v1/me/ai-providers', apiFake.ok(EMPTY_MINE))
    const saveSystem = apiFake.on('PUT /api/v1/system/ai-settings', apiFake.ok({ providers: systemAi, default_provider_id: 'sys-2', updated_at: null }))
    const wrapper = await mountPanel()

    const star = wrapper.findAll('.provider-card')[1]!.find('button[aria-label="시스템 기본으로 지정"]')
    expect(star.exists()).toBe(true)
    await star.trigger('click')
    await settle()
    expect(saveSystem.requests).toHaveLength(1)
    expect(saveSystem.requests[0]!.body).toEqual({ providers: systemAi, default_provider_id: 'sys-2' })
  })

  it('validates a new AI name against the selected owner after an administrator switches scopes', async () => {
    setCurrentUserWithCaps(ADMIN)
    apiFake.on('GET /api/v1/system/ai-settings', apiFake.ok({ providers: systemAi, default_provider_id: 'sys-1', updated_at: null }))
    apiFake.on('GET /api/v1/me/ai-providers', apiFake.ok({ providers: myAi, default_provider_id: null, updated_at: null }))
    const saveMine = apiFake.on('PUT /api/v1/me/ai-providers', apiFake.ok({ providers: myAi, default_provider_id: null, updated_at: null }))
    const wrapper = await mountPanel()

    await wrapper.find('.detail-actions button').trigger('click')
    // The command of a new AI is composed from the default kind (Claude) by the server catalog.
    await settle()
    const name = document.querySelector('#provider-name') as HTMLInputElement
    const save = document.querySelector('.dialog-actions .ui-btn--primary') as HTMLButtonElement
    const ownerButtons = document.querySelectorAll('.dialog-form .segmented button') as NodeListOf<HTMLButtonElement>

    name.value = ' GPT-4o '
    name.dispatchEvent(new Event('input'))
    await settle()
    expect(save.disabled).toBe(true)
    expect(document.querySelector('#provider-name-error')?.textContent).toContain('같은 이름의 AI 연결이 이미 있습니다.')

    ownerButtons[1]!.click()
    await settle()
    expect(save.disabled).toBe(false)
    expect(document.querySelector('#provider-name-error')).toBeNull()

    name.value = ' my gemini '
    name.dispatchEvent(new Event('input'))
    await settle()
    expect(save.disabled).toBe(true)
    expect(document.querySelector('#provider-name-error')?.textContent).toContain('같은 이름의 AI 연결이 이미 있습니다.')

    ownerButtons[0]!.click()
    await settle()
    expect(save.disabled).toBe(false)
    expect(document.querySelector('#provider-name-error')).toBeNull()

    ownerButtons[1]!.click()
    name.value = 'GPT-4o'
    name.dispatchEvent(new Event('input'))
    await settle()
    save.click()
    await settle()
    expect(saveMine.requests).toHaveLength(1)
    expect((saveMine.requests[0]!.body as { providers: ProviderItem[] }).providers).toEqual(expect.arrayContaining([expect.objectContaining({ name: 'GPT-4o' })]))
  })

  it('keeps the edit dialog open and explains a server duplicate after save', async () => {
    setCurrentUserWithCaps(ADMIN)
    apiFake.on('GET /api/v1/system/ai-settings', apiFake.ok({ providers: systemAi, default_provider_id: 'sys-1', updated_at: null }))
    apiFake.on('GET /api/v1/me/ai-providers', apiFake.ok(EMPTY_MINE))
    const saveSystem = apiFake.on(
      'PUT /api/v1/system/ai-settings',
      httpError(422, { error: { code: 'validation_failed', errors: [{ index: 0, field: 'name', reason: 'duplicate_name' }] } }),
      apiFake.ok({ providers: systemAi, default_provider_id: 'sys-1', updated_at: null }),
    )
    const wrapper = await mountPanel()
    await wrapper.findAll('.provider-card')[0]!.find('button[title="수정"]').trigger('click')
    await settle()
    const input = document.querySelector('#provider-name') as HTMLInputElement
    input.value = 'A new name'
    input.dispatchEvent(new Event('input'))
    await settle()
    ;(document.querySelector('.dialog-actions .ui-btn--primary') as HTMLButtonElement).click()
    await settle()
    expect(saveSystem.requests).toHaveLength(1)
    expect(document.querySelector('#provider-name')).toBeTruthy()
    expect(document.querySelector('#provider-name-error')?.textContent).toContain('같은 이름의 AI 연결이 이미 있습니다.')
    expect(document.querySelector('#provider-name-error')?.getAttribute('role')).toBe('alert')
    expect(document.querySelector('#provider-name-error')?.textContent).toContain('다른 이름으로 바꿔 주세요.')

    input.value = 'Another new name'
    input.dispatchEvent(new Event('input'))
    await settle()
    expect(document.querySelector('#provider-name-error')).toBeNull()
    ;(document.querySelector('.dialog-actions .ui-btn--primary') as HTMLButtonElement).click()
    await settle()
    expect(saveSystem.requests).toHaveLength(2)
    expect(document.querySelector('#provider-name')).toBeNull()
  })

  it('explains a duplicate connection name while allowing the unchanged name', async () => {
    await mountApp(AiProviderEditDialog, {
      props: {
        open: true,
        provider: { ...systemAi[0]!, name: 'CodexGPT5.6Sol' },
        owner: 'system',
        existingProvidersByOwner: {
          system: [
            { ...systemAi[0]!, name: 'CodexGPT5.6Sol' },
            { ...systemAi[1]!, name: 'Codex GPT 5.6 Sol' },
          ],
          user: [],
        },
      },
    })
    await settle()

    const input = document.querySelector('#provider-name') as HTMLInputElement
    const save = document.querySelector('.dialog-actions .ui-btn--primary') as HTMLButtonElement
    expect(save.disabled).toBe(false)
    input.value = ' Codex GPT 5.6 Sol '
    input.dispatchEvent(new Event('input'))
    await settle()
    expect(save.disabled).toBe(true)
    expect(document.querySelector('#provider-name-error')?.textContent).toContain('같은 이름의 AI 연결이 이미 있습니다.')
    expect(input.getAttribute('aria-describedby')).toBe('provider-name-error')

    input.value = 'Codex GPT 5.6 Sol 2'
    input.dispatchEvent(new Event('input'))
    await settle()
    expect(save.disabled).toBe(false)
    expect(document.querySelector('#provider-name-error')).toBeNull()
  })

  it('validates provider edit dialog fields', async () => {
    const { wrapper } = await mountApp(AiProviderEditDialog, { props: { open: true, provider: null } })
    await settle()
    const kind = document.querySelector('#provider-kind') as HTMLSelectElement
    kind.value = 'custom'
    kind.dispatchEvent(new Event('change'))
    await settle()
    const clearCommand = document.querySelector('#provider-command') as HTMLTextAreaElement
    clearCommand.value = ''
    clearCommand.dispatchEvent(new Event('input'))
    await settle()

    const saveBtn = document.querySelector('.dialog-actions .ui-btn--primary') as HTMLButtonElement
    expect(saveBtn).toBeTruthy()
    expect(saveBtn.disabled).toBe(true)

    const nameField = document.querySelector('#provider-name') as HTMLInputElement
    expect(nameField).toBeTruthy()
    expect(document.querySelector('#provider-name-error')).toBeNull()
    nameField.value = '   '
    nameField.dispatchEvent(new Event('input'))
    await settle()
    expect(saveBtn.disabled).toBe(true)
    expect(document.querySelector('#provider-name-error')?.textContent).toContain('AI 연결 이름을 입력하세요.')

    const commandInput = document.querySelector('#provider-command') as HTMLInputElement
    commandInput.value = 'claude -p'
    commandInput.dispatchEvent(new Event('input'))
    nameField.value = 'My AI'
    nameField.dispatchEvent(new Event('input'))
    await settle()
    expect(saveBtn.disabled).toBe(false)
    expect(document.querySelector('#provider-name-error')).toBeNull()
    saveBtn.click()
    expect(wrapper.emitted('save')?.[0]?.[0]).toMatchObject({ name: 'My AI', exec_type: 'cli' })

    nameField.value = ' My AI '
    nameField.dispatchEvent(new Event('input'))
    await settle()
    saveBtn.click()
    expect(wrapper.emitted('save')?.[1]?.[0]).toMatchObject({ name: 'My AI', exec_type: 'cli' })
  })
})

// The provider delete confirm names its actions in the current language and cancel saves nothing; the generic kind
// Custom is a UI word while the kind sent stays 'custom'.
describe('AiProvidersPanel delete confirm and the Custom kind', () => {
  beforeEach(() => {
    setCurrentUserWithCaps(MEMBER)
    mockLists()
  })

  afterEach(() => {
    setCurrentUserWithCaps(null)
  })

  it.each([
    ['ko', '삭제', '취소'],
    ['ja', '削除', 'キャンセル'],
    ['en', 'Delete', 'Cancel'],
  ] as const)('the delete confirm says %s: %s / %s, and cancel saves nothing', async (locale, del, cancel) => {
    const saves = apiFake.on('PUT /api/v1/me/ai-providers', apiFake.ok(EMPTY_MINE))
    const wrapper = await mountPanel(locale)
    const trash = wrapper.findAll('.danger-icon')
    await trash[trash.length - 1]!.trigger('click')
    await settle()
    const buttons = Array.from(document.querySelectorAll<HTMLButtonElement>('.ui-confirm-actions .ui-btn')).map((b) => b.textContent?.trim())
    expect(buttons).toEqual([cancel, del])
    ;(document.querySelector('.ui-confirm-actions .ui-btn--secondary') as HTMLButtonElement).click()
    await settle()
    expect(saves.requests).toHaveLength(0)
  })

  it('labels the Custom kind in the current language and shows the catalog kinds by name', async () => {
    await mountApp(AiProviderEditDialog, { props: { open: true, provider: null }, locale: 'ja' })
    await settle()
    const kindOptions = () => Array.from(document.querySelectorAll<HTMLOptionElement>('#provider-kind option')).map((o) => [o.value, o.textContent?.trim()])
    expect(kindOptions()).toEqual([['claude', 'Claude'], ['codex', 'Codex'], ['gemini', 'Gemini'], ['custom', 'カスタム']])
    i18n.global.locale.value = 'ko'
    await settle()
    expect(kindOptions()).toContainEqual(['custom', '사용자 정의'])
  })
})
