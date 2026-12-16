import { describe, expect, it } from 'vitest'
import i18n from '@shared/i18n'
import { apiFake } from '@testkit/network/apiFake'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { aiRunRow } from '@testkit/seed/features/notifications/notificationReplies'
import { mountAiScreen } from '@testkit/seed/features/notifications/notificationScreen'

describe('AI notification rows', () => {
  it.each(['ko', 'en', 'ja'] as const)('renders accessible icons and relative time in %s', async (locale) => {
    fakeClock('2026-11-15T12:35:00Z')
    const w = await mountAiScreen([aiRunRow], locale)
    const label = i18n.global.t('gui.notification_ai.detail')
    expect(w.get('.ai-detail').attributes('aria-label')).toBe(label)
    expect(w.get('.ai-detail').attributes('title')).toBe(label)
    expect(w.get('time').text()).toBe(new Intl.RelativeTimeFormat(locale, { numeric: 'auto' }).format(-1, 'minute'))
    expect(w.get('time').attributes('datetime')).toBe(aiRunRow.finished_at)
    expect(w.find('[data-test="notification-ai-detail"]').exists()).toBe(false)
    expect(apiFake.requests).toEqual([])
  })

  it('keeps unknown codes out of the summary text but available in its tooltip', async () => {
    const w = await mountAiScreen([aiRunRow])
    await w.setProps({ items: [{ run_id: 'r', outcome: 'future_code' }] })
    await settle()
    expect(w.get('.ai-summary').text()).not.toContain('future_code')
    expect(w.get('.ai-summary').attributes('title')).toBe('future_code')
  })
})
