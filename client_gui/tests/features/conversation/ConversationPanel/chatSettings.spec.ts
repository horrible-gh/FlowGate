import { describe, expect, it } from 'vitest'
import { PANEL_CHAT_A, panelChats } from '@testkit/seed/features/conversation/panelChatData'
import { callsOf, mountPanel, PANEL_SCOPE } from '@testkit/seed/features/conversation/panelMount'
import { settle } from '@testkit/time/settle'

describe('the AI source mode', () => {
  it('lists the modes in button order and saves the chosen one through the server', async () => {
    const { find, calls } = await mountPanel(panelChats())
    const buttons = find('conv-source-mode').findAll('button')
    expect(buttons.map((button) => button.attributes('aria-label'))).toEqual(['읽기', '실행', '1회 편집', '편집'])
    expect(buttons[0].attributes('aria-pressed')).toBe('true')
    await buttons[2].trigger('click')
    await settle()
    expect(callsOf(calls, 'saveChatSettings')).toContainEqual([{ source_access_mode: 'edit_once' }, PANEL_SCOPE, PANEL_CHAT_A])
    expect(find('conv-source-mode').findAll('button')[2].attributes('aria-pressed')).toBe('true')
  })

  it('saves the execute mode as its own value, never as edit', async () => {
    const { find, calls } = await mountPanel(panelChats())
    await find('conv-source-mode').findAll('button')[1].trigger('click')
    await settle()
    expect(callsOf(calls, 'saveChatSettings')).toContainEqual([{ source_access_mode: 'execute' }, PANEL_SCOPE, PANEL_CHAT_A])
    expect(find('conv-source-mode').findAll('button').map((button) => button.attributes('aria-pressed'))).toEqual(['false', 'true', 'false', 'false'])
  })
})

describe('the chat settings window', () => {
  it('saves a change as soon as it is made, without a save or cancel button', async () => {
    const { find, calls } = await mountPanel(panelChats())
    await find('conv-settings-btn').trigger('click')
    expect(find('conv-settings-save').exists()).toBe(false)
    await find('conv-setting-send-action').setValue('copy_mention')
    // A second change while the first is on its way is sent once that one answers.
    await find('conv-setting-context').setValue('all')
    await settle()
    const saves = callsOf(calls, 'saveChatSettings')
    expect(saves).toContainEqual([expect.objectContaining({ send_action: 'copy_mention' }), PANEL_SCOPE])
    expect(saves.at(-1)).toEqual([{ send_action: 'copy_mention', context_mode: 'all' }, PANEL_SCOPE])
    expect(find('conv-settings').exists()).toBe(true)
  })

  it('puts the confirmed value back and shows the error when a change fails to save', async () => {
    const { find, calls, once } = await mountPanel(panelChats())
    once('saveChatSettings', async () => { throw new Error('boom') })
    await find('conv-settings-btn').trigger('click')
    await find('conv-setting-send-action').setValue('copy_mention')
    await settle()
    expect(callsOf(calls, 'saveChatSettings')).toHaveLength(1)
    expect((find('conv-setting-send-action').element as HTMLSelectElement).value).toBe('none')
    expect(find('conv-notice').exists()).toBe(true)
  })
})
