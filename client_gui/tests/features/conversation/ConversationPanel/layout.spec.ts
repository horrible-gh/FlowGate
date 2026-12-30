import { describe, expect, it } from 'vitest'
import { clipboardFake } from '@testkit/browser/clipboardFake'
import { conversationTurn, type ConversationFakeData } from '@testkit/seed/features/conversation/conversationSourceFake'
import { panelChats } from '@testkit/seed/features/conversation/panelChatData'
import { callsOf, mountPanel } from '@testkit/seed/features/conversation/panelMount'
import { settle } from '@testkit/time/settle'

const A = 'p.m.0001.0002-CH'
const LONG = 'Claude Opus 5 · project default provider with a very long name'

const smallChat = (): Partial<ConversationFakeData> => ({
  chats: [{ id: A, title: '인증 오류 조사', updatedAt: '2026-10-06T09:00:00Z' }],
  turns: { [A]: [conversationTurn(1, 'user', '조사해 줘'), conversationTurn(2, 'ai', '확인했습니다')] },
  participants: [
    { key: 'u:test', kind: 'user', displayName: 'test', lastReadSeq: 42 },
    { key: 'ai:opus', kind: 'ai', displayName: 'Opus', lastReadSeq: 41 },
  ],
})

const longNamedAi = {
  listProviders: async () => ({ providers: [{ id: 'opus', name: LONG }, { id: 'sonnet', name: 'Sonnet 5' }], defaultProviderId: 'opus' }),
}

// The data-test names found under `root`, in document order.
const order = (root: Element, ids: string[]) =>
  Array.from(root.querySelectorAll(ids.map((id) => `[data-test="${id}"]`).join(','))).map((node) => node.getAttribute('data-test'))

