import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { apiFake } from '@testkit/network/apiFake'
import { setCurrentUserWithCaps } from '@testkit/seed/shared/permissions/capabilities'
import { detail, mountAt, serveFrame, users, workspaceList } from '@testkit/seed/features/settings/views/settingsScreens'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'

beforeEach(() => setCurrentUserWithCaps({ username: 'Jung-Min Shin', email: 'admin@flowgate.local', isAdmin: true }))
afterEach(() => setCurrentUserWithCaps(null))

async function openList() {
  serveFrame(workspaceList())
  const opened = await mountAt('/settings/workspaces')
  await waitUntil(() => opened.wrapper.findAll('[data-workspace]').length === 3)
  return opened
}

describe('workspace list', () => {
  it('renders the cards with counts, AI policy and filters by search and state', async () => {
    const { wrapper } = await openList()
    const cards = wrapper.findAll('[data-workspace]')
    expect(cards).toHaveLength(3)
    expect(cards[0].text()).toContain('기본')
    expect(cards[0].get('[data-testid="ws-ai"]').text()).toBe('On')
    expect(cards[1].get('[data-testid="ws-ai"]').text()).toBe('Off')
    expect(cards[2].get('[data-testid="ws-ai"]').text()).toBe('—')
    expect(wrapper.get('[data-filter="disabled"]').text()).toContain('1')

    await wrapper.get('[data-filter="disabled"]').trigger('click')
    expect(wrapper.findAll('[data-workspace]').map((c) => c.attributes('data-workspace'))).toEqual(['ws_arc'])
    await wrapper.get('[data-filter="all"]').trigger('click')
    await wrapper.get('[data-testid="ws-search"]').setValue('lab')
    expect(wrapper.findAll('[data-workspace]').map((c) => c.attributes('data-workspace'))).toEqual(['ws_lab'])
  })

  it('creates a workspace with the chosen owner and opens it', async () => {
    apiFake.on('GET /api/v1/system/users', apiFake.ok(users()))
    const create = apiFake.on('POST /api/v1/workspaces', apiFake.ok(detail({ workspace_id: 'ws_new', name: 'Data Platform' })))
    const { wrapper, router } = await openList()
    await wrapper.get('[data-testid="ws-create"]').trigger('click')
    await waitUntil(() => wrapper.find('[data-testid="ws-new-owner"]').exists())
    await settle()
    expect((wrapper.get('[data-testid="ws-new-owner"]').element as HTMLSelectElement).value).toBe('u1')
    await wrapper.get('[data-testid="ws-new-name"]').setValue('Data Platform')
    await wrapper.get('[data-testid="ws-create-confirm"]').trigger('click')
    await waitUntil(() => expect(router.currentRoute.value.fullPath).toBe('/settings/workspaces/ws_new'))
    expect(create.requests.map((r) => r.body)).toEqual([{ name: 'Data Platform', owner_user_id: 'u1' }])
  })

  it('disables from the menu and locks delete while projects or members remain', async () => {
    const update = apiFake.on('PATCH /api/v1/workspaces/:id', apiFake.ok(detail()))
    const { wrapper } = await openList()
    const menus = wrapper.findAll('[data-testid="ws-menu"]')
    await menus[0].trigger('click')
    // the default workspace
    expect(wrapper.get('[data-testid="ws-toggle"]').attributes('disabled')).toBeDefined()
    expect(wrapper.get('[data-testid="ws-delete"]').attributes('disabled')).toBeDefined()
    await menus[1].trigger('click')
    // the empty Personal Lab
    expect(wrapper.get('[data-testid="ws-delete"]').attributes('disabled')).toBeUndefined()
    await wrapper.get('[data-testid="ws-toggle"]').trigger('click')
    await waitUntil(() => expect(update.requests).toHaveLength(1))
    expect(update.requests.map((r) => [r.path, r.body])).toEqual([['/api/v1/workspaces/ws_lab', { status: 'disabled' }]])
  })
})
