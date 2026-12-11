// v02test.0074 card 1, panel side: the panel hands the Flow-level waiting count from its container down to the composer.
import { describe, expect, it } from 'vitest'
import { settle } from '@testkit/time/settle'
import { mountPanel } from '@testkit/seed/features/conversation/panelMount'
import { conversationTurn } from '@testkit/seed/features/conversation/conversationSourceFake'
import { toAttachmentActivity, toAttachmentGroups } from '@/features/conversation/chatActivityApi'

const CHAT = 'p.m.0001.0002-CH'
const OTHER = 'p.m.0001.0003-CH'
const row = (id: string, status: string) => ({ request_id: id, status, filename: `${id}.md`, size: 1, ai_run_id: 'run-1' })
const activityOf = (rows: ReturnType<typeof row>[]) => {
  const [group] = toAttachmentGroups([{ id: 'run-1', run_id: 'run-1', anchor_seq: 2, anchor_position: 'after', anchor_state: 'reply', pending: 0, requests: rows }])
  return toAttachmentActivity(group)
}

// two chats of the same Flow: the open one holds `rows`, the other one holds `otherRows`.
const mountWith = (rows: ReturnType<typeof row>[], props: Record<string, unknown> = {}, otherRows: ReturnType<typeof row>[] = []) => mountPanel({
  chats: [
    { id: CHAT, title: '첨부', updatedAt: '2026-10-06T08:00:00Z' },
    { id: OTHER, title: '다른 대화', updatedAt: '2026-10-06T07:00:00Z' },
  ],
  turns: {
    [CHAT]: [conversationTurn(1, 'user', '파일 줘', '2026-10-06T08:02:00Z'), conversationTurn(2, 'ai', '드렸습니다', '2026-10-06T08:03:00Z')],
    [OTHER]: [conversationTurn(1, 'user', '다른 일', '2026-10-06T07:02:00Z'), conversationTurn(2, 'ai', '네', '2026-10-06T07:03:00Z')],
  },
  activities: { [CHAT]: [activityOf(rows)], [OTHER]: [activityOf(otherRows)] },
}, props)

describe('panel: the badge count and the toggle', () => {
  it('shows the Flow-level count the container hands in', async () => {
    const panel = await mountWith([], { attachmentsPending: 4 })
    expect(panel.wrapper.findComponent({ name: 'ConversationComposer' }).props('attachmentsPending')).toBe(4)
    expect(panel.find('conv-attachments-badge').text()).toBe('4')
    expect(panel.find('conv-attachments').attributes('aria-label')).toBe('첨부파일 · 승인 대기 4건')
  })

  it('shows no badge when the container reports nothing waiting', async () => {
    const panel = await mountWith([row('c', 'approved')])
    expect(panel.wrapper.findComponent({ name: 'ConversationComposer' }).props('attachmentsPending')).toBe(0)
    expect(panel.find('conv-attachments-badge').exists()).toBe(false)
  })

  it('takes the badge from the container, not from the waiting rows of the open chat', async () => {
    const panel = await mountWith([row('a', 'pending'), row('b', 'approving')], { attachmentsPending: 0 })
    expect(panel.find('conv-attachments-badge').exists()).toBe(false)
    await panel.wrapper.setProps({ attachmentsPending: 7 })
    expect(panel.find('conv-attachments-badge').text()).toBe('7')
  })

  it('keeps the container count when the user opens another chat of the Flow', async () => {
    // the open chat has nothing waiting; the container reports the Flow's 3 waiting requests, one of them in the other chat.
    const panel = await mountWith([row('c', 'approved')], { attachmentsPending: 3 }, [row('x', 'pending')])
    expect(panel.find('conv-attachments-badge').text()).toBe('3')
    await panel.find('conv-list-btn').trigger('click')
    await panel.wrapper.get(`[data-test="conv-list-item"][data-chat-id="${OTHER}"]`).trigger('click')
    await settle(3)
    expect(panel.find('conv-attachments-badge').text()).toBe('3')
    await panel.find('conv-list-btn').trigger('click')
    await panel.wrapper.get(`[data-test="conv-list-item"][data-chat-id="${CHAT}"]`).trigger('click')
    await settle(3)
    expect(panel.find('conv-attachments-badge').text()).toBe('3')
  })

  it('hands the open state down and passes the toggle up to the container', async () => {
    const panel = await mountWith([], { attachmentsOpen: true })
    expect(panel.wrapper.findComponent({ name: 'ConversationComposer' }).props('attachmentsOpen')).toBe(true)
    await panel.find('conv-attachments').trigger('click')
    expect(panel.wrapper.emitted('toggle-attachments')).toHaveLength(1)
  })
})
