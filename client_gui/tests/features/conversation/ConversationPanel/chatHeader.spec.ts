import { describe, expect, it } from 'vitest'
import { PANEL_CHAT_A as A, PANEL_CHAT_B as B, panelChats } from '@testkit/seed/features/conversation/panelChatData'
import { callsOf, mountPanel, PANEL_SCOPE } from '@testkit/seed/features/conversation/panelMount'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

describe('the chat list and the title', () => {
  it('opens the chat list and switches the conversation', async () => {
    // The list shows dates relative to today, so today is fixed.
    fakeClock('2026-12-01T12:00:00Z')
    const { find, findAll, calls } = await mountPanel(panelChats())
    await find('conv-list-btn').trigger('click')
    const items = findAll('conv-list-item')
    expect(items.map((item) => item.find('.conv-list-name').text())).toEqual(['인증 오류 조사 · 작업 대화', 'Git 충돌 원인 확인'])
    expect(items[0].find('.conv-list-meta').text()).toBe('현재')
    expect(items[1].find('.conv-list-meta').text()).toBe('10/01')
    await items[1].trigger('click')
    await settle()
    expect(find('conv-list-pop').exists()).toBe(false)
    expect(callsOf(calls, 'fetchTurns')).toContainEqual([B, expect.anything()])
    expect((find('conv-title-input').element as HTMLInputElement).value).toBe('Git 충돌 원인 확인')
    expect(findAll('tl-message').map((message) => message.find('.tl-text').text())).toEqual(['git 상태 확인'])
  })

  it('renames the current chat from the title input', async () => {
    const { find, calls } = await mountPanel(panelChats())
    const input = find('conv-title-input')
    ;(input.element as HTMLInputElement).focus()
    await input.setValue('새 제목')
    await input.trigger('keydown', { key: 'Enter' })
    await input.trigger('blur')
    await settle()
    expect(callsOf(calls, 'renameChat')).toEqual([[A, '새 제목']])
  })
})

describe('the Flow of the panel', () => {
  it('waits for a Flow and follows a Flow change', async () => {
    const { wrapper, find, findAll, calls } = await mountPanel(panelChats(), { groupId: null })
    expect(callsOf(calls, 'listChats')).toEqual([])
    expect(find('conv-log-empty').text()).toBe('플로우를 열면 그 플로우의 대화가 여기에 표시됩니다.')
    expect(find('conv-new-btn').attributes('disabled')).toBeDefined()
    expect(find('conv-input').attributes('disabled')).toBeDefined()
    await wrapper.setProps({ groupId: 'p.m.0001' })
    await settle()
    expect(callsOf(calls, 'listChats')).toContainEqual([PANEL_SCOPE])
    expect(findAll('tl-message')).toHaveLength(2)
  })

  it('shows the Flow run badge only for a confirmed run and keeps the source lock for archive and unknown locks', async () => {
    const { wrapper, find } = await mountPanel(panelChats(), { sourceLocked: true })
    expect(find('conv-flow-running').exists()).toBe(false)
    expect(find('conv-source-mode').attributes('data-locked')).toBe('true')

    // A confirmed run shows the badge; going back to an archive or unknown lock hides it.
    await wrapper.setProps({ flowRunning: true })
    expect(find('conv-flow-running').exists()).toBe(true)
    await wrapper.setProps({ flowRunning: false })
    expect(find('conv-flow-running').exists()).toBe(false)
    expect(find('conv-source-mode').attributes('data-locked')).toBe('true')

    await wrapper.setProps({ sourceLocked: false })
    expect(find('conv-flow-running').exists()).toBe(false)
    expect(find('conv-source-mode').attributes('data-locked')).toBe('false')
  })

  it('shows the conversation without write controls in read-only mode', async () => {
    const { find } = await mountPanel(panelChats(), { readOnly: true })
    expect(find('conv-input').attributes('disabled')).toBeDefined()
    expect(find('conv-new-btn').attributes('disabled')).toBeDefined()
    expect(find('tl-command-approve').attributes('disabled')).toBeDefined()
  })
})
