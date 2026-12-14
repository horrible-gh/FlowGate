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
import { scrollIntoViewCapture } from '@testkit/browser/scrollIntoViewCapture'
import { settle } from '@testkit/time/settle'
import { block, callLog, serveAccessLists, settingsPageRoutes } from '@testkit/seed/features/settings/settingsReplies'

// The teams list on a short window: a click on a team scrolls the screen down to the team's panel.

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

const changeAnswer = (impact: unknown[] = [], result: unknown = null) => (request: RecordedRequest) =>
  apiFake.ok(request.query.preview === 'true' ? { revision: 5, impact } : { revision: 6, result })

async function serveLists() {
  serveAccessLists([{
    workspace_id: 'w1', name: 'WS 1', status: 'active', is_default: true, member_count: 3, project_count: 1, ai_policy_mode: 'off', owner: null,
    my_role: 'admin', can_manage: true, can_admin: false, capabilities: block(WORKSPACE_ACTIONS, ['workspace.view', 'workspace.member.manage']),
  }], [{ project_id: 'p1', project_name: 'P1', description: null, is_active: 1, modules: [], capabilities: block(MEMBER_ACTIONS, MEMBER_ACTIONS) }])
  resetSettingsAccess()
  await loadSettingsAccess(true)
}

async function mountView() {
  const router = createRouter({
    history: createMemoryHistory('/app'),
    routes: [{ path: '/:rest(.*)*', component: { template: '<div />' } }, ...settingsPageRoutes()],
  })
  await router.push('/settings')
  const w = mount(TeamsView, { global: { plugins: [i18n, router], stubs: { teleport: true } } })
  await settle(3)
  return w
}

async function open() {
  await serveLists()
  teamList = TEAMS
  apiFake.on('GET /api/v1/teams', () => apiFake.ok({ teams: teamList, can_manage: true }))
  apiFake.on('GET /api/v1/teams/:id', (request) => apiFake.ok(DETAILS[request.path.split('/').at(-1)!]))
  apiFake.on('GET /api/v1/system/users', apiFake.ok({ users: [{ ...U1, is_admin: true }, { ...U2, is_admin: false }] }))
  return mountView()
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

describe('Settings › Teams on a short window', () => {
  it('a click on a team scrolls down to its panel with the title line at the top, again on the same team', async () => {
    const { calls: scrolled } = scrollIntoViewCapture()
    const w = await open()
    expect(scrolled).toHaveLength(0) // opening the screen never scrolls
    await w.get('[data-team="t1"]').trigger('click')
    await settle(2)
    expect(scrolled).toHaveLength(1)
    expect(scrolled[0].element).toBe(w.get('[data-panel="team-detail"]').element)
    expect(scrolled[0].options).toEqual({ block: 'start', behavior: 'smooth' })
    expect(w.get('[data-testid="team-detail-name"]').text()).toBe('디자인팀')

    await w.get('[data-team="t1"]').trigger('click') // already picked
    await settle(2)
    expect(scrolled).toHaveLength(2)

    await w.get('[data-team="t2"]').trigger('click')
    await settle(2)
    expect(scrolled).toHaveLength(3)
    expect(scrolled[2].element).toBe(w.get('[data-panel="team-detail"]').element)
    expect(w.get('[data-testid="team-detail-name"]').text()).toBe('QA팀')
  })

  it('a new team is picked and scrolled to after the list is read again; the reading itself does not scroll', async () => {
    const { calls: scrolled } = scrollIntoViewCapture()
    const w = await open()
    const NEW = { team_id: 't9', name: '개발팀', is_active: true, member_count: 0, workspaces: [] }
    teamList = [...TEAMS, NEW]
    DETAILS.t9 = { ...NEW, members: [], workspaces: [], project_roles: [], can_manage: true }
    apiFake.on('POST /api/v1/teams', changeAnswer([], NEW))
    await w.get('[data-testid="team-create"]').trigger('click')
    await w.get('[data-testid="team-name"]').setValue('개발팀')
    await w.get('[data-testid="team-name-confirm"]').trigger('click')
    await settle(3)
    expect(callLog().filter((c) => c === 'GET /api/v1/teams')).toHaveLength(2)
    expect(w.get('[data-testid="team-detail-name"]').text()).toBe('개발팀')
    expect(scrolled).toHaveLength(1)
    expect(scrolled[0].element).toBe(w.get('[data-panel="team-detail"]').element)
  })

  it('a change to the picked team reads the list again without scrolling', async () => {
    const { calls: scrolled } = scrollIntoViewCapture()
    const w = await open()
    apiFake.on('DELETE /api/v1/teams/:id/members/:user', changeAnswer())
    await w.get('[data-team="t1"]').trigger('click')
    await settle(2)
    expect(scrolled).toHaveLength(1)
    await w.get('[data-testid="team-member-remove-u2"]').trigger('click')
    await settle(3)
    expect(callLog().filter((c) => c === 'GET /api/v1/teams')).toHaveLength(2)
    expect(scrolled).toHaveLength(1)
  })

  it('a long list of workspaces or roles stays on one line with the whole text as its title', async () => {
    const w = await open()
    for (const id of ['team-workspaces', 'team-roles']) {
      const cell = w.get(`[data-team="t1"] [data-testid="${id}"]`)
      expect(cell.classes()).toContain('team-line')
      expect(cell.attributes('title')).toBe(cell.text())
    }
  })

  it('on a narrow window the table adds its sideways scrollbar to the 8-row height', async () => {
    const w = await open()
    const table = w.get('[data-testid="teams-table"]').element as HTMLElement
    Object.defineProperty(table, 'offsetHeight', { configurable: true, value: 521 })
    Object.defineProperty(table, 'clientHeight', { configurable: true, value: 504 })
    Object.defineProperty(table, 'clientTop', { configurable: true, value: 1 })
    window.dispatchEvent(new Event('resize'))
    await settle(3)
    expect(table.style.getPropertyValue('--teams-bar')).toBe('15px')
  })
})
