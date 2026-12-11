import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { apiFake, type RecordedRequest } from '@testkit/network/apiFake'
import { serverError } from '@testkit/network/httpErrors'
import { serveSeededUserRefresh, setCurrentUserWithCaps } from '@testkit/seed/shared/permissions/capabilities'
import { mountAt, security, serveFrame } from '@testkit/seed/features/settings/views/settingsScreens'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'

const READ = 'GET /api/v1/system/security'
const WRITE = 'PUT /api/v1/system/security'

beforeEach(() => { setCurrentUserWithCaps({ username: 'Jung-Min Shin', email: 'admin@flowgate.local', isAdmin: true }); serveSeededUserRefresh() })
afterEach(() => setCurrentUserWithCaps(null))

async function openSecurity(policy: Parameters<typeof security>[0] = {}) {
  serveFrame()
  apiFake.on(READ, apiFake.ok(security(policy)))
  const opened = await mountAt('/settings/system/security')
  await waitUntil(() => opened.wrapper.find('[data-testid="tfa-missing"], [data-pwlen]').exists())
  return opened
}

describe('system security', () => {
  it('shows who the 2FA scope covers and saves each choice at once', async () => {
    const { wrapper } = await openSecurity()
    const write = apiFake.on(WRITE, apiFake.ok(security({ tfa_scope: 'all' })))
    // Choi Yuna (admin, not enrolled)
    expect(wrapper.get('[data-testid="tfa-missing"]').text()).toBe('1')
    expect(wrapper.get('[data-person="u2"]').classes()).toContain('out')
    expect(wrapper.get('[data-testid="tfa-users-link"]').attributes('href')).toBe('/app/settings/manage/users#2fa=none')

    await wrapper.get('[data-tfa-scope="all"]').trigger('click')
    await waitUntil(() => expect(write.requests).toHaveLength(1))
    await settle()
    expect(write.requests.map((r) => r.body)).toEqual([{ tfa_scope: 'all' }])
    expect(wrapper.get('[data-person="u2"]').classes()).not.toContain('out')
    expect(wrapper.get('[data-testid="tfa-missing"]').text()).toBe('2')
  })

  it('hides the grace period when 2FA is off and saves login and session rules', async () => {
    const { wrapper } = await openSecurity({ tfa_scope: 'off' })
    const write = apiFake.on(WRITE, (request: RecordedRequest) => apiFake.ok(security({ tfa_scope: 'off', ...(request.body as object) })))
    expect(wrapper.find('[data-testid="grace-row"]').exists()).toBe(false)
    let sent = 0
    for (const [selector, event] of [
      ['[data-pwlen="12"]', 'click'], ['[data-lock-attempts="3"]', 'click'], ['[data-lock-minutes="60"]', 'click'],
      ['[data-idle="30m"]', 'click'], ['[data-testid="tighten"]', 'change'],
    ] as const) {
      await wrapper.get(selector).trigger(event)
      sent += 1
      await waitUntil(() => expect(write.requests).toHaveLength(sent))
      await settle()
    }
    expect(write.requests.map((r) => r.body)).toEqual([
      { password_min_length: 12 }, { lock_attempts: 3 }, { lock_minutes: 60 }, { idle_timeout: '30m' }, { logout_on_tighten: true },
    ])
  })

  it('puts the previous value back when saving fails', async () => {
    const { wrapper } = await openSecurity()
    const write = apiFake.on(WRITE, serverError())
    await wrapper.get('[data-pwlen="8"]').trigger('click')
    await waitUntil(() => expect(write.requests).toHaveLength(1))
    await waitUntil(() => wrapper.get('[data-testid="autosave"]').classes().includes('error'))
    expect(wrapper.get('[data-pwlen="10"]').classes()).toContain('on')
    expect(wrapper.get('[data-testid="autosave"]').classes()).toContain('error')
  })
})
