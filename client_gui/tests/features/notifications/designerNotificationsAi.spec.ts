import { beforeEach, describe, expect, it } from 'vitest'
import { documentWindowList } from '@/features/documentWindow/documentWindows'
import NotificationAiDetailHost from '@/features/notifications/NotificationAiDetailHost.vue'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake } from '@testkit/network/apiFake'
import { settle } from '@testkit/time/settle'
import { feedBody, serveNotifications } from '@testkit/seed/features/notifications/notificationReplies'
import {
  openNotifications,
  resetNotificationScreens,
  sendProjectEvent,
} from '@testkit/seed/features/notifications/notificationScreen'

const DETAIL = '[data-test="notification-ai-detail"]'

beforeEach(resetNotificationScreens)

describe('notification AI tab', () => {
  it('shows truncation, folds the loaded rows and clears the notice on a complete response', async () => {
    const items = Array.from({ length: 50 }, (_, n) => ({ run_id: `done-${n}`, doc_title: 'Report' }))
    serveNotifications({ feed: apiFake.ok({ ...feedBody, ai_invoke_runs: { items, total: 51, limit: 50, has_more: true } }) })
    const { wrapper: w, events } = await openNotifications()
    await w.get('#notification-tab-ai').trigger('click')

    // The tab opens short (the newest 6); "show more" opens the rest of what was loaded, "show less" folds it back.
    expect(w.findAll('[data-test="notification-ai"]')).toHaveLength(6)
    expect(w.get('[data-test="notification-truncated"]').text()).toContain('전체 51개 중 6개')
    expect(w.get('[data-test="notification-ai-more"]').text()).toBe('44개 더 보기')
    await w.get('[data-test="notification-ai-more"]').trigger('click')
    expect(w.findAll('[data-test="notification-ai"]')).toHaveLength(50)
    expect(w.get('[data-test="notification-truncated"]').text()).toContain('전체 51개 중 50개')
    expect(w.get('[data-test="notification-ai-more"]').text()).toBe('접기')
    expect(w.get('[data-test="notification-ai-more"]').attributes('aria-expanded')).toBe('true')
    await w.get('[data-test="notification-ai-more"]').trigger('click')
    expect(w.findAll('[data-test="notification-ai"]')).toHaveLength(6)
    await w.get('[data-test="notification-ai-more"]').trigger('click')

    apiFake.on('GET /api/v1/projects/:id/notifications', apiFake.ok(feedBody))
    sendProjectEvent(events, 'group_view_refresh')
    await settle(2)
    expect(w.find('[data-test="notification-truncated"]').exists()).toBe(false)
    expect(w.find('[data-test="notification-ai-more"]').exists()).toBe(false)
  })

  it('opens the AI detail and keeps the document link of the basic result', async () => {
    serveNotifications()
    await mountApp(NotificationAiDetailHost, { props: { projectId: 'p' } })
    const { wrapper: w } = await openNotifications()
    await w.get('#notification-tab-ai').trigger('click')
    expect(w.get('[data-test="notification-ai"]').text()).toContain('Saved')

    await w.get('[data-test="notification-ai"] button').trigger('click')
    await settle(2)
    expect(apiFake.requests.filter((request) => request.path === '/api/v1/ai-invoke/done')).toHaveLength(1)
    ;(document.querySelector(`${DETAIL} button`) as HTMLButtonElement).click()
    await settle()
    expect(documentWindowList().map((win) => win.docId)).toEqual(['p.m.1.0002-TR'])

    await w.get('#notification-tab-questions').trigger('click')
    expect(w.get('[data-test="notification-question"]').text()).toContain('Instruction')
  })

  it('keeps the popover and the detail window when the window is pressed; an outside press closes only the popover', async () => {
    serveNotifications()
    const { wrapper: host } = await mountApp(NotificationAiDetailHost, { props: { projectId: 'p' } })
    const { wrapper: w } = await openNotifications()
    await w.get('#notification-tab-ai').trigger('click')
    await w.get('[data-test="notification-ai"] .ai-detail').trigger('click')
    await settle(2)

    const shell = () => document.querySelector('.ui-modeless-panel')
    for (const part of ['.ui-modeless-titlebar', '.ui-modeless-resize-handle', DETAIL]) {
      shell()!.querySelector(part)!.dispatchEvent(new Event('pointerdown', { bubbles: true }))
      expect(w.emitted('close')).toBeUndefined()
    }
    // Escape in the window closes that window only (the shell's own Escape), never the popover.
    shell()!.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
    await settle()
    expect(w.emitted('close')).toBeUndefined()
    expect(shell()).toBeNull()

    await w.get('[data-test="notification-ai"] .ai-detail').trigger('click')
    await settle(2)
    document.body.dispatchEvent(new Event('pointerdown', { bubbles: true }))
    expect(w.emitted('close')).toHaveLength(1)
    w.unmount()
    await settle()
    expect(document.querySelector(DETAIL)).not.toBeNull()
    host.unmount()
    expect(document.querySelector(DETAIL)).toBeNull()
  })
})
