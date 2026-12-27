import { describe, expect, it } from 'vitest'
import { clipboardFake } from '@testkit/browser/clipboardFake'
import { execCommandFake } from '@testkit/seed/core/interaction/clipboardCopy'
import { conversationRequestError } from '@testkit/seed/features/conversation/conversationSourceFake'
import { PANEL_CHAT_A as A, panelChats } from '@testkit/seed/features/conversation/panelChatData'
import { callsOf, mountPanel } from '@testkit/seed/features/conversation/panelMount'
import { settle } from '@testkit/time/settle'

const draftKey = `flowgate.user.guest.chat.drafts.${A}`

describe('sending a message', () => {
  it('sends a message, clears the draft and keeps earlier activities above it', async () => {
    const { find, calls } = await mountPanel(panelChats())
    const input = find('conv-input')
    await input.setValue('그대로 두고 다음 수정만 진행해.')
    expect(localStorage.getItem(draftKey)).toBe('그대로 두고 다음 수정만 진행해.')
    await find('conv-composer').trigger('submit')
    await settle()
    expect(callsOf(calls, 'postTurn')).toContainEqual([A, expect.objectContaining({ body: '그대로 두고 다음 수정만 진행해.' })])
    expect((input.element as HTMLTextAreaElement).value).toBe('')
    expect(localStorage.getItem(draftKey)).toBeNull()
    const order = find('conv-log').findAll('[data-test="tl-message"], [data-test="tl-change"], [data-test="tl-commands"]').map((node) => node.attributes('data-test'))
    expect(order.at(-1)).toBe('tl-message')
    expect(order.indexOf('tl-change')).toBeLessThan(order.length - 1)
  })

  it('keeps the draft and offers a retry when sending fails', async () => {
    const { find, wrapper } = await mountPanel(panelChats(), {}, {
      postTurn: async () => { throw conversationRequestError(422, 'nope') },
    })
    const input = find('conv-input')
    await input.setValue('hello')
    await find('conv-composer').trigger('submit')
    await settle()
    expect((input.element as HTMLTextAreaElement).value).toBe('hello')
    expect(find('tl-retry').exists()).toBe(true)
    // The failure is a line of the timeline, not the notice above the composer.
    expect(find('conv-notice').exists()).toBe(false)
    expect(wrapper.get('[data-test="tl-status"][data-code="send_failed"]').text()).toContain('메시지를 보내지 못했습니다')
  })

  it('selects the AI, calls it and turns the send button into stop while it runs', async () => {
    const { find, findAll, calls } = await mountPanel(panelChats({ runs: { 'run-1': ['running'] } }))
    expect(find('conv-provider-name').text()).toBe('Opus 5')
    await find('conv-provider-btn').trigger('click')
    await findAll('conv-provider-option')[1].trigger('click')
    expect(find('conv-provider-name').text()).toBe('Sonnet 5')
    await find('conv-more-btn').trigger('click')
    await find('conv-invoke-ai').trigger('click')
    await settle()
    expect(callsOf(calls, 'startChatRun')).toContainEqual([A, 'sonnet', expect.any(String), expect.any(String), 'read_only'])
    const send = find('conv-send')
    expect(send.classes()).toContain('is-stop')
    expect(send.attributes('aria-label')).toBe('AI 호출 중지')
    await send.trigger('click')
    await settle()
    expect(callsOf(calls, 'cancelRun')).toContainEqual(['run-1'])
    // No "AI run started" line in the timeline.
    expect(findAll('tl-status').map((status) => status.text()).join(' ')).not.toContain('AI 호출을 시작했습니다')
  })
})

describe('copying the chat mention', () => {
  it('copies the chat mention and falls back to an inline manual copy', async () => {
    const clipboard = clipboardFake()
    execCommandFake(false)
    const { find, calls } = await mountPanel(panelChats())
    await find('conv-more-btn').trigger('click')
    await find('conv-copy-mention').trigger('click')
    await settle()
    expect(callsOf(calls, 'issueChatMention')).toContainEqual([A])
    expect(clipboard.writes).toEqual([`@mention ${A}`])
    expect(find('conv-notice').text()).toContain('멘션을 복사했습니다')

    // The browser refuses the copy: the text is offered for a manual copy.
    clipboard.rejectNext()
    await find('conv-more-btn').trigger('click')
    await find('conv-copy-mention').trigger('click')
    await settle()
    const manual = find('conv-manual-copy')
    expect((manual.find('textarea').element as HTMLTextAreaElement).value).toBe(`@mention ${A}`)
    await find('conv-manual-copy-again').trigger('click')
    await settle()
    expect(clipboard.writes).toEqual([`@mention ${A}`, `@mention ${A}`])
    expect(find('conv-manual-copy').exists()).toBe(false)
  })
})