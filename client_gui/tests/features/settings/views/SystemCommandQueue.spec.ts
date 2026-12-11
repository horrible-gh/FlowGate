import type { VueWrapper } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import { registerAppMessages } from '@/app/i18n'
import i18n from '@shared/i18n'
import SystemCommandSettingsView from '@/features/settings/views/SystemCommandSettingsView.vue'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake } from '@testkit/network/apiFake'
import { serverError } from '@testkit/network/httpErrors'
import {
  FORCE_END, LIMITS_STATUS, queueItem, serveCommandLimits, status, withQueue,
} from '@testkit/seed/features/settings/views/commandLimitsReplies'
import { fakeClock } from '@testkit/time/fakeClock'
import { waitUntil } from '@testkit/time/waitUntil'

// The test-card line of the limit table and the waiting and running list of the execution queue, read from the status only.

// The screen reads the running and waiting counts again on this tick while it is open.
const STATUS_TICK_MS = 5000

async function screen(): Promise<VueWrapper> {
  const { wrapper } = await mountApp(SystemCommandSettingsView, {
    route: '/',
    stubs: { SettingsShell: { template: '<div><slot /></div>' }, SettingsSubnav: true },
  })
  await waitUntil(() => wrapper.find('[data-card="queue"]').exists())
  return wrapper
}

const queueRowsOf = (w: VueWrapper) => w.findAll('[data-testid="queue-table"] tbody tr')

describe('command execution screen queue list', () => {
  it('the limit table has a test card line with its own limits', async () => {
    serveCommandLimits()
    const w = await screen()
    const test = w.get('tr[data-line="test"]')
    expect(test.text()).toContain('테스트카드')
    expect((test.get('[data-setting="command_test_cpu"] input').element as HTMLInputElement).value).toBe('2')
    expect((test.get('[data-setting="command_test_ram_mb"] input').element as HTMLInputElement).value).toBe('3')
    expect(test.get('[data-testid="concurrency-state"]').text()).toBe('한 번에 하나')
  })

  it('an empty queue says so in one line', async () => {
    serveCommandLimits()
    const w = await screen()
    expect(w.get('[data-testid="queue-empty"]').text()).toBe('대기·실행 중인 명령 없음')
    expect(w.find('[data-testid="queue-table"]').exists()).toBe(false)
  })

  it('lists waiting and running requests of every line, oldest first, from the status only', async () => {
    serveCommandLimits(undefined, withQueue({
      ai: { running: [queueItem('cr_1', 'ai', 'running', '2026-12-03T14:30:00+09:00', '2026-12-03T14:30:01+09:00', 'pytest -q tests/x.py')],
        waiting: [queueItem('cr_3', 'ai', 'queued', '2026-12-03T14:30:20+09:00')] },
      test: { running: [], waiting: [queueItem('cr_2', 'test', 'queued', '2026-12-03T14:30:10+09:00', null, null)] },
    }))
    const w = await screen()
    const rows = queueRowsOf(w)
    expect(rows.map((r) => r.attributes('data-request'))).toEqual(['cr_1', 'cr_2', 'cr_3'])
    expect(rows.map((r) => r.attributes('data-status'))).toEqual(['running', 'queued', 'queued'])
    expect(rows[0].findAll('td')[0].text()).toBe('AI 명령')
    expect(rows[0].get('[data-testid="queue-summary"]').text()).toBe('pytest -q tests/x.py')
    expect(rows[0].get('[data-testid="queue-status"]').text()).toBe('실행 중')
    expect(rows[0].get('[data-testid="queue-started"]').text()).not.toBe('—')
    expect(rows[1].findAll('td')[0].text()).toBe('테스트카드')
    expect(rows[1].get('[data-testid="queue-summary"]').text()).toBe('—')
    expect(rows[1].get('[data-testid="queue-status"]').text()).toBe('대기')
    expect(rows[1].get('[data-testid="queue-started"]').text()).toBe('—')
    expect(w.find('[data-testid="queue-empty"]').exists()).toBe(false)
  })

  it('a status without queue lists from an older server reads as an empty queue', async () => {
    const base = status()
    serveCommandLimits(undefined, { ...base, lines: base.lines.map(({ queue: _queue, ...rest }) => rest) })
    const w = await screen()
    expect(w.get('[data-testid="queue-empty"]').exists()).toBe(true)
  })

  it('the list follows the next status read', async () => {
    const clock = fakeClock()
    serveCommandLimits()
    const w = await screen()
    expect(w.find('[data-testid="queue-empty"]').exists()).toBe(true)
    apiFake.on(LIMITS_STATUS, apiFake.ok(withQueue({ card: { running: [], waiting: [queueItem('cr_9', 'card', 'queued', '2026-12-03T14:31:00+09:00')] } })))
    await clock.advance(STATUS_TICK_MS)
    await waitUntil(() => queueRowsOf(w).length === 1)
    expect(queueRowsOf(w)).toHaveLength(1)
  })

  it('force end ends the row at once, with no confirmation and no message', async () => {
    const stuck = withQueue({
      selfcheck: { running: [queueItem('scr_1', 'selfcheck', 'running', '2026-11-28T10:00:00+09:00', '2026-11-28T10:00:01+09:00')], waiting: [] },
      ai: { running: [queueItem('cr_1', 'ai', 'running', '2026-12-03T14:30:00+09:00', '2026-12-03T14:30:01+09:00')], waiting: [] },
    })
    serveCommandLimits(undefined, stuck)
    const answer = apiFake.hold()
    const end = apiFake.on(FORCE_END, answer.reply)
    const w = await screen()
    const row = w.get('tr[data-request="scr_1"]')
    expect(row.get('[data-testid="queue-force-end"]').text()).toBe('강제종료')
    apiFake.on(LIMITS_STATUS, apiFake.ok(withQueue({ ai: stuck.lines.find((l) => l.line === 'ai')!.queue! })))
    await row.get('[data-testid="queue-force-end"]').trigger('click')
    // gone before the answer
    expect(w.find('tr[data-request="scr_1"]').exists()).toBe(false)
    answer.release(apiFake.ok({ ended: true }))
    await waitUntil(() => expect(queueRowsOf(w).map((r) => r.attributes('data-request'))).toEqual(['cr_1']))
    expect(end.requests.map((r) => r.path)).toEqual(['/api/v1/system/command-limits/queue/selfcheck/scr_1/force-end'])
    expect(document.body.querySelector('[role="dialog"], [role="alert"], [role="status"]')).toBeNull()
  })

  it('a refused force end shows the row again on the next read', async () => {
    serveCommandLimits(undefined, withQueue({ ai: { running: [queueItem('cr_1', 'ai', 'running', '2026-12-03T14:30:00+09:00')], waiting: [] } }))
    const end = apiFake.on(FORCE_END, serverError())
    const w = await screen()
    await w.get('tr[data-request="cr_1"] [data-testid="queue-force-end"]').trigger('click')
    await waitUntil(() => expect(end.requests).toHaveLength(1))
    await waitUntil(() => w.find('tr[data-request="cr_1"]').exists())
    expect(w.find('tr[data-request="cr_1"]').exists()).toBe(true)
  })

  it('the queue messages exist in ko, en and ja', () => {
    registerAppMessages(i18n)
    for (const locale of ['ko', 'en', 'ja']) {
      for (const key of ['title', 'summary', 'status', 'enqueued', 'started', 'queued', 'running', 'empty', 'force_end']) {
        expect(i18n.global.te(`gui.settings.commands.queue.${key}`, locale), `${locale} ${key}`).toBe(true)
      }
    }
  })
})
