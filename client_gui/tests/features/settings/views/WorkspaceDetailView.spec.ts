import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { apiFake } from '@testkit/network/apiFake'
import { serveSeededUserRefresh, setCurrentUserWithCaps } from '@testkit/seed/shared/permissions/capabilities'
import { changeReply, detail, mountAt, serveFrame, workspaceList } from '@testkit/seed/features/settings/views/settingsScreens'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'

const WORKSPACE = '/api/v1/workspaces/ws_default'
const queries = (route: { requests: { query: Record<string, string> }[] }) => route.requests.map((r) => r.query)

beforeEach(() => { setCurrentUserWithCaps({ username: 'Jung-Min Shin', email: 'admin@flowgate.local', isAdmin: true }); serveSeededUserRefresh() })
afterEach(() => setCurrentUserWithCaps(null))

// Serve the workspace, its teams and the frame reads; returns the read route.
function serveWorkspace(answer = detail()) {
  serveFrame(workspaceList())
  apiFake.on(`GET ${WORKSPACE}/teams`, apiFake.ok({ teams: [] }))
  return apiFake.on(`GET ${WORKSPACE}`, apiFake.ok(answer))
}

async function openAt(url: string, panel: string) {
  const opened = await mountAt(url)
  await waitUntil(() => opened.wrapper.find(`[data-panel="${panel}"]`).exists())
  return opened
}

