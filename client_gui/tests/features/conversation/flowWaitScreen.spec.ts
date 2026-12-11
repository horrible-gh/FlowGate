import { describe, expect, it } from 'vitest'
import ConversationHeader from '@/features/conversation/ConversationHeader.vue'
import TimelineActivity from '@/features/conversation/TimelineActivity.vue'
import TimelineMessage from '@/features/conversation/TimelineMessage.vue'
import { toTurn } from '@/features/conversation/api'
import en from '@/app/i18n/en'
import ja from '@/app/i18n/ja'
import ko from '@/app/i18n/ko'
import { conversationTurn as turn } from '@testkit/seed/features/conversation/conversationSourceFake'
import { FU_CHAT_A } from '@testkit/seed/features/conversation/followUpRig'
import { mountApp } from '@testkit/mount/mountApp'

describe('«Read while card runs», the wait line and the header', () => {
  it('the turn carries observed_during_card_run (an AI answer of a read chat during a card run)', () => {
    expect(toTurn({ seq: 5, speaker: 'ai', body: 'x', observed_during_card_run: true }).observedDuringCardRun).toBe(true)
    expect(toTurn({ seq: 5, speaker: 'ai', body: 'x', observed_during_card_run: false }).observedDuringCardRun).toBeUndefined()
    expect(toTurn({ seq: 5, speaker: 'ai', body: 'x' }).observedDuringCardRun).toBeUndefined()
  })

  it('an AI answer marked so shows the badge with its explanation; others do not', async () => {
    const marked = await mountApp(TimelineMessage, {
      props: { turn: turn(5, 'ai', 'still adding tests', '2026-11-22T01:41:00Z', { observedDuringCardRun: true, displayName: 'Opus' }) },
    })
    const badge = marked.wrapper.find('[data-test="tl-seen-during-run"]')
    expect(badge.exists()).toBe(true)
    expect(badge.text()).toBe('카드 실행 중 조회')
    expect(badge.attributes('title')).toContain('카드가 고치는 중인 파일')
    const plain = await mountApp(TimelineMessage, {
      props: { turn: turn(6, 'ai', 'answer', '2026-11-22T01:42:00Z') },
    })
    expect(plain.wrapper.find('[data-test="tl-seen-during-run"]').exists()).toBe(false)
    const user = await mountApp(TimelineMessage, {
      props: { turn: turn(7, 'user', 'q', '2026-11-22T01:42:00Z', { observedDuringCardRun: true }) },
    })
    expect(user.wrapper.find('[data-test="tl-seen-during-run"]').exists()).toBe(false)
  })

  it('the wait line says «Reply after card finishes» with its count and a [Stop] that emits cancel-wait', async () => {
    const { wrapper } = await mountApp(TimelineActivity, {
      props: { activity: { kind: 'status', id: 'local-status-follow-up', chatId: FU_CHAT_A, createdAt: null, tone: 'info', code: 'follow_up_flow_waiting', text: '2' } },
    })
    expect(wrapper.text()).toContain('카드 종료 후 답변 · 2개')
    expect(wrapper.find('[data-test="tl-flow-wait"]').exists()).toBe(true)
    // no copy button: it is no error line; no [멈추고 재답변]: there is no answer to stop.
    expect(wrapper.find('[data-test="tl-status-copy"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="tl-reply-now"]').exists()).toBe(false)
    await wrapper.find('[data-test="tl-flow-wait-cancel"]').trigger('click')
    expect(wrapper.emitted('cancel-wait')).toHaveLength(1)
  })

  it('a read-only screen has no [Stop] on the wait line', async () => {
    const { wrapper } = await mountApp(TimelineActivity, {
      props: { readOnly: true, activity: { kind: 'status', id: 'x', chatId: FU_CHAT_A, createdAt: null, tone: 'info', code: 'follow_up_flow_waiting', text: null } },
    })
    expect(wrapper.text()).toContain('카드 종료 후 답변')
    expect(wrapper.find('[data-test="tl-flow-wait-cancel"]').exists()).toBe(false)
  })

  it('the header tells «Flow running» and «Chat invocation running» apart', async () => {
    const base = { chats: [], chatsStatus: 'ready', activeChat: null, hasScope: true, creating: false, renaming: false, title: 'Chat' }
    const both = await mountApp(ConversationHeader, { props: { ...base, flowRunning: true, chatRunning: true } })
    expect(both.wrapper.find('[data-test="conv-flow-running"]').text()).toBe('플로우 실행 중')
    expect(both.wrapper.find('[data-test="conv-chat-running"]').text()).toBe('채팅 호출 중')
    const flowOnly = await mountApp(ConversationHeader, { props: { ...base, flowRunning: true, chatRunning: false } })
    expect(flowOnly.wrapper.find('[data-test="conv-flow-running"]').exists()).toBe(true)
    expect(flowOnly.wrapper.find('[data-test="conv-chat-running"]').exists()).toBe(false)
    const none = await mountApp(ConversationHeader, { props: base })
    expect(none.wrapper.find('[data-test="conv-flow-running"]').exists()).toBe(false)
    expect(none.wrapper.find('[data-test="conv-chat-running"]').exists()).toBe(false)
  })

  it('the new words exist in ko / en / ja', () => {
    for (const messages of [ko, en, ja] as Array<Record<string, any>>) {
      const conv = messages.conversation
      expect(conv.status.follow_up_flow_waiting).toBeTruthy()
      expect(conv.status.follow_up_flow_cancel).toBeTruthy()
      expect(conv.status.follow_up_flow_cancel_title).toBeTruthy()
      expect(conv.message.seen_during_card_run).toBeTruthy()
      expect(conv.message.seen_during_card_run_title).toBeTruthy()
      expect(conv.header.flow_running).toBeTruthy()
      expect(conv.header.chat_running).toBeTruthy()
    }
  })
})
