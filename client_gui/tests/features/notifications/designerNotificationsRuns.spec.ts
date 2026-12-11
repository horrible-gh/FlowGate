import type { VueWrapper } from '@vue/test-utils'
import { beforeEach, describe, expect, it } from 'vitest'
import { documentWindowList } from '@/features/documentWindow/documentWindows'
import { apiFake } from '@testkit/network/apiFake'
import { serverError } from '@testkit/network/httpErrors'
import { settle } from '@testkit/time/settle'
import { liveRun, serveNotifications } from '@testkit/seed/features/notifications/notificationReplies'
import {
  openNotifications,
  requestsTo,
  resetNotificationScreens,
} from '@testkit/seed/features/notifications/notificationScreen'

const CANCEL = 'POST /api/v1/ai-invoke/:id/cancel'
const posts = () => apiFake.requests.filter((request) => request.method === 'POST')
const runRows = (w: VueWrapper) => w.findAll('[data-test="notification-run"]')

beforeEach(resetNotificationScreens)

describe('notification run list', () => {
  it('shows four running jobs and a capacity queue without counting retrieval', async () => {
    const phases = ['running', 'running', 'running', 'running', 'queued_capacity', 'retrieving']
    serveNotifications({
      active: apiFake.ok({ runs: phases.map((execution_phase, n) => ({ ...liveRun, run_id: `run-${n}`, execution_phase })), paused: [] }),
    })
    const { wrapper: w } = await openNotifications()
    expect(w.get('#notification-tab-runs').text()).toBe('실행 4')
    expect(runRows(w)).toHaveLength(6)
    expect(w.text()).toContain('대기 (Agent 자리 없음)')
    expect(w.text()).toContain('결과 회수 중')
  })

  it('shows exactly three tabs, current-project runs, progress, paused state and working document links', async () => {
    serveNotifications()
    const { wrapper: w } = await openNotifications()
    expect(w.findAll('[role="tab"]').map((tab) => tab.text())).toEqual(['실행 1', 'AI', '질의응답 1'])
    expect(w.text()).toContain('현재 프로젝트 Alpha')
    const rows = runRows(w)
    expect(rows).toHaveLength(2)
    expect(rows[0]!.text()).toContain('2 / 4')
    expect(rows[0]!.text()).toContain('Provider')
    expect(rows[1]!.text()).toContain('일시정지')
    expect(rows[1]!.findAll('button')[1]!.attributes('disabled')).toBeDefined()
    await rows[1]!.findAll('button')[1]!.trigger('click')
    expect(posts()).toEqual([])

    await rows[0]!.findAll('button')[0]!.trigger('click')
    expect(documentWindowList().map((win) => win.docId)).toEqual(['p.m.1.0001-T'])
    expect(requestsTo('/api/v1/projects/p/notifications')[0]!.query).toMatchObject({ limit: '50' })
  })

  it('sends the exact cancel request once while pending and waits for server status', async () => {
    serveNotifications()
    const cancel = apiFake.hold()
    apiFake.on(CANCEL, cancel.reply)
    const { wrapper: w } = await openNotifications()
    const stop = runRows(w)[0]!.findAll('button')[1]!
    await stop.trigger('click')
    await stop.trigger('click')
    expect(posts().map((request) => [request.path, request.body])).toEqual([['/api/v1/ai-invoke/run%2F1/cancel', {}]])
    expect(w.text()).toContain('실행 중')

    cancel.release(apiFake.ok({ ok: true }))
    await settle(2)
    expect(w.text()).toContain('실행 중')
    expect(stop.attributes('disabled')).toBeUndefined()
  })

  it('shows a cancel failure without removing the run', async () => {
    serveNotifications()
    apiFake.on(CANCEL, serverError())
    const { wrapper: w } = await openNotifications()
    await runRows(w)[0]!.findAll('button')[1]!.trigger('click')
    await settle(2)
    expect(w.get('[role="alert"]').text()).toContain('중지 요청에 실패')
    expect(runRows(w)).toHaveLength(2)
  })

  it.each(['cancelling', 'pause_requested'] as const)('blocks stop for %s and open without a document ID', async (status) => {
    serveNotifications({ active: apiFake.ok({ runs: [{ ...liveRun, status, doc_ref: null }], paused: [] }) })
    const { wrapper: w } = await openNotifications()
    for (const button of w.get('[data-test="notification-run"]').findAll('button')) {
      expect((button.element as HTMLButtonElement).disabled).toBe(true)
      await button.trigger('click')
    }
    expect(posts()).toEqual([])
    expect(documentWindowList()).toEqual([])
  })
})
