import { mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'
import i18n from '@shared/i18n'
import { registerAppMessages } from '@/app/i18n'
import { setCurrentUser } from '@/core/auth/currentUser'
import { serveSeededUserRefresh } from '@testkit/seed/shared/permissions/capabilities'
import { loadSettingsAccess, resetSettingsAccess } from '@/features/settings/capabilities'
import TeamsView from '@/features/settings/views/TeamsView.vue'
import { apiFake, type RecordedRequest } from '@testkit/network/apiFake'
import { settle } from '@testkit/time/settle'
import { block, callLog, serveAccessLists, settingsPageRoutes } from '@testkit/seed/features/settings/settingsReplies'

// The teams screen: a list of teams, the people and workspaces of one team, and changes that preview before they apply.

registerAppMessages(i18n)

const SYSTEM_ACTIONS = ['system.settings.read', 'system.user.read']
const WORKSPACE_ACTIONS = ['workspace.view', 'workspace.member.manage', 'workspace.team.manage']
const MEMBER_ACTIONS = ['project.member.read', 'project.member.manage']
const ME = { username: 'pa', email: null, isAdmin: false, capabilities: block(SYSTEM_ACTIONS, []) }

const WS1 = { workspace_id: 'w1', name: 'WS 1', status: 'active', role: 'member' }
const WS2 = { workspace_id: 'w2', name: 'WS 2', status: 'active', role: 'admin' }
const TEAMS = [
  { team_id: 't1', name: '디자인팀', is_active: true, member_count: 2, workspaces: [WS1, WS2] },
  { team_id: 't2', name: 'QA팀', is_active: false, member_count: 0, workspaces: [] },
]
const U1 = { user_id: 'u1', username: '김하나', email: null, state: 'active' }
const U2 = { user_id: 'u2', username: '이두리', email: null, state: 'active' }
const DETAILS: Record<string, unknown> = {
  t1: { ...TEAMS[0], members: [U1, U2], workspaces: [WS1, WS2], project_roles: [{ project_id: 'p1', project_name: 'P1', workspace_id: 'w1', role_id: 'role_developer' }], can_manage: true },
  t2: { ...TEAMS[1], members: [], workspaces: [], project_roles: [], can_manage: true },
}

let teamList: unknown[] = TEAMS
let canManage = true

/** A change answers a preview (`?preview=true`) with its impact and the applied one (`?revision=…`) with its result. */
const changeAnswer = (impact: unknown[] = [], result: unknown = null) => (request: RecordedRequest) =>
  apiFake.ok(request.query.preview === 'true' ? { revision: 5, impact } : { revision: 6, result })

function serveTeams() {
  apiFake.on('GET /api/v1/teams', () => apiFake.ok({ teams: teamList, can_manage: canManage }))
  apiFake.on('GET /api/v1/teams/:id', (request) => apiFake.ok(DETAILS[request.path.split('/').at(-1)!]))
  apiFake.on('GET /api/v1/system/users', apiFake.ok({
    users: [
      { ...U1, is_admin: true },
      { ...U2, is_admin: false },
      { user_id: 'u3', username: '박세나', email: null, state: 'active', is_admin: false },
      { user_id: 'u4', username: '최꺼짐', email: null, state: 'disabled', is_admin: false },
    ],
  }))
}

async function serveLists(workspaceAllowed: string[], projectCaps: ReturnType<typeof block>) {
  serveAccessLists([{
    workspace_id: 'w1', name: 'WS 1', status: 'active', is_default: true, member_count: 3, project_count: 1, ai_policy_mode: 'off', owner: null,
    my_role: 'admin', can_manage: true, can_admin: false, capabilities: block(WORKSPACE_ACTIONS, workspaceAllowed),
  }], [{ project_id: 'p1', project_name: 'P1', description: null, is_active: 1, modules: [], capabilities: projectCaps }])
  resetSettingsAccess()
  await loadSettingsAccess(true)
}

async function mountView(component: object) {
  const router = createRouter({
    history: createMemoryHistory('/app'),
    routes: [{ path: '/:rest(.*)*', component: { template: '<div />' } }, ...settingsPageRoutes()],
  })
  await router.push('/settings')
  const w = mount(component as never, { global: { plugins: [i18n, router], stubs: { teleport: true } } })
  await settle(3)
  return w
}

async function open(readsTeams = true) {
  await serveLists(['workspace.view', 'workspace.member.manage'], block(MEMBER_ACTIONS, MEMBER_ACTIONS))
  teamList = TEAMS
  canManage = readsTeams
  serveTeams()
  return mountView(TeamsView)
}

beforeEach(() => {
  i18n.global.locale.value = 'ko'
  setCurrentUser(ME)
  serveSeededUserRefresh()
})

afterEach(() => {
  resetSettingsAccess()
  setCurrentUser(null)
})

describe('Settings › Teams', () => {
  it('lists all teams with their people, added workspaces and the project roles they hold; no workspace picker', async () => {
    const w = await open()
    expect(callLog()).toContain('GET /api/v1/teams')
    expect(w.findAll('[data-team]').map((r) => r.attributes('data-team'))).toEqual(['t1', 't2'])
    expect(w.get('[data-team="t1"] [data-testid="team-people"]').text()).toBe('2')
    expect(w.get('[data-team="t1"] [data-testid="team-workspaces"]').text()).toBe('WS 1 · WS 2')
    expect(w.get('[data-team="t1"] [data-testid="team-roles"]').text()).toBe('P1 개발자')
    expect(w.get('[data-team="t2"]').text()).toContain('꺼짐')
    expect(w.find('[data-testid="team-workspace-pick"]').exists()).toBe(false)
  })

  it('shows the workspaces a team was added to, read only, with the team role', async () => {
    const w = await open()
    await w.get('[data-team="t1"]').trigger('click')
    expect(w.findAll('[data-card="team-workspaces"] [data-workspace]').map((r) => r.attributes('data-workspace'))).toEqual(['w1', 'w2'])
    expect(w.findAll('[data-testid="team-workspace-role"]').map((r) => r.text())).toEqual(['멤버', '관리자'])
    await w.get('[data-team="t2"]').trigger('click')
    expect(w.find('[data-testid="team-workspaces-empty"]').exists()).toBe(true)
  })

  it('makes a team with the name only: preview, apply with the revision, then the list is read again', async () => {
    const w = await open()
    apiFake.on('POST /api/v1/teams', changeAnswer([], { team_id: 't9', name: '개발팀', is_active: true }))
    await w.get('[data-testid="team-create"]').trigger('click')
    expect(w.find('[data-testid="team-workspace"]').exists()).toBe(false)
    await w.get('[data-testid="team-name"]').setValue('개발팀')
    await w.get('[data-testid="team-name-confirm"]').trigger('click')
    await settle(3)
    expect(apiFake.requests.find((r) => r.method === 'POST' && r.path === '/api/v1/teams')?.body).toEqual({ name: '개발팀' })
    expect(callLog().filter((c) => c.startsWith('POST /api/v1/teams'))).toEqual(['POST /api/v1/teams?preview=true', 'POST /api/v1/teams?revision=5'])
    expect(callLog().filter((c) => c === 'GET /api/v1/teams')).toHaveLength(2)
  })

  it('puts any active user in and takes one out', async () => {
    const w = await open()
    apiFake.on('PUT /api/v1/teams/:id/members/:user', changeAnswer())
    apiFake.on('DELETE /api/v1/teams/:id/members/:user', changeAnswer())
    await w.get('[data-team="t1"]').trigger('click')
    expect(w.get('[data-testid="team-detail-name"]').text()).toBe('디자인팀')
    const options = w.findAll('[data-testid="team-member-pick"] option').map((o) => o.text())
    expect(options).toContain('박세나')
    expect(options).not.toContain('이두리') // already in the team
    expect(options).not.toContain('최꺼짐') // turned off

    await w.get('[data-testid="team-member-pick"]').setValue('u3')
    await w.get('[data-testid="team-member-add"]').trigger('click')
    await settle(3)
    expect(callLog().filter((c) => c.startsWith('PUT /api/v1/teams/t1/members/u3'))).toEqual(['PUT /api/v1/teams/t1/members/u3?preview=true', 'PUT /api/v1/teams/t1/members/u3?revision=5'])

    await w.get('[data-testid="team-member-remove-u2"]').trigger('click')
    await settle(3)
    expect(callLog()).toContain('DELETE /api/v1/teams/t1/members/u2?preview=true')
  })

  it('turning a team off asks first and shows who is affected', async () => {
    const w = await open()
    apiFake.on('POST /api/v1/teams/:id/disable', changeAnswer([{ user_id: 'u2', project_id: 'p1', before: 'role_developer', after: null, gained: [], lost: ['project.document.update'] }]))
    await w.get('[data-team="t1"]').trigger('click')
    await w.get('[data-testid="team-disable"]').trigger('click')
    await settle(3)
    expect(callLog().filter((c) => c.startsWith('POST /api/v1/teams/t1/disable'))).toEqual(['POST /api/v1/teams/t1/disable?preview=true'])
    const row = w.get('[data-testid="impact-row"]')
    expect(row.text()).toContain('이두리')
    expect(row.get('[data-testid="impact-role"]').text()).toBe('개발자 → 권한 없음')
    await w.get('[data-testid="impact-apply"]').trigger('click')
    await settle(3)
    expect(callLog().filter((c) => c.startsWith('POST /api/v1/teams/t1/disable'))).toEqual(['POST /api/v1/teams/t1/disable?preview=true', 'POST /api/v1/teams/t1/disable?revision=5'])
  })

  it('is read only for anyone but a system administrator: no change button is on, no user list is read', async () => {
    const w = await open(false)
    expect(w.find('[data-testid="teams-read-only"]').exists()).toBe(true)
    expect(callLog().some((c) => c.startsWith('GET /api/v1/system/users'))).toBe(false)
    expect(w.get('[data-testid="team-create"]').attributes('disabled')).toBeDefined()
    await w.get('[data-team="t1"]').trigger('click')
    expect(w.get('[data-testid="team-rename"]').attributes('disabled')).toBeDefined()
    expect(w.get('[data-testid="team-disable"]').attributes('disabled')).toBeDefined()
    expect(w.get('[data-testid="team-member-remove-u1"]').attributes('disabled')).toBeDefined()
    expect(w.find('[data-testid="team-member-add"]').exists()).toBe(false)
    expect(w.findAll('[data-card="team-workspaces"] [data-workspace]')).toHaveLength(2)
  })
})
