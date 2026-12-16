import { describe, expect, it } from 'vitest'
import i18n from '@shared/i18n'
import { apiFake } from '@testkit/network/apiFake'
import { serverError } from '@testkit/network/httpErrors'
import { settle } from '@testkit/time/settle'
import {
  alphaProject,
  emptyFeedBody,
  feedBody,
  finishedAiRun,
  liveRun,
  noActiveRuns,
  serveNotifications,
} from '@testkit/seed/features/notifications/notificationReplies'
import { openNotifications } from '@testkit/seed/features/notifications/notificationScreen'

const questionRows = (count: number) =>
  Array.from({ length: count }, (_, seq) => ({ doc_id: `p.m.${seq}.0001-T`, seq, title: 'Question', type_code: 'T' }))

describe('notification popover tabs', () => {
  it('shows all 120 snapshot rows and exact actionable tab counts independently of a 50-document feed', async () => {
    serveNotifications({ questions: apiFake.ok({ items: questionRows(120) }) })
    const { wrapper: w } = await openNotifications()
    expect(w.get('#notification-tab-runs').text()).toBe('실행 1')
    expect(w.get('#notification-tab-questions').text()).toBe('질의응답 99+')
    expect(w.get('#notification-tab-ai').text()).toBe('AI')
    await w.get('#notification-tab-questions').trigger('click')
    expect(w.findAll('[data-test="notification-question"]')).toHaveLength(120)
  })

  it('hides unknown question counts and shows retry on snapshot failure', async () => {
    serveNotifications({ questions: serverError() })
    const { wrapper: w } = await openNotifications()
    expect(w.get('#notification-tab-questions').text()).toBe('질의응답')
    await w.get('#notification-tab-questions').trigger('click')
    expect(w.find('[role="alert"]').exists()).toBe(true)

    apiFake.on('GET /api/v1/q', apiFake.ok({ items: [] }))
    await w.findAll('.notification-toolbar button')[0]!.trigger('click')
    await settle(2)
    expect(w.find('[role="alert"]').exists()).toBe(false)
    expect(w.get('#notification-tab-questions').text()).toBe('질의응답')
  })

  it('only exposes aria-controls when the corresponding panel exists', async () => {
    serveNotifications()
    const { wrapper: w } = await openNotifications()
    for (const name of ['runs', 'ai', 'questions']) {
      await w.get(`#notification-tab-${name}`).trigger('click')
      for (const tab of w.findAll('[role="tab"]')) {
        const id = tab.attributes('aria-controls')
        if (tab.attributes('aria-selected') === 'true') {
          expect(id).toBe(`notification-panel-${name}`)
          expect(w.find(`#${id}`).exists()).toBe(true)
        } else {
          expect(id).toBeUndefined()
        }
      }
    }
  })

  it.each(['ko', 'en', 'ja'] as const)('localizes timestamps, document types and unknown run values in %s', async (locale) => {
    const finished = '2026-11-15T12:34:00Z'
    serveNotifications({
      active: apiFake.ok({ runs: [{ ...liveRun, status: 'future-phase', mode: 'future-mode' }], paused: [] }),
      feed: apiFake.ok({ ...feedBody, ai_invoke_runs: { items: [{ ...finishedAiRun, finished_at: finished }] } }),
    })
    const { wrapper: w } = await openNotifications({}, locale)
    expect(w.text()).not.toContain('future-phase')
    expect(w.text()).not.toContain('future-mode')
    expect(w.text()).toContain(i18n.global.t('gui.designer.top.notifications.phases.unknown'))
    expect(w.text()).toContain(i18n.global.t('gui.designer.top.notifications.modes.unknown'))
    await w.get('#notification-tab-ai').trigger('click')
    expect(w.get('time').attributes('datetime')).toBe(finished)
    expect(w.get('time').attributes('title')).toBe(finished)
    await w.get('#notification-tab-questions').trigger('click')
    expect(w.get('[data-test="notification-question"] span').text()).toBe('T')
  })

  it('distinguishes an unknown project tree from a successful empty list and recovers when loaded', async () => {
    serveNotifications()
    const { wrapper: w } = await openNotifications({ project: null })
    expect(w.text()).toContain('Flow 목록을 확인할 수 없습니다')
    expect(w.text()).not.toContain('실행·대기·결과 회수 중인 작업이 없습니다.')
    expect(w.findAll('[data-test="notification-run"]')).toHaveLength(0)
    await w.setProps({ project: alphaProject })
    expect(w.findAll('[data-test="notification-run"]')).toHaveLength(2)
    expect(w.text()).not.toContain('Flow 목록을 확인할 수 없습니다')
  })

  it('keeps the successful feed usable when the run endpoint fails', async () => {
    serveNotifications({ active: serverError() })
    const { wrapper: w } = await openNotifications()
    expect(w.get('[role="alert"]').exists()).toBe(true)
    await w.get('#notification-tab-ai').trigger('click')
    expect(w.find('[role="alert"]').exists()).toBe(false)
    expect(w.find('[data-test="notification-ai"]').exists()).toBe(true)
  })

  it('uses the complete Q snapshot even when the question feed is degraded', async () => {
    serveNotifications({ feed: apiFake.ok({ ...feedBody, degraded_sections: ['open_questions'] }) })
    const { wrapper: w } = await openNotifications()
    await w.get('#notification-tab-questions').trigger('click')
    expect(w.find('[role="alert"]').exists()).toBe(false)
    expect(w.find('[data-test="notification-question"]').exists()).toBe(true)
    await w.get('#notification-tab-ai').trigger('click')
    expect(w.find('[data-test="notification-ai"]').exists()).toBe(true)
  })

  it('shows the empty state after a successful empty response', async () => {
    serveNotifications({ active: apiFake.ok(noActiveRuns), feed: apiFake.ok(emptyFeedBody), questions: apiFake.ok({ items: [] }) })
    const { wrapper: w } = await openNotifications()
    expect(w.text()).toContain('실행·대기·결과 회수 중인 작업이 없습니다.')
    await w.get('#notification-tab-ai').trigger('click')
    expect(w.text()).toContain('AI 알림이 없습니다.')
    await w.get('#notification-tab-questions').trigger('click')
    expect(w.text()).toContain('답변 대기 질문이 없습니다.')
  })

  it('does not request global runs with no project', async () => {
    const { wrapper: w } = await openNotifications({ projectId: null, project: null })
    expect(apiFake.requests).toEqual([])
    expect(w.text()).toContain('프로젝트를 열어')
  })

  it('supports arrow tab navigation, Escape focus return, outside dismissal and anchor toggle', async () => {
    serveNotifications()
    const { wrapper: w, anchor } = await openNotifications()
    expect(document.activeElement?.id).toBe('notification-tab-runs')
    await w.get('#notification-tab-runs').trigger('keydown', { key: 'ArrowRight' })
    expect(w.get('#notification-tab-ai').attributes('aria-selected')).toBe('true')
    expect(document.activeElement?.id).toBe('notification-tab-ai')
    anchor.dispatchEvent(new Event('pointerdown', { bubbles: true }))
    expect(w.emitted('close')).toBeUndefined()
    await w.get('#notification-tab-ai').trigger('keydown', { key: 'Escape' })
    expect(w.emitted('close')).toHaveLength(1)
    expect(document.activeElement).toBe(anchor)
    document.body.dispatchEvent(new Event('pointerdown', { bubbles: true }))
    expect(w.emitted('close')).toHaveLength(2)
  })

  it.each([
    ['ko', '실행', '질의응답'],
    ['en', 'Runs', 'Q&A'],
    ['ja', '実行', '質疑応答'],
  ] as const)('provides %s tab labels', async (locale, runs, questions) => {
    serveNotifications()
    const { wrapper: w } = await openNotifications({}, locale)
    expect(w.findAll('[role="tab"]').map((node) => node.text())).toEqual([`${runs} 1`, 'AI', `${questions} 1`])
  })
})
