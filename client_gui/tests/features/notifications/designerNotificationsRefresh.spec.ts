import { describe, expect, it } from 'vitest'
import { apiFake } from '@testkit/network/apiFake'
import { serverError } from '@testkit/network/httpErrors'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import {
  activeRunsBody,
  noActiveRuns,
  serveNotifications,
} from '@testkit/seed/features/notifications/notificationReplies'
import { openNotifications, readCount, sendProjectEvent } from '@testkit/seed/features/notifications/notificationScreen'

const ACTIVE = 'GET /api/v1/ai-invoke/active-all'
// One refresh reads the runs, the feed, the open questions and the waiting merges.
const READS_PER_REFRESH = 4

describe('notification refresh', () => {
  it('announces loading only initially and preserves rows during polling and event refresh', async () => {
    const clock = fakeClock()
    const initial = apiFake.hold()
    serveNotifications({ active: initial.reply })
    const { wrapper: w, events } = await openNotifications()
    expect(w.get('[role="status"]').text()).toContain('불러오는 중')
    await w.get('#notification-tab-ai').trigger('click')
    expect(w.text()).not.toContain('AI 알림이 없습니다.')

    initial.release(apiFake.ok(activeRunsBody))
    await settle(2)
    expect(w.find('[role="status"]').exists()).toBe(false)
    expect(w.findAll('[data-test="notification-ai"]')).toHaveLength(1)

    for (const signal of ['poll', 'event']) {
      const pending = apiFake.hold()
      apiFake.on(ACTIVE, pending.reply)
      if (signal === 'poll') await clock.advance(5000)
      else sendProjectEvent(events, 'group_view_refresh')
      await settle()
      expect(w.find('[role="status"]').exists()).toBe(false)
      expect(w.get('[role="tabpanel"]').attributes('aria-busy')).toBe('true')
      expect(w.findAll('[data-test="notification-ai"]')).toHaveLength(1)
      pending.release(apiFake.ok(activeRunsBody))
      await settle(2)
    }
  })

  it.each(['event', 'stop'] as const)('replays a %s signal received during an active read exactly once', async (signal) => {
    serveNotifications()
    apiFake.on('POST /api/v1/ai-invoke/:id/cancel', apiFake.ok({ ok: true }))
    const { wrapper: w, events } = await openNotifications()
    const pending = apiFake.hold()
    apiFake.on(ACTIVE, pending.reply)
    sendProjectEvent(events, 'group_view_refresh')
    await settle()
    const count = readCount()

    if (signal === 'stop') {
      await w.findAll('[data-test="notification-run"]')[0]!.findAll('button')[1]!.trigger('click')
      await settle()
      expect(apiFake.requests.filter((request) => request.method === 'POST')).toHaveLength(1)
    } else {
      sendProjectEvent(events, 'group_view_refresh')
      sendProjectEvent(events, 'group_view_refresh')
    }
    expect(readCount()).toBe(count)

    apiFake.on(ACTIVE, apiFake.ok(noActiveRuns))
    pending.release(apiFake.ok(activeRunsBody))
    await settle(3)
    expect(readCount()).toBe(count + READS_PER_REFRESH)
    expect(w.findAll('[data-test="notification-run"]')).toHaveLength(0)
    expect(w.text()).toContain('실행·대기·결과 회수 중인 작업이 없습니다.')
  })

  it('shows no question list when it could not be read from the start', async () => {
    const clock = fakeClock()
    serveNotifications({ questions: serverError() })
    const { wrapper: w } = await openNotifications()
    await w.get('#notification-tab-questions').trigger('click')
    await clock.advance(5000)
    await settle(2)
    expect(w.get('[role="alert"]').exists()).toBe(true)
    expect(w.get('[role="tabpanel"]').findAll('ul, [data-test="notification-question"]')).toHaveLength(0)
    expect(w.text()).not.toContain('답변 대기 질문이 없습니다.')
  })

  it('does not replay a queued refresh after unmount', async () => {
    const pending = apiFake.hold()
    serveNotifications({ active: pending.reply })
    const { wrapper: w, events } = await openNotifications()
    sendProjectEvent(events, 'group_view_refresh')
    w.unmount()
    pending.release(apiFake.ok(activeRunsBody))
    await settle(2)
    expect(readCount()).toBe(READS_PER_REFRESH)
  })

  it('keeps the lists over a project switch, follows the open project only and stops its subscription on unmount', async () => {
    serveNotifications()
    const { wrapper: w, events } = await openNotifications()
    const before = readCount()
    await w.setProps({ projectId: 'other' })
    await settle(2)
    expect(w.findAll('[data-test="notification-run"]')).toHaveLength(2)
    expect(readCount()).toBe(before)
    expect(events.connections.map((connection) => connection.closed)).toEqual([true, false])

    w.unmount()
    expect(events.connections.map((connection) => connection.closed)).toEqual([true, true])
  })

  it('requeries on project events and polls only while open', async () => {
    const clock = fakeClock()
    serveNotifications()
    const { wrapper: w, events } = await openNotifications()
    const before = readCount()

    sendProjectEvent(events, 'group_view_refresh')
    await settle(2)
    expect(readCount()).toBe(before + READS_PER_REFRESH)
    await clock.advance(5000)
    await settle(2)
    expect(readCount()).toBe(before + 2 * READS_PER_REFRESH)

    w.unmount()
    await clock.advance(10000)
    expect(readCount()).toBe(before + 2 * READS_PER_REFRESH)
  })
})
