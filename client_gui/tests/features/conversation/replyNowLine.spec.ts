import { describe, expect, it } from 'vitest'
import ConversationTimeline from '@/features/conversation/ConversationTimeline.vue'
import TimelineActivity from '@/features/conversation/TimelineActivity.vue'
import type { TimelineItem } from '@/features/conversation/timeline'
import type { StatusActivity } from '@/features/conversation/types'
import { mountApp } from '@testkit/mount/mountApp'

// The follow-up line carries [멈추고 재답변] only while a message waits; in edit mode it warns that a stop can leave an edit half done.
const line = (code = 'follow_up_waiting'): StatusActivity => ({
  kind: 'status', id: 'local-status-follow-up', chatId: 'c1', createdAt: null, tone: 'info', code, text: '1',
})
const find = (wrapper: { find: (selector: string) => any }, sel: string) => wrapper.find(`[data-test="${sel}"]`)

describe('the follow-up line\'s button', () => {
  it('shows the waiting line with [Stop and reply again] and emits reply-now when pressed', async () => {
    const { wrapper } = await mountApp(TimelineActivity, { props: { activity: line(), replyNow: { stopping: false, editsFiles: false } } })
    expect(wrapper.text()).toContain('이어 답변 대기')
    const button = find(wrapper, 'tl-reply-now')
    expect(button.exists()).toBe(true)
    expect(button.text()).toBe('멈추고 재답변')
    expect(button.attributes('disabled')).toBeUndefined()
    await button.trigger('click')
    expect(wrapper.emitted('reply-now')).toHaveLength(1)
  })

  it('has no button without the replyNow prop (no waiting message) and none on another status line', async () => {
    const first = await mountApp(TimelineActivity, { props: { activity: line() } })
    expect(find(first.wrapper, 'tl-reply-now').exists()).toBe(false)
    first.wrapper.unmount()
    const second = await mountApp(TimelineActivity, {
      props: { activity: line('run_cancelled'), replyNow: { stopping: false, editsFiles: false } },
    })
    expect(find(second.wrapper, 'tl-reply-now').exists()).toBe(false)
  })

  it('while the stop is under way the button is disabled and says so (no second press)', async () => {
    const { wrapper } = await mountApp(TimelineActivity, { props: { activity: line(), replyNow: { stopping: true, editsFiles: false } } })
    const button = find(wrapper, 'tl-reply-now')
    expect(button.attributes('disabled')).toBeDefined()
    expect(button.text()).toBe('멈추는 중…')
    await button.trigger('click')
    expect(wrapper.emitted('reply-now')).toBeUndefined()
  })

  it('edit mode: the button carries 「Partial edits may remain」 as its hover text; read mode does not', async () => {
    const edit = await mountApp(TimelineActivity, { props: { activity: line(), replyNow: { stopping: false, editsFiles: true } } })
    expect(find(edit.wrapper, 'tl-reply-now').attributes('title')).toBe('하던 수정이 중간까지 남을 수 있음')
    expect(find(edit.wrapper, 'tl-reply-now-warning').text()).toBe('하던 수정이 중간까지 남을 수 있음')
    edit.wrapper.unmount()
    const read = await mountApp(TimelineActivity, { props: { activity: line(), replyNow: { stopping: false, editsFiles: false } } })
    expect(find(read.wrapper, 'tl-reply-now').attributes('title')).toBeUndefined()
    expect(find(read.wrapper, 'tl-reply-now-warning').exists()).toBe(false)
  })

  it('read-only viewers cannot press it', async () => {
    const { wrapper } = await mountApp(TimelineActivity, {
      props: { activity: line(), readOnly: true, replyNow: { stopping: false, editsFiles: false } },
    })
    expect(find(wrapper, 'tl-reply-now').attributes('disabled')).toBeDefined()
  })

  it('the timeline hands the state to the follow-up line only, and passes the press up', async () => {
    const items: TimelineItem[] = [
      { kind: 'status', key: 's1', activity: line('run_cancelled') },
      { kind: 'status', key: 's2', activity: line() },
    ]
    const { wrapper } = await mountApp(ConversationTimeline, {
      props: {
        items, status: 'ready', hasMoreBefore: false, loadingOlder: false, deciding: [], emptyText: '', chatId: 'c1',
        replyNow: { stopping: false, editsFiles: false },
      },
    })
    const buttons = wrapper.findAll('[data-test="tl-reply-now"]')
    expect(buttons).toHaveLength(1)
    await buttons[0].trigger('click')
    expect(wrapper.emitted('reply-now')).toHaveLength(1)
  })
})
