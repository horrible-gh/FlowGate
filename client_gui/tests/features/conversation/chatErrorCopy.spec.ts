import { DOMWrapper } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import CommandDetailWindow from '@/features/conversation/CommandDetailWindow.vue'
import ConversationTimeline from '@/features/conversation/ConversationTimeline.vue'
import TimelineActivity from '@/features/conversation/TimelineActivity.vue'
import { buildTimeline, type TimelineItem } from '@/features/conversation/timeline'
import type { CommandRequestActivity, TimelineActivityEntry } from '@/features/conversation/types'
import { clipboardFake } from '@testkit/browser/clipboardFake'
import { mountApp } from '@testkit/mount/mountApp'
import { settle } from '@testkit/time/settle'

const COPY = '[data-test="tl-command-copy"]'

async function mountDetail(command: CommandRequestActivity) {
  await mountApp(CommandDetailWindow, { props: { command, number: 1, errorFirst: true, requestVersion: 1 } })
  await settle()
  return new DOMWrapper(document.body)
}

async function mountActivity(activity: TimelineActivityEntry) {
  const { wrapper } = await mountApp(TimelineActivity, { props: { activity } })
  return wrapper
}

describe('copy of error lines and failed commands', () => {
  it('an error line copies its whole text with the message copy feedback', async () => {
    const clipboard = clipboardFake()
    const detail = 'remote_agent_no_response: not_claimed\nsecond line /very/long/path/of/the/job'
    const w = await mountActivity({ kind: 'status', id: 's1', createdAt: '2026-10-06T08:04:00Z', tone: 'danger', code: 'run_no_reply', text: detail })
    const button = w.get('[data-test="tl-status-copy"]')
    expect(button.attributes('aria-label')).toBe('원문 복사')
    await button.trigger('click')
    await settle()
    expect(clipboard.writes).toEqual([`AI 호출이 답변 없이 끝났습니다 (${detail})`])
    expect(w.get('[data-test="tl-status-copy"]').attributes('data-state')).toBe('done')
  })

  it('a recorded chat error keeps its notice wording and copies it', async () => {
    const clipboard = clipboardFake()
    const w = await mountActivity({ kind: 'status', id: 'chat-error:e', createdAt: null, tone: 'danger', code: 'send_failed', text: 'corrupted body', chatError: true })
    expect(w.get('[data-test="tl-status"]').text()).toContain('메시지를 보내지 못했습니다 (corrupted body)')
    await w.get('[data-test="tl-status-copy"]').trigger('click')
    await settle()
    expect(clipboard.writes).toEqual(['메시지를 보내지 못했습니다 (corrupted body)'])
  })

  it('a failed copy says so', async () => {
    const clipboard = clipboardFake()
    clipboard.rejectNext()
    const w = await mountActivity({ kind: 'status', id: 's2', createdAt: null, tone: 'warning', code: 'run_result_unconfirmed', text: null })
    await w.get('[data-test="tl-status-copy"]').trigger('click')
    await settle()
    expect(w.get('[data-test="tl-status-copy"]').attributes('data-state')).toBe('failed')
  })

  it('the detail window of a failed command copies the command, its path, the reason and its output', async () => {
    const clipboard = clipboardFake()
    const failed: CommandRequestActivity = { kind: 'command', id: 'c1', createdAt: null, command: 'pytest -q server/tests', cwd: 'server',
      state: 'failed', exitCode: 2, errorCode: null, startedAt: '2026-10-06T08:04:00Z', stderr: 'E   AssertionError: boom', stdout: '1 failed' }
    const body = await mountDetail(failed)
    await body.get(COPY).trigger('click')
    await settle()
    expect(body.get(COPY).attributes('data-state')).toBe('done')
    const text = clipboard.writes[0]
    expect(text).toContain('pytest -q server/tests')
    expect(text).toContain('server')
    expect(text).toContain('2')
    expect(text).toContain('E   AssertionError: boom')
    expect(text).toContain('1 failed')
  })

  it('the detail window of a succeeded command has no copy', async () => {
    const body = await mountDetail({ kind: 'command', id: 'c2', createdAt: null, command: 'ls', state: 'succeeded', exitCode: 0, startedAt: '2026-10-06T08:04:00Z' })
    expect(body.find('[data-test="tl-command-detail"]').exists()).toBe(true)
    expect(body.find(COPY).exists()).toBe(false)
  })

  it('every error line has its own copy', async () => {
    const items: TimelineItem[] = buildTimeline([], [
      { kind: 'status', id: 'e1', createdAt: '2026-10-06T08:00:00Z', tone: 'danger', code: 'send_failed', text: 'one', chatError: true },
      { kind: 'status', id: 'e2', createdAt: '2026-10-06T08:01:00Z', tone: 'danger', code: 'invoke_failed', text: 'two', chatError: true },
    ], [])
    const { wrapper } = await mountApp(ConversationTimeline, {
      props: { items, status: 'ready', hasMoreBefore: false, loadingOlder: false, deciding: [], emptyText: '', chatId: 'c' },
    })
    expect(wrapper.findAll('[data-test="tl-status-copy"]')).toHaveLength(2)
  })
})
