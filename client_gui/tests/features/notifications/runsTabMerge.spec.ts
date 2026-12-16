import { describe, expect, it } from 'vitest'
import i18n from '@shared/i18n'
import { mountApp } from '@testkit/mount/mountApp'
import NotificationRunsTab from '@/features/notifications/NotificationRunsTab.vue'

const t = (key: string) => i18n.global.t(key)

const items = [
  { flowId: 'f1', flowTitle: 'F1', flowName: '편의성', nodeKey: 'gn_4', title: '업로드 대기열 이전', state: 'needs_choice', blockedBy: null },
  { flowId: 'f1', flowTitle: 'F1', flowName: '편의성', nodeKey: 'gn_2', title: '승인 화면', state: 'waiting', blockedBy: { nodeKey: 'gn_4', title: '업로드 대기열 이전' } },
]

describe('notification runs tab: merge items', () => {
  it('lists the merge items, red when a choice is needed and blue when waiting, and opens the card from the open button', async () => {
    const { wrapper: w } = await mountApp(NotificationRunsTab, { props: { rows: [], projectName: 'Alpha', busy: [], mergeItems: items } })
    expect(w.text()).not.toContain(t('gui.designer.top.notifications.empty_runs'))
    const rows = w.findAll('[data-test="notification-merge"]')
    expect(rows.map((r) => r.get('[data-test="notification-merge-text"]').text())).toEqual([
      '‘업로드 대기열 이전’ 카드 병합 충돌 — 선택 필요',
      '‘승인 화면’ 카드 병합 대기 (‘업로드 대기열 이전’ 뒤)',
    ])
    // The conflict row is framed red with the conflict mark; the waiting one carries the hourglass.
    expect(rows[0].classes()).toContain('is-choice')
    expect(rows[1].classes()).not.toContain('is-choice')
    expect(rows[0].get('.notification-status').classes()).toContain('is-fail')
    expect(rows[1].get('.notification-status').classes()).toContain('is-run')
    expect(rows[0].get('.notification-status path').attributes('d')).toBe('M7 4l10 16 M17 4L7 20 M4 9h4 M16 15h4')
    expect(rows[1].get('.notification-status path').attributes('d')).toContain('M7 3h10 M7 21h10')
    expect(rows[0].get('[data-test="notification-merge-open"]').text()).toBe(t('gui.designer.top.notifications.merge.open'))
    await rows[1].get('[data-test="notification-merge-open"]').trigger('click')
    expect(w.emitted('open-merge')).toEqual([[items[1]]])
  })

  it('keeps the empty line with neither runs nor merges', async () => {
    const { wrapper: w } = await mountApp(NotificationRunsTab, { props: { rows: [], projectName: 'Alpha', busy: [] } })
    expect(w.text()).toContain(t('gui.designer.top.notifications.empty_runs'))
  })
})
