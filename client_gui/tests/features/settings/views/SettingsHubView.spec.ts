import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { setCurrentUserWithCaps } from '@testkit/seed/shared/permissions/capabilities'
import { mountAt, serveFrame } from '@testkit/seed/features/settings/views/settingsScreens'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'

beforeEach(() => setCurrentUserWithCaps({ username: 'Jung-Min Shin', email: 'admin@flowgate.local', isAdmin: true }))
afterEach(() => setCurrentUserWithCaps(null))

// The cards come from the registered settings routes; there is no Workspace card and no inert card.
describe('settings overview', () => {
  it('opens the user management for an administrator and shows no workspace, inert or coming-soon card', async () => {
    serveFrame()
    const { wrapper } = await mountAt('/settings')
    await waitUntil(() => wrapper.find('[data-scope-card]').exists())
    // Users sits under Manage (the only registered page here), so the administrator's card is Manage.
    expect(wrapper.findAll('[data-scope-card]').map((c) => c.attributes('data-scope-card'))).toEqual(['manage'])
    expect(wrapper.find('[data-scope-card="manage"] a').attributes('href')).toBe('/app/settings/manage/users')
    expect(wrapper.find('[data-scope-card="workspace"]').exists()).toBe(false)
    expect(wrapper.find('.openbtn.disabled').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('준비 중')
  })

  it('keeps the user management and the system closed to a non-administrator', async () => {
    setCurrentUserWithCaps({ username: 'kim', email: null, isAdmin: false })
    serveFrame()
    const { wrapper } = await mountAt('/settings')
    await waitUntil(() => wrapper.find('[data-testid="settings-hub-empty"]').exists())
    await settle()
    expect(wrapper.find('[data-scope-card="system"]').exists()).toBe(false)
    expect(wrapper.find('[data-scope-card="manage"]').exists()).toBe(false)
    expect(wrapper.find('a[href^="/app/settings/system"]').exists()).toBe(false)
    expect(wrapper.find('a[href^="/app/settings/manage"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="settings-hub-empty"]').exists()).toBe(true)
  })
})
