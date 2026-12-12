import { describe, expect, it } from 'vitest'
import { exposed } from '@testkit/mount/exposed'
import { mountApp } from '@testkit/mount/mountApp'
import { settle } from '@testkit/time/settle'
import { conversationTurn } from '@testkit/seed/features/conversation/conversationSourceFake'
import { mountPanel } from '@testkit/seed/features/conversation/panelMount'
import { DEFAULT_CHAT_SETTINGS } from '@/features/conversation/api'
import ComposerSettings from '@/features/conversation/ComposerSettings.vue'
import ComposerToolsMenu from '@/features/conversation/ComposerToolsMenu.vue'

// the composer row fits narrow widths (AI icon below 420px, ⚙ into the ⋯ menu below 370px).
const A = 'p.m.0001.0002-CH'
const NAME = 'Claude Opus 5.5'

const mountNarrow = () => mountPanel(
  { chats: [{ id: A, title: '좁은 폭', updatedAt: '2026-10-06T08:00:00Z' }], turns: { [A]: [conversationTurn(1, 'user', '안녕')] } },
  {},
  { listProviders: async () => ({ providers: [{ id: 'opus', name: NAME }, { id: 'sonnet', name: 'Sonnet 5' }], defaultProviderId: 'opus' }) },
)

describe('composer row at narrow widths', () => {
  it('keeps the AI name in title and aria-label for the icon button', async () => {
    const panel = await mountNarrow()
    const btn = panel.find('conv-provider-btn')
    expect(btn.attributes('title')).toBe(NAME)
    expect(btn.attributes('aria-label')).toContain(NAME)
    await btn.trigger('click')
    expect(panel.findAll('conv-provider-option').map((o) => o.find('.cmp-model-opt-name').text())).toEqual([NAME, 'Sonnet 5'])
  })

  it('opens the same settings popover from the more menu and saves through it', async () => {
    const panel = await mountNarrow()
    await panel.find('conv-more-btn').trigger('click')
    const item = panel.find('conv-more-settings')
    expect(item.attributes('role')).toBe('menuitem')
    expect(item.classes()).toContain('ctm-item--settings')
    await item.trigger('click')
    expect(panel.find('conv-more-menu').exists()).toBe(false)
    expect(panel.find('conv-settings').exists()).toBe(true)
    expect(panel.find('conv-settings-save').exists()).toBe(false)
    await panel.find('conv-setting-send-action').setValue('copy_mention')
    await settle(3)
    await panel.find('conv-setting-context').setValue('all')
    await settle(3)
    const saves = panel.calls.filter((call) => call.method === 'saveChatSettings').map((call) => call.args)
    const scope = { projectId: 'p', groupId: 'p.m.0001' }
    expect(saves).toEqual([
      [{ send_action: 'copy_mention', context_mode: 'checkpoint_recent', checkpoint_max_turns: 5 }, scope],
      [{ send_action: 'copy_mention', context_mode: 'all' }, scope],
    ])
    expect(panel.find('conv-settings').exists()).toBe(true)
    await panel.find('conv-settings-close').trigger('click')
    expect(panel.find('conv-settings').exists()).toBe(false)
  })

  it('the menu item follows the settings button: disabled when read-only, opens nothing', async () => {
    const { wrapper: menu } = await mountApp(ComposerToolsMenu, {
      props: { hasProviders: true, running: false, mentionDisabled: false, invokeDisabled: false, settingsDisabled: true },
    })
    await menu.get('[data-test="conv-more-btn"]').trigger('click')
    expect(menu.get('[data-test="conv-more-settings"]').attributes('disabled')).toBeDefined()
    menu.unmount()
    const { wrapper: settings } = await mountApp(ComposerSettings, {
      props: { settings: { ...DEFAULT_CHAT_SETTINGS }, saving: false, hasProviders: true, disabled: true },
    })
    exposed<{ openSettings: () => void }>(settings).openSettings()
    await settle()
    expect(settings.find('[data-test="conv-settings"]').exists()).toBe(false)
    settings.unmount()
  })
})
