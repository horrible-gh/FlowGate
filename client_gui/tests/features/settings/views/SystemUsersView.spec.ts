import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { clipboardFake } from '@testkit/browser/clipboardFake'
import { apiFake } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import { setCurrentUserWithCaps } from '@testkit/seed/shared/permissions/capabilities'
import { mountAt, serveFrame, users } from '@testkit/seed/features/settings/views/settingsScreens'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'

beforeEach(() => setCurrentUserWithCaps({ username: 'Jung-Min Shin', email: 'admin@flowgate.local', isAdmin: true }))
afterEach(() => setCurrentUserWithCaps(null))

async function openUsers(url = '/settings/manage/users') {
  serveFrame()
  apiFake.on('GET /api/v1/system/users', apiFake.ok(users()))
  apiFake.on('GET /api/v1/system/users/:id', (request) => {
    const user = users().users.find((row) => row.user_id === decodeURIComponent(request.path.split('/').at(-1) ?? ''))
    return user ? apiFake.ok({ ...user, teams: [], projects: [] }) : httpError(404, { detail: 'user_not_found' })
  })
  const opened = await mountAt(url)
  await waitUntil(() => opened.wrapper.find('[data-user]').exists())
  return opened
}

describe('system users', () => {
  it('summarises and filters users by the tiles', async () => {
    const { wrapper } = await openUsers()
    expect(wrapper.get('[data-testid="users-total"]').text()).toBe('3')
    await wrapper.get('[data-testid="tile-2fa"]').trigger('click')
    expect(wrapper.findAll('[data-user]').map((r) => r.attributes('data-user'))).toEqual(['u2', 'u3'])
    // the workspace tile and filter are gone
    expect(wrapper.find('[data-testid="tile-nows"]').exists()).toBe(false)
  })

  it('opens the 2FA-missing filter from the security link', async () => {
    const { wrapper } = await openUsers('/settings/manage/users#2fa=none')
    expect(wrapper.get('[data-testid="chip-2fa"]').classes()).toContain('on')
    expect(wrapper.findAll('[data-user]')).toHaveLength(2)
  })

  it('locks the last administrator and disables a user after confirming', async () => {
    const disable = apiFake.on('POST /api/v1/system/users/:id/disable', apiFake.ok({ ...users().users[1], state: 'disabled' }))
    const { wrapper } = await openUsers()
    await wrapper.get('[data-user="u1"]').trigger('click')
    expect(wrapper.get('[data-testid="drawer-admin"]').attributes('disabled')).toBeDefined()
    expect(wrapper.get('[data-testid="drawer-disable"]').attributes('disabled')).toBeDefined()

    await wrapper.get('[data-user="u2"]').trigger('click')
    await wrapper.get('[data-testid="drawer-disable"]').trigger('click')
    await wrapper.get('[data-testid="confirm-ok"]').trigger('click')
    await waitUntil(() => expect(disable.requests).toHaveLength(1))
    expect(disable.requests.map((r) => r.path)).toEqual(['/api/v1/system/users/u2/disable'])
  })

  it('creates an invited user and shows the invitation link to hand over', async () => {
    const clipboard = clipboardFake()
    const create = apiFake.on('POST /api/v1/system/users', apiFake.ok({ user: users().users[2], invite_path: '/login?invite=tok123' }))
    const { wrapper } = await openUsers()
    await wrapper.get('[data-testid="user-create"]').trigger('click')
    await wrapper.get('[data-testid="new-user-name"]').setValue('Han Seojun')
    await wrapper.get('[data-testid="new-user-email"]').setValue('han@example.com')
    // no workspace picker; the create input carries no workspace_id
    expect(wrapper.find('[data-testid="new-user-ws"]').exists()).toBe(false)
    await wrapper.get('[data-testid="user-create-confirm"]').trigger('click')
    await waitUntil(() => wrapper.find('[data-testid="credential-value"]').exists())
    expect(create.requests.map((r) => r.body)).toEqual([{ name: 'Han Seojun', email: 'han@example.com', start: 'invite', is_admin: false }])
    expect(wrapper.get('[data-testid="credential-value"]').text()).toContain('/login?invite=tok123')

    await wrapper.get('.fgs-secret + button').trigger('click')
    await waitUntil(() => wrapper.text().includes('복사했습니다'))
    expect(clipboard.writes).toEqual([`${window.location.origin}/login?invite=tok123`])
  })

  it('shows the temporary password after a password reset', async () => {
    const reset = apiFake.on('POST /api/v1/system/users/:id/password-reset', apiFake.ok({ user: users().users[1], temp_password: 'Tmp-Pass-123' }))
    const { wrapper } = await openUsers()
    await wrapper.get('[data-user="u2"]').trigger('click')
    await wrapper.get('[data-testid="drawer-password"]').trigger('click')
    await wrapper.get('[data-testid="confirm-ok"]').trigger('click')
    await waitUntil(() => wrapper.find('[data-testid="credential-value"]').exists())
    await settle()
    expect(reset.requests.map((r) => r.path)).toEqual(['/api/v1/system/users/u2/password-reset'])
    expect(wrapper.get('[data-testid="credential-value"]').text()).toBe('Tmp-Pass-123')
  })
})
