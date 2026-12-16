import type { VueWrapper } from '@vue/test-utils'
import { beforeEach, describe, expect, it } from 'vitest'
import i18n from '@shared/i18n'
import TimelineActivity from '@/features/conversation/TimelineActivity.vue'
import { aiNotificationDetail, closeAiNotificationDetail } from '@/features/notifications/aiNotificationDetailWindow'
import { mountApp } from '@testkit/mount/mountApp'
import { settle } from '@testkit/time/settle'
import { drawDyingLines } from '@testkit/seed/features/conversation/dyingLayout'
import type { AiRunState, StatusActivity } from '@/features/conversation/types'

// The box under the no-reply badge: the clamped last message of a run, the measured count and the button that opens
// the existing detail window.
let wrapper: VueWrapper | null = null

beforeEach(() => {
  closeAiNotificationDetail()
})

const run = (lastMessage?: string): AiRunState => ({ runId: 'r1', status: 'finished', endReason: 'exited', outcome: 'none', exitCode: 0,
  docRef: 'p.m.0001.0002-CH', providerName: 'Claude (AG)', finishedAt: '2026-11-28T00:00:00Z', ...(lastMessage ? { lastMessage } : {}) })
const line = (code: string, lastMessage?: string): StatusActivity => ({
  kind: 'status', id: 'local-status-run:c:r1:result', chatId: 'p.m.0001.0002-CH', runId: 'r1', runResult: run(lastMessage),
  createdAt: null, tone: 'warning', code, text: null,
})
const find = (sel: string) => wrapper!.find(`[data-test="${sel}"]`)

interface Layout {
  rowsOf: (index: number) => number[]
  rightOf?: (index: number) => number
}

/** Mounts the status line; with a layout, the screen boxes are drawn and the line measures itself again. */
async function mountLine(code: string, lastMessage?: string, layout?: Layout) {
  wrapper = (await mountApp(TimelineActivity, { props: { activity: line(code, lastMessage) } })).wrapper
  await settle()
  if (layout) {
    drawDyingLines(wrapper.element, layout.rowsOf, layout.rightOf)
    await wrapper.setProps({ activity: line(code, lastMessage) })
    await settle()
  }
}

describe('box under the no-reply badge', () => {
  it('shows the head, the clamped text, the measured count and the open button, which opens the existing detail window', async () => {
    await mountLine('run_no_reply', 'a\nb\nc\nd\ne', { rowsOf: (i) => [i] })
    expect(find('tl-status').exists()).toBe(true)
    expect(find('tl-dying').text()).toContain('마지막 메세지 · 대화에 등록되지 않음')
    expect(find('tl-dying-text').text()).toBe('a b c d e')
    expect(find('tl-dying-more').text()).toBe('… 외 2줄')
    await find('tl-dying-open').trigger('click')
    expect(aiNotificationDetail.value).toMatchObject({ run_id: 'r1', doc_ref: 'p.m.0001.0002-CH', provider_name: 'Claude (AG)' })
  })

  it('shows no count when four short lines fit on one screen line', async () => {
    await mountLine('run_no_reply', 'a\nb\nc\nd', { rowsOf: () => [0] })
    expect(find('tl-dying-more').exists()).toBe(false)
  })

  it('counts one long line folded past the third screen line', async () => {
    await mountLine('run_no_reply', '긴 한 줄', { rowsOf: () => [0, 1, 2, 3] })
    expect(find('tl-dying-more').text()).toBe('… 외 1줄')
  })

  it('counts the third line when the ellipsis covers its end', async () => {
    await mountLine('run_no_reply', 'a\nb\nc\nd', { rowsOf: (i) => [i], rightOf: (i) => (i === 2 ? 198 : 40) })
    expect(find('tl-dying-more').text()).toBe('… 외 2줄')
  })

  it('keeps the button for a short message, without a count', async () => {
    await mountLine('run_no_reply', '한 줄')
    expect(find('tl-dying-more').exists()).toBe(false)
    expect(find('tl-dying-open').exists()).toBe(true)
  })

  it('leaves the badge alone without a message (empty, marks only, or not a remote CLI run) and on other lines', async () => {
    await mountLine('run_no_reply')
    expect(find('tl-status').exists()).toBe(true)
    expect(find('tl-dying').exists()).toBe(false)
    wrapper!.unmount()
    await mountLine('run_no_reply', '```\n```')
    expect(find('tl-dying').exists()).toBe(false)
    wrapper!.unmount()
    await mountLine('run_failed', 'x')
    expect(find('tl-dying').exists()).toBe(false)
  })

  it.each(['ja', 'en'])('has the %s wording', async (locale) => {
    await mountLine('run_no_reply')
    for (const key of ['dying_title', 'dying_more', 'dying_open', 'dying_work_folder']) {
      expect(i18n.global.te(`gui.conversation.status.${key}`, locale)).toBe(true)
    }
  })
})
