// The commit message row at the end of the Conversation tab of the settings window: the default format or my own style.
import { describe, expect, it } from 'vitest'
import type { VueWrapper } from '@vue/test-utils'
import { mountPanel, callsOf } from '@testkit/seed/features/conversation/panelMount'
import { mountSettings, serveAiPrefs } from '@testkit/seed/features/conversation/settingsWindowFixture'
import { settle } from '@testkit/time/settle'
import { DEFAULT_CHAT_SETTINGS } from '@/features/conversation/api'

const STYLE = '한국어로 쓴다\n본문은 목록으로'
const CUSTOM = { ...DEFAULT_CHAT_SETTINGS, commitMessageMode: 'custom' as const, commitMessageStyle: STYLE }

async function openWindow(settings: Record<string, unknown> = DEFAULT_CHAT_SETTINGS): Promise<VueWrapper> {
  serveAiPrefs()
  const wrapper = await mountSettings({ settings })
  await wrapper.find('[data-test="conv-settings-btn"]').trigger('click')
  return wrapper
}

const mode = (wrapper: VueWrapper) => wrapper.find('[data-test="conv-setting-commit-mode"]')
const box = (wrapper: VueWrapper) => wrapper.find('[data-test="conv-setting-commit-style"]')
const error = (wrapper: VueWrapper) => wrapper.find('[data-test="conv-setting-commit-style-error"]')
const saves = (wrapper: VueWrapper) => (wrapper.emitted('save') ?? []) as [Record<string, unknown>, (ok: boolean) => void][]

/** Types into the box and stays in it (`setValue` would also send the `change` of leaving it). */
async function type(wrapper: VueWrapper, text: string): Promise<void> {
  ;(box(wrapper).element as HTMLTextAreaElement).value = text
  await box(wrapper).trigger('input')
}

/** Types into the box and leaves it. */
async function write(wrapper: VueWrapper, text: string): Promise<void> {
  await type(wrapper, text)
  await box(wrapper).trigger('change')
}

describe('commit message row', () => {
  it('is the last row of the Conversation tab and starts on the default with no box', async () => {
    const wrapper = await openWindow()
    const rows = wrapper.findAll('[data-test="conv-chat-settings"] > *')
    const row = rows[rows.length - 1]!
    expect(row.attributes('data-test')).toBe('conv-setting-commit-style-row')
    expect(row.find('.csx-label').text()).toBe('커밋 메시지')
    expect(row.findAll('option').map((option) => option.text())).toEqual(['기본 · type(scope): summary', '사용자 입력'])
    expect((mode(wrapper).element as HTMLSelectElement).value).toBe('default')
    expect(box(wrapper).exists()).toBe(false)
  })

  it('opens the box on a custom choice and saves the choice, then the text when the box is left', async () => {
    const wrapper = await openWindow()
    await mode(wrapper).setValue('custom')
    expect(saves(wrapper).map(([patch]) => patch)).toEqual([{ commit_message_mode: 'custom' }])
    saves(wrapper)[0]![1](true)
    await wrapper.setProps({ settings: { ...DEFAULT_CHAT_SETTINGS, commitMessageMode: 'custom' } })
    expect((box(wrapper).element as HTMLTextAreaElement).value).toBe('')
    await type(wrapper, STYLE)
    expect(saves(wrapper)).toHaveLength(1)
    await box(wrapper).trigger('change')
    expect(saves(wrapper)[1]![0]).toEqual({ commit_message_style: STYLE })
  })

  it('keeps the text when the default is picked again', async () => {
    const wrapper = await openWindow(CUSTOM)
    expect((box(wrapper).element as HTMLTextAreaElement).value).toBe(STYLE)
    await mode(wrapper).setValue('default')
    expect(box(wrapper).exists()).toBe(false)
    expect(saves(wrapper)[0]![0]).toEqual({ commit_message_mode: 'default' })
    saves(wrapper)[0]![1](true)
    await wrapper.setProps({ settings: { ...CUSTOM, commitMessageMode: 'default' } })
    await mode(wrapper).setValue('custom')
    expect((box(wrapper).element as HTMLTextAreaElement).value).toBe(STYLE)
  })

  it('says a text over the limit is too long and does not send it', async () => {
    const wrapper = await openWindow(CUSTOM)
    await write(wrapper, '가'.repeat(1001))
    expect(box(wrapper).attributes('aria-invalid')).toBe('true')
    expect(error(wrapper).text()).toContain('1,000')
    expect(saves(wrapper)).toHaveLength(0)
    await write(wrapper, '가'.repeat(1000))
    expect(error(wrapper).exists()).toBe(false)
    expect(saves(wrapper)[0]![0]).toEqual({ commit_message_style: '가'.repeat(1000) })
  })

  it('shows the confirmed text again after a failed save', async () => {
    const wrapper = await openWindow(CUSTOM)
    await write(wrapper, 'other')
    saves(wrapper)[0]![1](false)
    await settle(1)
    expect((box(wrapper).element as HTMLTextAreaElement).value).toBe(STYLE)
  })

  it('saves what was typed when the window is closed without leaving the box', async () => {
    const wrapper = await openWindow(CUSTOM)
    await type(wrapper, 'typed last')
    expect(saves(wrapper)).toHaveLength(0)
    await wrapper.find('[data-test="conv-settings-close"]').trigger('click')
    expect(saves(wrapper).map(([patch]) => patch)).toEqual([{ commit_message_style: 'typed last' }])
  })

  it('is stored through the chat and read back when the window opens again', async () => {
    const { wrapper, find, calls } = await mountPanel({ settings: { ...DEFAULT_CHAT_SETTINGS } })
    await find('conv-settings-btn').trigger('click')
    await mode(wrapper).setValue('custom')
    await settle(2)
    await write(wrapper, STYLE)
    await settle(2)
    expect(callsOf(calls, 'saveChatSettings').map(([patch]) => patch)).toEqual([{ commit_message_mode: 'custom' }, { commit_message_style: STYLE }])
    await find('conv-settings-close').trigger('click')
    await find('conv-settings-btn').trigger('click')
    expect((box(wrapper).element as HTMLTextAreaElement).value).toBe(STYLE)
  })
})
