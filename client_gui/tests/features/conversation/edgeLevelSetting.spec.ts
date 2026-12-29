// The edge level row of the Conversation tab of the settings window, right above the commit message row.
import { describe, expect, it } from 'vitest'
import type { VueWrapper } from '@vue/test-utils'
import { mountPanel, callsOf } from '@testkit/seed/features/conversation/panelMount'
import { mountSettings, serveAiPrefs } from '@testkit/seed/features/conversation/settingsWindowFixture'
import { settle } from '@testkit/time/settle'
import { DEFAULT_CHAT_SETTINGS } from '@/features/conversation/api'

const NAME = 'Name <b>from</b> the server'
const SETTINGS = { ...DEFAULT_CHAT_SETTINGS, edgeContextName: NAME, edgeContextLevel: 'base' as const }

async function openWindow(extra: Record<string, unknown> = {}): Promise<VueWrapper> {
  serveAiPrefs()
  const wrapper = await mountSettings({ settings: SETTINGS, ...extra })
  await wrapper.find('[data-test="conv-settings-btn"]').trigger('click')
  return wrapper
}

const buttons = (wrapper: VueWrapper) => wrapper.findAll('[data-test="conv-setting-edge"] button')
const pressed = (wrapper: VueWrapper) => buttons(wrapper).filter((b) => b.attributes('aria-pressed') === 'true').map((b) => b.attributes('data-level'))
const saves = (wrapper: VueWrapper) => (wrapper.emitted('save') ?? []) as [Record<string, unknown>, (ok: boolean) => void][]

describe('edge level row', () => {
  it('is the last row but one of the Conversation tab: the server name and four buttons, weakest first', async () => {
    const wrapper = await openWindow()
    const rows = wrapper.findAll('[data-test="conv-chat-settings"] > *')
    const row = rows[rows.length - 2]!
    expect(row.attributes('data-test')).toBe('conv-setting-edge-row')
    expect(row.find('.csx-label').text()).toBe(NAME)
    expect(row.find('b').exists()).toBe(false)
    expect(row.find('select').exists()).toBe(false)
    expect(buttons(wrapper).map((b) => b.text())).toEqual(['기본', '약', '중', '강'])
    expect(row.text()).toBe(`${NAME}기본약중강`)
    expect(buttons(wrapper).every((b) => b.element.tagName === 'BUTTON' && !!b.attributes('title') && b.attributes('disabled') === undefined)).toBe(true)
    const group = row.find('[role="group"]')
    expect(group.attributes('aria-label')).toBe(NAME)
    expect(pressed(wrapper)).toEqual(['base'])
  })

  it('is not drawn while the server has given no name', async () => {
    const wrapper = await openWindow({ settings: DEFAULT_CHAT_SETTINGS })
    expect(wrapper.find('[data-test="conv-setting-edge-row"]').exists()).toBe(false)
  })

  it('saves a press at once and sends the level only when it changed', async () => {
    const wrapper = await openWindow()
    await buttons(wrapper)[0]!.trigger('click')
    expect(saves(wrapper)).toHaveLength(0)
    await buttons(wrapper)[3]!.trigger('click')
    expect(pressed(wrapper)).toEqual(['high'])
    expect(saves(wrapper)).toHaveLength(1)
    expect(saves(wrapper)[0]![0]).toMatchObject({ edge_context_level: 'high' })
    saves(wrapper)[0]![1](true)
    await wrapper.setProps({ settings: { ...SETTINGS, edgeContextLevel: 'high' } })
    await wrapper.find('[data-test="conv-setting-command-policy"]').setValue('reject')
    expect(saves(wrapper)[1]![0]).not.toHaveProperty('edge_context_level')
  })

  it('shows the confirmed level again after a failed save', async () => {
    const wrapper = await openWindow({ settings: { ...SETTINGS, edgeContextLevel: 'low' } })
    await buttons(wrapper)[2]!.trigger('click')
    expect(pressed(wrapper)).toEqual(['mid'])
    saves(wrapper)[0]![1](false)
    await settle(1)
    expect(pressed(wrapper)).toEqual(['low'])
  })

  it('saves the level alone while the typed context number is not valid', async () => {
    const wrapper = await openWindow({ settings: { ...SETTINGS, contextMode: 'recent', contextTurns: 20 } })
    await wrapper.find('[data-test="conv-setting-context"]').setValue('custom')
    await wrapper.find('[data-test="conv-setting-turns"]').setValue('abc')
    const before = saves(wrapper).length
    await buttons(wrapper)[1]!.trigger('click')
    expect(saves(wrapper).slice(before).map(([patch]) => patch)).toEqual([{ edge_context_level: 'low' }])
  })

  it('can be chosen while a card run locks the source mode', async () => {
    const { wrapper, find, calls } = await mountPanel({ settings: SETTINGS }, { sourceLocked: true, flowRunning: true })
    await find('conv-settings-btn').trigger('click')
    await buttons(wrapper)[3]!.trigger('click')
    await settle(2)
    expect(callsOf(calls, 'saveChatSettings').map(([patch]) => patch)).toEqual([expect.objectContaining({ edge_context_level: 'high' })])
    expect(pressed(wrapper)).toEqual(['high'])
  })
})
