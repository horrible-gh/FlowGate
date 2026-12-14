import { mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'
import i18n from '@shared/i18n'
import { registerAppMessages } from '@/app/i18n'
import { setCurrentUser } from '@/core/auth/currentUser'
import { loadSettingsAccess, resetSettingsAccess } from '@/features/settings/capabilities'
import type { ChangeImpactRow, ProjectRow } from '@/features/settings/types'
import ProjectMembersView from '@/features/settings/views/ProjectMembersView.vue'
import { apiFake, type RecordedRequest } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import { settle } from '@testkit/time/settle'
import { block, callLog, lastBody, serveAccessLists, settingsPageRoutes } from '@testkit/seed/features/settings/settingsReplies'

// The project members screen: people and teams with their roles, changed only through a preview and then applied.

registerAppMessages(i18n)

const MEMBER_ACTIONS = ['project.member.read', 'project.member.manage']
const ME = { username: 'pa', email: null, isAdmin: false, capabilities: block(['system.settings.read', 'system.user.read'], []) }
const PROJECT: ProjectRow = { project_id: 'p1', project_name: 'P1', description: null, is_active: true, modules: [] }
const REVIEWER_TO_DEVELOPER: ChangeImpactRow = {
  user_id: 'u2', project_id: 'p1', before: 'role_reviewer', after: 'role_developer',
  gained: ['project.document.update'], lost: ['project.document.approve'],
}
const MEMBERS = [{ user_id: 'u2', project_id: 'p1', role_id: 'role_reviewer', username: '이두리', email: 'lee@x' }]

const changeAnswer = (impact: unknown[] = [], result: unknown = null) => (request: RecordedRequest) =>
  apiFake.ok(request.query.preview === 'true' ? { revision: 5, impact } : { revision: 6, result })

function serveMembers(members: unknown[] = MEMBERS) {
  apiFake.on('GET /rbac/projects/p1/members', apiFake.ok(members))
  apiFake.on('GET /rbac/projects/p1/team-roles', apiFake.ok({ teams: [{ team_id: 't1', name: '디자인팀', is_active: 1, role_id: 'role_developer' }] }))
  apiFake.on('GET /rbac/projects/p1/member-candidates', apiFake.ok({ users: [{ user_id: 'u3', username: '박세나', role: 'member' }], teams: [{ team_id: 't2', name: 'QA팀' }] }))
}

async function serveLists(workspaceAllowed: string[], projectCaps: ReturnType<typeof block>) {
  serveAccessLists([{
    workspace_id: 'w1', name: 'WS 1', status: 'active', is_default: true, member_count: 3, project_count: 1, ai_policy_mode: 'off', owner: null,
    my_role: 'admin', can_manage: true, can_admin: false, capabilities: block(['workspace.view', 'workspace.member.manage'], workspaceAllowed),
  }], [{ project_id: 'p1', project_name: 'P1', description: null, is_active: 1, modules: [], capabilities: projectCaps }])
  resetSettingsAccess()
  await loadSettingsAccess(true)
}

async function mountView() {
  const router = createRouter({
    history: createMemoryHistory('/app'),
    routes: [{ path: '/:rest(.*)*', component: { template: '<div />' } }, ...settingsPageRoutes()],
  })
  await router.push('/settings')
  const w = mount(ProjectMembersView, { props: { project: PROJECT }, global: { plugins: [i18n, router], stubs: { teleport: true } } })
  await settle(3)
  return w
}

const writes = (path: string) => callLog().filter((c) => c.startsWith(path) && !c.startsWith('GET '))

beforeEach(() => {
  i18n.global.locale.value = 'ko'
  setCurrentUser(ME)
})

afterEach(() => {
  resetSettingsAccess()
  setCurrentUser(null)
})

describe('Settings › Project › Members', () => {
  it('a project administrator sees the people and teams with their roles and can change them', async () => {
    await serveLists(['workspace.view'], block(MEMBER_ACTIONS, MEMBER_ACTIONS))
    serveMembers()
    const w = await mountView()
    expect(callLog()).toContain('GET /rbac/projects/p1/members')
    expect(w.findAll('[data-member-row]').map((r) => r.attributes('data-member-row'))).toEqual(['team:t1', 'user:u2'])
    expect((w.get('[data-testid="role-user:u2"]').element as HTMLSelectElement).value).toBe('role_reviewer')
    expect((w.get('[data-testid="role-team:t1"]').element as HTMLSelectElement).value).toBe('role_developer')
    expect(w.find('[data-testid="members-disabled-reason"]').exists()).toBe(false)
    expect(w.get('[data-testid="member-add-user"]').attributes('disabled')).toBeUndefined()
  })

  it('previews "Reviewer → Developer (Approval permission removed)" and applies with the preview\'s revision only on Apply', async () => {
    await serveLists(['workspace.view'], block(MEMBER_ACTIONS, MEMBER_ACTIONS))
    serveMembers()
    apiFake.on('POST /rbac/users/:user/roles', changeAnswer([REVIEWER_TO_DEVELOPER]))
    const w = await mountView()
    await w.get('[data-testid="role-user:u2"]').setValue('role_developer')
    await settle(3)
    expect(writes('POST /rbac/users/u2/roles')).toEqual(['POST /rbac/users/u2/roles?preview=true'])
    expect(lastBody('POST', '/rbac/users/u2/roles')).toEqual({ project_id: 'p1', role_id: 'role_developer' })
    const row = w.get('[data-testid="impact-row"]')
    expect(row.get('[data-testid="impact-role"]').text()).toBe('리뷰어 → 개발자')
    expect(row.get('[data-testid="impact-lost"]').text()).toContain('승인')
    expect(row.get('[data-testid="impact-gained"]').text()).toContain('편집')

    await w.get('[data-testid="impact-apply"]').trigger('click')
    await settle(3)
    expect(writes('POST /rbac/users/u2/roles')).toEqual(['POST /rbac/users/u2/roles?preview=true', 'POST /rbac/users/u2/roles?revision=5'])
    expect(callLog().filter((c) => c === 'GET /rbac/projects/p1/members')).toHaveLength(2) // read again after the change
  })

  it('409 "someone changed it first" re-reads the preview and says so; nothing was applied silently', async () => {
    await serveLists(['workspace.view'], block(MEMBER_ACTIONS, MEMBER_ACTIONS))
    serveMembers()
    let previews = 0
    apiFake.on('POST /rbac/users/:user/roles', (request) => {
      if (request.query.preview === 'true') {
        previews += 1
        return apiFake.ok({ revision: previews === 1 ? 5 : 8, impact: [REVIEWER_TO_DEVELOPER] })
      }
      if (request.query.revision === '5') return httpError(409, { detail: { code: 'revision_conflict' } })
      return apiFake.ok({ revision: 9, result: null })
    })
    const w = await mountView()
    await w.get('[data-testid="role-user:u2"]').setValue('role_developer')
    await settle(3)
    await w.get('[data-testid="impact-apply"]').trigger('click')
    await settle(3)
    expect(w.find('[data-testid="impact-refreshed"]').exists()).toBe(true)
    expect(w.find('[data-testid="impact-error"]').exists()).toBe(false)
    expect(writes('POST /rbac/users/u2/roles').filter((c) => c.includes('revision='))).toEqual(['POST /rbac/users/u2/roles?revision=5'])
    await w.get('[data-testid="impact-apply"]').trigger('click')
    await settle(3)
    expect(writes('POST /rbac/users/u2/roles').at(-1)).toBe('POST /rbac/users/u2/roles?revision=8')
  })

  it('the last project administrator: the server\'s 409 reason stays in the dialog', async () => {
    await serveLists(['workspace.view'], block(MEMBER_ACTIONS, MEMBER_ACTIONS))
    serveMembers()
    apiFake.on('DELETE /rbac/users/:user/roles/:project', (request) => (request.query.preview === 'true'
      ? apiFake.ok({ revision: 5, impact: [REVIEWER_TO_DEVELOPER] })
      : httpError(409, { detail: { code: 'last_project_admin' } })))
    const w = await mountView()
    await w.get('[data-testid="remove-user:u2"]').trigger('click')
    await settle(3)
    await w.get('[data-testid="impact-apply"]').trigger('click')
    await settle(3)
    expect(w.get('[data-testid="impact-error"]').text()).toBe('마지막 프로젝트 관리자는 빼거나 낮출 수 없습니다.')
  })

  it('someone who may read but not manage sees the list with the controls off and the server\'s reason', async () => {
    await serveLists(['workspace.view'], block(MEMBER_ACTIONS, ['project.member.read']))
    serveMembers()
    const w = await mountView()
    expect(w.findAll('[data-member-row]')).toHaveLength(2)
    expect(w.get('[data-testid="members-disabled-reason"]').text()).toContain('역할로는 할 수 없습니다')
    expect(w.get('[data-testid="member-add-user"]').attributes('disabled')).toBeDefined()
    expect(w.get('[data-testid="member-add-team"]').attributes('disabled')).toBeDefined()
    expect(w.get('[data-testid="role-user:u2"]').attributes('disabled')).toBeDefined()
    expect(w.get('[data-testid="remove-user:u2"]').attributes('disabled')).toBeDefined()
    expect(callLog().some((c) => c.startsWith('GET /rbac/projects/p1/member-candidates'))).toBe(false) // only a manager may read the candidates
  })

  it('someone without project.member.read gets no list and no request', async () => {
    await serveLists(['workspace.view'], block(MEMBER_ACTIONS, []))
    const w = await mountView()
    expect(w.find('[data-testid="members-no-access"]').exists()).toBe(true)
    expect(callLog().some((c) => c.startsWith('GET /rbac/projects/p1/members'))).toBe(false)
    expect(callLog().some((c) => c.startsWith('GET /rbac/projects/p1/team-roles'))).toBe(false)
  })

  it('adds a person from the workspace members with a role', async () => {
    await serveLists(['workspace.view'], block(MEMBER_ACTIONS, MEMBER_ACTIONS))
    serveMembers()
    apiFake.on('POST /rbac/users/:user/roles', changeAnswer())
    const w = await mountView()
    await w.get('[data-testid="member-add-user"]').trigger('click')
    expect(w.findAll('[data-testid="member-pick"] option').map((o) => o.text())).toContain('박세나')
    await w.get('[data-testid="member-pick"]').setValue('u3')
    await w.get('[data-testid="member-add-confirm"]').trigger('click')
    await settle(3)
    expect(lastBody('POST', '/rbac/users/u3/roles')).toEqual({ project_id: 'p1', role_id: 'role_developer' })
    expect(writes('POST /rbac/users/u3/roles')).toEqual(['POST /rbac/users/u3/roles?preview=true', 'POST /rbac/users/u3/roles?revision=5'])
  })

  it('without project.member.manage the rows are static and every control is really disabled', async () => {
    await serveLists(['workspace.view'], block(MEMBER_ACTIONS, ['project.member.read']))
    serveMembers()
    const w = await mountView()
    const rows = w.findAll('[data-member-row]')
    expect(rows).toHaveLength(2)
    for (const row of rows) expect(row.classes()).toContain('static')
    for (const key of ['team:t1', 'user:u2']) {
      expect(w.get(`[data-testid="role-${key}"]`).attributes('disabled')).toBeDefined()
      expect(w.get(`[data-testid="remove-${key}"]`).attributes('disabled')).toBeDefined()
    }
  })

  it('a manager\'s rows stay interactive; a disabled account\'s row is dimmed', async () => {
    await serveLists(['workspace.view'], block(MEMBER_ACTIONS, MEMBER_ACTIONS))
    serveMembers([
      { user_id: 'u2', project_id: 'p1', role_id: 'role_reviewer', username: '이두리', email: 'lee@x', is_active: 1 },
      { user_id: 'u4', project_id: 'p1', role_id: 'role_viewer', username: '최하늘', email: null, is_active: 0 },
    ])
    const w = await mountView()
    const active = w.get('[data-member-row="user:u2"]')
    expect(active.classes()).not.toContain('static')
    expect(active.classes()).not.toContain('dim')
    expect(w.get('[data-member-row="user:u4"]').classes()).toContain('dim')
    expect(w.get('[data-testid="role-user:u2"]').attributes('disabled')).toBeUndefined()
  })

  it('the role picker offers the four fixed roles only', async () => {
    await serveLists(['workspace.view'], block(MEMBER_ACTIONS, MEMBER_ACTIONS))
    serveMembers()
    const w = await mountView()
    const values = w.findAll('[data-testid="role-user:u2"] option').map((o) => (o.element as HTMLOptionElement).value)
    expect(values).toEqual(['role_admin', 'role_developer', 'role_reviewer', 'role_viewer'])
  })
})
