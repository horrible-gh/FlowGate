import { beforeEach, describe, expect, it, onTestFinished } from 'vitest'
import { setCurrentUser } from '@/core/auth/currentUser'
import { documentWindowList } from '@/features/documentWindow/documentWindows'
import { aiNotificationDetail } from '@/features/notifications/aiNotificationDetailWindow'
import { apiFake } from '@testkit/network/apiFake'
import { serverError } from '@testkit/network/httpErrors'
import { settle } from '@testkit/time/settle'
import { aiRunDetail, aiRunRow } from '@testkit/seed/features/notifications/notificationReplies'
import { mountAiScreen, resetNotificationScreens } from '@testkit/seed/features/notifications/notificationScreen'

const DETAIL = '[data-test="notification-ai-detail"]'
const detailReads = () => apiFake.requests.map((request) => `${request.method} ${request.path}`)

beforeEach(resetNotificationScreens)

describe('AI notification detail window', () => {
  it.each(['.ai-row', '.ai-detail'])('opens server detail through %s and preserves document navigation', async (selector) => {
    apiFake.on('GET /api/v1/ai-invoke/:id', apiFake.ok(aiRunDetail))
    const w = await mountAiScreen([aiRunRow])

    await w.get(selector).trigger('click')
    await settle()

    expect(detailReads()).toEqual(['GET /api/v1/ai-invoke/run%2F1'])
    const panel = document.querySelector(DETAIL)!
    expect(panel.textContent).toContain('Full result')
    expect(panel.textContent).toContain('AI One')
    expect(panel.textContent).toContain('Complete')
    ;(panel.querySelector('button') as HTMLButtonElement).click()
    await settle()
    expect(documentWindowList().map((win) => win.docId)).toEqual([aiRunRow.doc_ref])
  })

  it('keeps the detail when the tab goes away and closes it for another person or on its close button', async () => {
    setCurrentUser({ username: 'first', email: null, isAdmin: false })
    onTestFinished(() => { setCurrentUser(null) })
    apiFake.on('GET /api/v1/ai-invoke/:id', apiFake.ok(aiRunDetail))
    const w = await mountAiScreen([aiRunRow])
    await w.get('.ai-detail').trigger('click')
    await settle()

    await w.setProps({ items: [] })
    expect(document.querySelector(DETAIL)).not.toBeNull()
    setCurrentUser({ username: 'second', email: null, isAdmin: false })
    await settle()
    expect(document.querySelector(DETAIL)).toBeNull()
    expect(aiNotificationDetail.value).toBeNull()

    await w.setProps({ items: [aiRunRow] })
    await w.get('.ai-detail').trigger('click')
    await settle()
    ;(document.querySelector('[data-modeless-action="close"]') as HTMLButtonElement).click()
    await settle()
    expect(document.querySelector(DETAIL)).toBeNull()
  })

  it('shows failure and retries instead of reusing a previous detail', async () => {
    apiFake.on('GET /api/v1/ai-invoke/:id', serverError(), apiFake.ok(aiRunDetail))
    const w = await mountAiScreen([aiRunRow])
    await w.get('.ai-detail').trigger('click')
    await settle()

    const alert = document.querySelector(`${DETAIL} [role="alert"]`)!
    expect(alert).not.toBeNull()
    ;(alert.querySelector('button') as HTMLButtonElement).click()
    await settle()

    expect(detailReads()).toEqual(['GET /api/v1/ai-invoke/run%2F1', 'GET /api/v1/ai-invoke/run%2F1'])
    expect(document.querySelector(DETAIL)!.textContent).toContain('Full result')
  })
})