describe('workspace detail', () => {
  it('lists members with role and state filters and project dots', async () => {
    const read = serveWorkspace()
    const { wrapper } = await openAt('/settings/workspaces/ws_default', 'members')
    expect(read.requests.map((r) => r.path)).toEqual([WORKSPACE])
    expect(wrapper.get('[data-testid="member-total"]').text()).toBe('3')
    expect(wrapper.findAll('[data-member]')).toHaveLength(3)
    expect(wrapper.get('[data-member="u1"]').findAll('.pdots i.on')).toHaveLength(2)
    await wrapper.get('[data-role-filter="admin"]').trigger('click')
    expect(wrapper.findAll('[data-member]').map((r) => r.attributes('data-member'))).toEqual(['u2'])
    await wrapper.get('[data-role-filter="all"]').trigger('click')
    await wrapper.get('[data-testid="invited-filter"]').trigger('click')
    expect(wrapper.findAll('[data-member]').map((r) => r.attributes('data-member'))).toEqual(['u3'])
    expect(wrapper.get('[data-testid="member-foot"]').text()).toBe('1–1 / 1')
  })

  it('adds an existing user and changes a member role through preview then apply; the owner is locked', async () => {
    serveWorkspace()
    apiFake.on(`GET ${WORKSPACE}/member-candidates`, apiFake.ok({ users: [{ user_id: 'u9', username: 'Oh Dohyun', email: 'd@x', state: 'active' }] }))
    const add = apiFake.on(`POST ${WORKSPACE}/members`, changeReply(detail()))
    const role = apiFake.on(`PATCH ${WORKSPACE}/members/:user`, changeReply(detail()))
    const { wrapper } = await openAt('/settings/workspaces/ws_default', 'members')

    await wrapper.get('[data-testid="member-add"]').trigger('click')
    await waitUntil(() => wrapper.find('[data-candidate="u9"]').exists())
    await wrapper.get('[data-candidate="u9"]').trigger('click')
    await wrapper.get('[data-add-role="admin"]').trigger('click')
    await wrapper.get('[data-testid="member-add-confirm"]').trigger('click')
    await waitUntil(() => expect(add.requests).toHaveLength(2))
    expect(add.requests.map((r) => r.body)).toEqual([{ user_id: 'u9', role: 'admin' }, { user_id: 'u9', role: 'admin' }])
    // Nobody's access changes, so the preview is followed by the apply with the preview's revision.
    expect(queries(add)).toEqual([{ preview: 'true' }, { revision: '7' }])

    await settle()
    await wrapper.get('[data-member="u1"]').trigger('click')
    expect(wrapper.get('[data-testid="member-remove"]').attributes('disabled')).toBeDefined()
    await wrapper.get('[data-member="u2"]').trigger('click')
    await wrapper.get('[data-member-role="member"]').trigger('click')
    await waitUntil(() => expect(role.requests).toHaveLength(2))
    expect(role.requests.map((r) => [r.path, r.body])).toEqual([[`${WORKSPACE}/members/u2`, { role: 'member' }], [`${WORKSPACE}/members/u2`, { role: 'member' }]])
    expect(queries(role)).toEqual([{ preview: 'true' }, { revision: '7' }])
  })

  it('shows who gains and loses before default access is saved, and applies only on confirm', async () => {
    serveWorkspace()
    const defaults = apiFake.on(`PUT ${WORKSPACE}/access/defaults`, changeReply(detail(), [
      { user_id: 'u3', project_id: 'flowgate', before: 'role_viewer', after: 'role_reviewer', gained: ['project.document.approve'], lost: [] },
    ]))
    const { wrapper } = await openAt('/settings/workspaces/ws_default?tab=projects', 'projects')
    expect(wrapper.get('[data-testid="exception-count"]').text()).toBe('1')

    await wrapper.get('[data-default-role="member"] [data-access="review"]').trigger('click')
    await waitUntil(() => wrapper.find('[data-testid="impact-dialog"]').exists())
    expect(defaults.requests.map((r) => r.body)).toEqual([{ member: 'review' }])
    const dialog = wrapper.get('[data-testid="impact-dialog"]')
    expect(dialog.text()).toContain('Park Jiwon')
    expect(dialog.get('[data-testid="impact-role"]').text()).toBe('보기 전용 → 리뷰어')
    // nothing is written before the apply button
    expect(queries(defaults)).toEqual([{ preview: 'true' }])

    await wrapper.get('[data-testid="impact-apply"]').trigger('click')
    await waitUntil(() => expect(defaults.requests).toHaveLength(2))
    await waitUntil(() => !wrapper.find('[data-testid="impact-dialog"]').exists())
    expect(queries(defaults)).toEqual([{ preview: 'true' }, { revision: '7' }])
    expect(wrapper.find('[data-testid="impact-dialog"]').exists()).toBe(false)
  })

  it('cancelling the impact dialog writes nothing', async () => {
    serveWorkspace()
    const exception = apiFake.on(`PUT ${WORKSPACE}/access/exceptions`, changeReply(detail()))
    const { wrapper } = await openAt('/settings/workspaces/ws_default?tab=projects', 'projects')
    await wrapper.get('[data-exception-member="u3"] [data-access="default"]').trigger('click')
    await waitUntil(() => wrapper.find('[data-testid="impact-empty"]').exists())
    expect(exception.requests.map((r) => r.body)).toEqual([{ project_id: 'flowgate', user_id: 'u3', access: 'default' }])
    await wrapper.get('[data-testid="impact-cancel"]').trigger('click')
    await settle()
    expect(queries(exception)).toEqual([{ preview: 'true' }])
  })

  it('has no AI or agent allow-list tab: the policy tab shows the members', async () => {
    serveWorkspace()
    const { wrapper } = await openAt('/settings/workspaces/ws_default?tab=policy', 'members')
    expect(wrapper.find('[data-panel="members"]').exists()).toBe(true)
    expect(wrapper.find('[data-panel="policy"]').exists()).toBe(false)
    expect(wrapper.find('[data-ai-mode], [data-allow-kind], [data-project-create]').exists()).toBe(false)
  })

  it('shows a plain member everything read-only', async () => {
    serveWorkspace(detail({ can_manage: false, can_admin: false, my_role: 'member' }))
    const { wrapper } = await openAt('/settings/workspaces/ws_default?tab=projects', 'projects')
    expect(wrapper.find('[data-testid="member-add"]').exists()).toBe(false)
    expect(wrapper.get('[data-default-role="member"] [data-access="review"]').attributes('disabled')).toBeDefined()
  })
})