describe('the panel layout', () => {
  it('shows the header, one ordered timeline, the participants and the composer without tool panel chrome', async () => {
    const { wrapper, find, findAll } = await mountPanel(panelChats())
    expect((find('conv-title-input').element as HTMLInputElement).value).toBe('인증 오류 조사 · 작업 대화')
    const kinds = find('conv-log').findAll('[data-test="tl-message"], [data-test="tl-commands"], [data-test="tl-change"]').map((node) => node.attributes('data-test'))
    expect(kinds).toEqual(['tl-message', 'tl-commands', 'tl-message', 'tl-change'])
    const ai = findAll('tl-message')[1]
    expect(ai.attributes('data-speaker')).toBe('ai')
    expect(ai.find('[data-test="tl-provider"]').text()).toBe('Claude Opus 5')
    expect(findAll('conv-participant').map((chip) => chip.text().replace(/\s+/g, ''))).toEqual(['●test', '◆Opus'])
    expect(find('conv-composer').exists()).toBe(true)
    // No palette or Git tab buttons and no Palette / Git parts inside.
    expect(wrapper.text()).not.toMatch(/팔레트|Palette/)
    expect(wrapper.findAll('[role="tab"]')).toHaveLength(0)
  })

  it('stacks the header, the participant chips, the timeline and the composer in that order', async () => {
    const { find, findAll } = await mountPanel(smallChat())
    const ids = ['conv-head', 'conv-participants', 'conv-log', 'conv-composer']
    expect(order(find('conversation-panel').element, ids)).toEqual(ids)
    // Read the real participant buttons, not their hidden width-measurement copies.
    // The overflow control has its own geometry-based tests.
    expect(findAll('conv-participant').map(chip => chip.text().replace(/\s+/g, ''))).toEqual(['●test', '◆Opus'])
    expect(find('conv-participants').get('.conv-people-measure').attributes('aria-hidden')).toBe('true')
    expect(find('conv-participants').get('.conv-people-measure').attributes('inert')).toBeDefined()
  })

  it('puts the input and send on the first composer line and the options on the second', async () => {
    const { find } = await mountPanel(smallChat())
    const ids = ['conv-input', 'conv-send', 'conv-provider-btn', 'conv-source-mode', 'conv-settings-btn', 'conv-more-btn']
    expect(order(find('conv-composer').element, ids)).toEqual(ids)
    // Mention copy and the AI call are no standing buttons, and there is no select list of AIs.
    expect(find('conv-copy-mention').exists()).toBe(false)
    expect(find('conv-invoke-ai').exists()).toBe(false)
    expect(find('conv-composer').find('select').exists()).toBe(false)
  })

  it('picks the AI from a compact popover and keeps a long name on one clipped line', async () => {
    const { find, findAll, calls } = await mountPanel(smallChat(), {}, longNamedAi)
    const button = find('conv-provider-btn')
    expect(find('conv-provider-name').text()).toBe(LONG)
    expect(find('conv-provider-name').classes()).toContain('cmp-model-name')
    expect(button.attributes('title')).toBe(LONG)
    expect(button.attributes('aria-haspopup')).toBe('listbox')
    expect(button.attributes('aria-expanded')).toBe('false')
    await button.trigger('click')
    expect(button.attributes('aria-expanded')).toBe('true')
    const options = findAll('conv-provider-option')
    expect(options.map((option) => option.attributes('aria-selected'))).toEqual(['true', 'false'])
    await options[1].trigger('click')
    expect(find('conv-provider-pop').exists()).toBe(false)
    expect(find('conv-provider-name').text()).toBe('Sonnet 5')
    await find('conv-more-btn').trigger('click')
    await find('conv-invoke-ai').trigger('click')
    await settle()
    expect(callsOf(calls, 'startChatRun')).toContainEqual([A, 'sonnet', expect.any(String), expect.any(String), 'read_only'])
  })

  it('closes a popover on Esc and on a press outside', async () => {
    const { find } = await mountPanel(smallChat())
    await find('conv-provider-btn').trigger('click')
    expect(find('conv-provider-pop').exists()).toBe(true)
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
    await settle()
    expect(find('conv-provider-pop').exists()).toBe(false)
    await find('conv-more-btn').trigger('click')
    expect(find('conv-more-menu').exists()).toBe(true)
    document.body.dispatchEvent(new Event('pointerdown', { bubbles: true }))
    await settle()
    expect(find('conv-more-menu').exists()).toBe(false)
  })

  it('shows the source modes as named icons in a fixed order with the pressed one marked', async () => {
    const { find } = await mountPanel(smallChat())
    const buttons = find('conv-source-mode').findAll('button')
    // Exactly four, in this order: read, execute, edit once, edit.
    expect(buttons.map((button) => button.attributes('data-mode'))).toEqual(['read_only', 'execute', 'edit_once', 'edit'])
    expect(buttons.map((button) => button.attributes('aria-label'))).toEqual(['읽기', '실행', '1회 편집', '편집'])
    expect(buttons.map((button) => button.attributes('title'))).toEqual([
      'AI가 소스를 읽기만 합니다. 명령은 실행하지 않습니다',
      'AI가 테스트·빌드 등 명령을 실행할 수 있습니다. 소스와 문서는 수정하지 않습니다',
      '이번 답과 이 답에서 돌린 카드의 일이 끝날 때까지만 소스를 수정할 수 있습니다',
      'AI가 소스를 수정할 수 있습니다',
    ])
    expect(buttons.map((button) => button.attributes('aria-pressed'))).toEqual(['true', 'false', 'false', 'false'])
    expect(buttons[0].find('svg').exists()).toBe(true)
    // The execute button is an icon of the same kind as read and edit.
    expect(buttons[1].find('svg').exists()).toBe(true)
    expect(buttons[1].classes()).toEqual(buttons[2].classes())
  })

  it('keeps the settings, the mention copy and the AI call in the more menu', async () => {
    const clipboard = clipboardFake()
    const { find, calls } = await mountPanel(smallChat())
    const more = find('conv-more-btn')
    expect(more.attributes('aria-label')).toBe('추가 메뉴')
    await more.trigger('click')
    // The settings item comes first in the DOM; only a narrow composer shows it.
    expect(find('conv-more-menu').findAll('[role="menuitem"]').map((item) => item.text())).toEqual(['⚙대화 설정', '⧉멘션 복사', '◆AI 호출'])
    await find('conv-copy-mention').trigger('click')
    await settle()
    expect(callsOf(calls, 'issueChatMention')).toContainEqual([A])
    expect(clipboard.writes).toEqual([`@mention ${A}`])
    expect(find('conv-more-menu').exists()).toBe(false)
  })
})
