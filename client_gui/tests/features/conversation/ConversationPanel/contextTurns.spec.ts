import { describe, expect, it } from 'vitest'
import { PANEL_CHAT_B as B, panelChats } from '@testkit/seed/features/conversation/panelChatData'
import { callsOf, mountPanel, PANEL_SCOPE as SCOPE, type MountedPanel } from '@testkit/seed/features/conversation/panelMount'
import { DEFAULT_CHAT_SETTINGS } from '@/features/conversation/api'
import { settle } from '@testkit/time/settle'

// These cases exercise an already selected recent-turn mode, not the default checkpoint mode.
const recentChats = () => panelChats({ settings: { ...DEFAULT_CHAT_SETTINGS, contextMode: 'recent', contextTurns: 20 } })

const select = (panel: MountedPanel) => panel.find('conv-setting-context').element as HTMLSelectElement
const turnsBox = (panel: MountedPanel) => panel.find('conv-setting-turns').element as HTMLInputElement
const saves = (panel: MountedPanel) => callsOf(panel.calls, 'saveChatSettings')
const lastPatch = (panel: MountedPanel) => saves(panel).at(-1)![0] as Record<string, unknown>

// The settings button toggles, so it is only clicked while the window is closed.
async function openSettings(panel: MountedPanel) {
  if (!panel.find('conv-settings').exists()) await panel.find('conv-settings-btn').trigger('click')
}

// The window stays open after a save; closing and opening it again redraws the confirmed settings.
async function reopenSettings(panel: MountedPanel) {
  if (panel.find('conv-settings').exists()) await panel.find('conv-settings-btn').trigger('click')
  await panel.find('conv-settings-btn').trigger('click')
}

async function saveTyped(panel: MountedPanel, text: string) {
  await openSettings(panel)
  await panel.find('conv-setting-context').setValue('custom')
  await panel.find('conv-setting-turns').setValue(text)
  await panel.find('conv-setting-turns').trigger('change')
  await settle()
}

