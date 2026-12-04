import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '@shared/i18n'
import { registerAppMessages } from '@/app/i18n'
import { ConversationPanel } from '@/features/conversation'
import ComposerSettings from '@/features/conversation/ComposerSettings.vue'
import ComposerToolsMenu from '@/features/conversation/ComposerToolsMenu.vue'
import { DEFAULT_CHAT_SETTINGS } from '@/features/conversation/api'
import { createFakeSource, turn } from './fakeConversationSource'

// F91-10: the composer row fits narrow widths (AI icon below 420px, ⚙ into the ⋯ menu below 370px).
registerAppMessages(i18n)

const clipboard = vi.hoisted(() => ({ copyToClipboard: vi.fn(async () => true) }))
vi.mock('@/core/interaction/clipboard', () => clipboard)

const A = 'p.m.0001.0002-CH'
const NAME = 'Claude Opus 5.5'
let wrapper: VueWrapper | null = null

beforeEach(() => {
  i18n.global.locale.value = 'ko'
  localStorage.clear()
})

afterEach(() => {
  wrapper?.unmount()
  wrapper = null
})

async function mountPanel(props: Record<string, unknown> = {}) {
  const fake = createFakeSource({
    chats: [{ id: A, title: '좁은 폭', updatedAt: new Date().toISOString() }],
    turns: { [A]: [turn(1, 'user', '안녕')] },
  })
  fake.source.listProviders.mockResolvedValue({ providers: [{ id: 'opus', name: NAME }, { id: 'sonnet', name: 'Sonnet 5' }], defaultProviderId: 'opus' })
  wrapper = mount(ConversationPanel, {
    props: { projectId: 'p', groupId: 'p.m.0001', source: fake.source, ...props },
    attachTo: document.body,
    global: { plugins: [i18n] },
  })
  await flushPromises()
  return fake
}

const find = (sel: string) => wrapper!.find(`[data-test="${sel}"]`)
const css = (file: string) => readFileSync(resolve(__dirname, '../../../src/features/conversation', file), 'utf8')

describe('composer row at narrow widths (F91-10)', () => {
  it('keeps the AI name in title and aria-label for the icon button', async () => {
    await mountPanel()
    const btn = find('conv-provider-btn')
    expect(btn.attributes('title')).toBe(NAME)
    expect(btn.attributes('aria-label')).toContain(NAME)
    await btn.trigger('click')
    expect(wrapper!.findAll('[data-test="conv-provider-option"]').map((o) => o.find('.cmp-model-opt-name').text())).toEqual([NAME, 'Sonnet 5'])
  })

  it('opens the same settings popover from the ⋯ menu and saves through it', async () => {
    const { source } = await mountPanel()
    await find('conv-more-btn').trigger('click')
    const item = find('conv-more-settings')
    expect(item.attributes('role')).toBe('menuitem')
    expect(item.classes()).toContain('ctm-item--settings')
    await item.trigger('click')
    expect(find('conv-more-menu').exists()).toBe(false)
    expect(find('conv-settings').exists()).toBe(true)
    await find('conv-setting-send-action').setValue('copy_mention')
    await find('conv-setting-context').setValue('all')
    await find('conv-settings-save').trigger('click')
    await flushPromises()
    expect(source.saveChatSettings).toHaveBeenCalledWith({ send_action: 'copy_mention', context_mode: 'all' }, { projectId: 'p', groupId: 'p.m.0001' })
    expect(find('conv-settings').exists()).toBe(false)
  })

  it('the menu item follows the ⚙ button: disabled when read-only, opens nothing', async () => {
    const menu = mount(ComposerToolsMenu, {
      props: { hasProviders: true, running: false, mentionDisabled: false, invokeDisabled: false, settingsDisabled: true },
      global: { plugins: [i18n] },
    })
    await menu.get('[data-test="conv-more-btn"]').trigger('click')
    expect(menu.get('[data-test="conv-more-settings"]').attributes('disabled')).toBeDefined()
    menu.unmount()
    const settings = mount(ComposerSettings, {
      props: { settings: { ...DEFAULT_CHAT_SETTINGS }, saving: false, hasProviders: true, disabled: true },
      global: { plugins: [i18n] },
    })
    ;(settings.vm as unknown as { openSettings: () => void }).openSettings()
    await settings.vm.$nextTick()
    expect(settings.find('[data-test="conv-settings"]').exists()).toBe(false)
    settings.unmount()
  })

  it('switches only by the composer width (container queries at 420px and 370px)', () => {
    expect(css('ComposerModelPicker.vue')).toContain('@container (max-width: 419.98px)')
    expect(css('ConversationComposer.vue')).toContain('@container (max-width: 419.98px)')
    expect(css('ComposerSettings.vue')).toContain('@container (max-width: 369.98px)')
    expect(css('ComposerToolsMenu.vue')).toContain('@container (max-width: 369.98px)')
  })
})