describe('choosing the last N turns', () => {
  it('saves a typed value from 1 to 999 and keeps the select and the input in step', async () => {
    const panel = await mountPanel(recentChats())
    const { find } = panel
    await find('conv-settings-btn').trigger('click')
    // The default 20 is no preset, so the window opens as the custom option.
    expect(find('conv-setting-turns').exists()).toBe(true)
    await find('conv-setting-context').setValue('custom')
    const input = find('conv-setting-turns')
    await input.setValue('999')
    expect(find('conv-setting-turns-error').exists()).toBe(false)
    await input.trigger('change')
    await settle()
    expect(saves(panel)).toContainEqual([expect.objectContaining({ context_mode: 'recent', context_turns: 999 }), SCOPE])
    // Reopened: the custom option with 999; choosing a preset hides the box and saves the preset.
    await find('conv-settings-btn').trigger('click')
    await find('conv-settings-btn').trigger('click')
    expect(select(panel).value).toBe('custom')
    expect(turnsBox(panel).value).toBe('999')
    await find('conv-setting-context').setValue('10')
    expect(find('conv-setting-turns').exists()).toBe(false)
    await settle()
    expect(saves(panel).at(-1)).toEqual([expect.objectContaining({ context_mode: 'recent', context_turns: 10 }), SCOPE])
  })

  it('starts with checkpoint and five recent turns by default, then saves the explicit switch to recent', async () => {
    const panel = await mountPanel(panelChats())
    await openSettings(panel)
    expect(select(panel).value).toBe('checkpoint_recent')
    expect(turnsBox(panel).value).toBe('5')
    expect(saves(panel)).toEqual([])
    await panel.find('conv-setting-context').setValue('custom')
    await settle()
    expect(saves(panel)).toEqual([[expect.objectContaining({ context_mode: 'recent', context_turns: 5 }), SCOPE]])
  })

  it('lists the custom option and shows the number box only while it is selected', async () => {
    const { find } = await mountPanel(recentChats())
    await find('conv-settings-btn').trigger('click')
    const field = find('conv-setting-context')
    const options = field.findAll('option')
    const values = options.map((option) => option.attributes('value'))
    expect(values).toContain('custom')
    expect(options.find((option) => option.attributes('value') === 'custom')!.text()).toBe('사용자 입력')
    // The checkpoint option comes after the all option; it carries no number box either.
    expect(values.slice(-3)).toEqual(['all', 'checkpoint', 'checkpoint_recent'])
    for (const preset of values.filter((value) => value !== 'custom' && value !== 'all' && value !== 'checkpoint_recent') as string[]) {
      await field.setValue(preset)
      expect(find('conv-setting-turns').exists()).toBe(false)
      expect(find('conv-setting-turns-error').exists()).toBe(false)
    }
    await field.setValue('all')
    expect(find('conv-setting-turns').exists()).toBe(false)
    await field.setValue('custom')
    expect(find('conv-setting-turns').exists()).toBe(true)
    await field.setValue('10')
    expect(find('conv-setting-turns').exists()).toBe(false)
  })

  it('starts the number box from the preset that was selected when the custom option is chosen', async () => {
    const panel = await mountPanel(recentChats())
    await panel.find('conv-settings-btn').trigger('click')
    await panel.find('conv-setting-context').setValue('15')
    await panel.find('conv-setting-context').setValue('custom')
    expect(turnsBox(panel).value).toBe('15')
  })

  it.each(['0', '-3', '1.5', 'abc', '', '  ', '1000', '12345'])('rejects %j: a short error shows, and nothing is sent or corrected', async (bad) => {
    const panel = await mountPanel(recentChats())
    const { find } = panel
    await find('conv-settings-btn').trigger('click')
    await find('conv-setting-context').setValue('custom')
    await find('conv-setting-turns').setValue(bad)
    expect(find('conv-setting-turns-error').exists()).toBe(true)
    await find('conv-setting-turns').trigger('change')
    await find('conv-setting-turns').trigger('keydown', { key: 'Enter' })
    await settle()
    expect(saves(panel)).toEqual([])
    expect(turnsBox(panel).value).toBe(bad)
    expect(find('conv-settings').exists()).toBe(true)
  })

  it('keeps "all" saveable even after an invalid typed value', async () => {
    const panel = await mountPanel(recentChats())
    const { find } = panel
    await find('conv-settings-btn').trigger('click')
    await find('conv-setting-context').setValue('custom')
    await find('conv-setting-turns').setValue('0')
    await find('conv-setting-context').setValue('all')
    expect(find('conv-setting-turns').exists()).toBe(false)
    await settle()
    expect(saves(panel)).toContainEqual([expect.objectContaining({ context_mode: 'all' }), SCOPE])
  })
})

// The saved value is the one the server confirmed, and every later screen shows it.
describe('the last N turns the server confirmed', () => {
  it.each([1, 999])('shows the saved %i again when the window is reopened, from the server answer', async (n) => {
    const panel = await mountPanel(recentChats())
    await saveTyped(panel, String(n))
    expect(saves(panel)).toHaveLength(1)
    expect(saves(panel)[0]).toEqual([expect.objectContaining({ context_mode: 'recent', context_turns: n }), SCOPE])
    expect(panel.data.settings.contextTurns).toBe(n)
    expect(panel.find('conv-settings').exists()).toBe(true)

    await reopenSettings(panel)
    expect(select(panel).value).toBe('custom')
    expect(turnsBox(panel).value).toBe(String(n))
    expect(panel.find('conv-setting-turns-error').exists()).toBe(false)
  })

  it('keeps preset, typed, all and typed saves in step with the server, and keeps the number through "all"', async () => {
    const panel = await mountPanel(recentChats())
    const { find, data } = panel

    await openSettings(panel)
    await find('conv-setting-context').setValue('10')
    expect(find('conv-setting-turns').exists()).toBe(false)
    await settle()
    expect(lastPatch(panel)).toMatchObject({ context_mode: 'recent', context_turns: 10 })
    expect(data.settings).toMatchObject({ contextMode: 'recent', contextTurns: 10 })

    await saveTyped(panel, '777')
    expect(lastPatch(panel)).toMatchObject({ context_mode: 'recent', context_turns: 777 })
    expect(data.settings).toMatchObject({ contextMode: 'recent', contextTurns: 777 })

    // "all" does not send the number, so the stored number is not overwritten.
    await reopenSettings(panel)
    expect(select(panel).value).toBe('custom')
    expect(turnsBox(panel).value).toBe('777')
    await find('conv-setting-context').setValue('all')
    expect(find('conv-setting-turns').exists()).toBe(false)
    await settle()
    expect(lastPatch(panel)).toMatchObject({ context_mode: 'all' })
    expect(lastPatch(panel)).not.toHaveProperty('context_turns')
    expect(data.settings).toMatchObject({ contextMode: 'all', contextTurns: 777 })
    await reopenSettings(panel)
    expect(select(panel).value).toBe('all')
    expect(find('conv-setting-turns').exists()).toBe(false)

    // Starting again from "all", the custom option brings the input back with the kept number and saves it.
    await find('conv-setting-context').setValue('custom')
    expect(turnsBox(panel).value).toBe('777')
    await settle()
    expect(lastPatch(panel)).toMatchObject({ context_mode: 'recent', context_turns: 777 })
    await find('conv-setting-turns').setValue('250')
    await find('conv-setting-turns').trigger('change')
    await settle()
    expect(lastPatch(panel)).toMatchObject({ context_mode: 'recent', context_turns: 250 })
    expect(data.settings).toMatchObject({ contextMode: 'recent', contextTurns: 250 })
    // Preset 10, typed 777, all, custom (777), typed 250; picking the custom option on 10 itself sent nothing.
    expect(saves(panel)).toHaveLength(5)
    await reopenSettings(panel)
    expect(select(panel).value).toBe('custom')
    expect(turnsBox(panel).value).toBe('250')
  })

  it('survives a remount: a fresh panel reads the stored value from the server', async () => {
    const first = await mountPanel(recentChats())
    await saveTyped(first, '999')
    const stored = { ...first.data.settings }
    expect(stored.contextTurns).toBe(999)
    first.wrapper.unmount()

    const second = await mountPanel(panelChats({ settings: stored }))
    expect(callsOf(second.calls, 'fetchChatSettings')).toContainEqual([SCOPE])
    await openSettings(second)
    expect(select(second).value).toBe('custom')
    expect(turnsBox(second).value).toBe('999')
    expect(saves(second)).toEqual([])
    second.wrapper.unmount()

    // The same for "all" with the number kept underneath.
    const third = await mountPanel(panelChats({ settings: { ...stored, contextMode: 'all' } }))
    await openSettings(third)
    expect(select(third).value).toBe('all')
    expect(third.find('conv-setting-turns').exists()).toBe(false)
  })

  it('keeps the saved value when the conversation is switched', async () => {
    const panel = await mountPanel(recentChats())
    await saveTyped(panel, '999')
    await panel.find('conv-list-btn').trigger('click')
    await panel.findAll('conv-list-item')[1].trigger('click')
    await settle()
    expect(callsOf(panel.calls, 'fetchTurns').map((args) => args[0])).toContain(B)
    await reopenSettings(panel)
    expect(select(panel).value).toBe('custom')
    expect(turnsBox(panel).value).toBe('999')
  })

  it('keeps the saved value when the Flow changes, asking the server for the new Flow', async () => {
    const panel = await mountPanel(recentChats())
    await saveTyped(panel, '1')
    await panel.wrapper.setProps({ groupId: 'p.m.0002' })
    await settle()
    expect(callsOf(panel.calls, 'fetchChatSettings').at(-1)![0]).toEqual({ projectId: 'p', groupId: 'p.m.0002' })
    await reopenSettings(panel)
    expect(select(panel).value).toBe('custom')
    expect(turnsBox(panel).value).toBe('1')
  })

  it('does not adopt a value the server did not confirm: a failed save leaves the old one', async () => {
    const panel = await mountPanel(recentChats())
    await saveTyped(panel, '40')
    expect(panel.data.settings.contextTurns).toBe(40)
    panel.once('saveChatSettings', async () => { throw new Error('boom') })
    await saveTyped(panel, '999')
    expect(panel.data.settings.contextTurns).toBe(40)
    expect(panel.find('conv-settings').exists()).toBe(true)
    // The failed value is replaced by the confirmed one at once.
    expect(turnsBox(panel).value).toBe('40')
    await reopenSettings(panel)
    expect(select(panel).value).toBe('custom')
    expect(turnsBox(panel).value).toBe('40')
  })
})
