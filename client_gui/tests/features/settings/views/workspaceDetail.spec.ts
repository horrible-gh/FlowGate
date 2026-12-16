import { mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'
import i18n from '@shared/i18n'
import { registerAppMessages } from '@/app/i18n'
import { setCurrentUser } from '@/core/auth/currentUser'
import { serveSeededUserRefresh } from '@testkit/seed/shared/permissions/capabilities'
import { resetSettingsAccess, loadSettingsAccess } from '@/features/settings/capabilities'
import WorkspaceDetailView from '@/features/settings/views/WorkspaceDetailView.vue'
import { apiFake } from '@testkit/network/apiFake'
import { settle } from '@testkit/time/settle'
import { block, serveAccessLists, settingsPageRoutes } from '@testkit/seed/features/settings/settingsReplies'

// The workspace settings screen keeps the teams entry in its navigation next to the workspace entry.

registerAppMessages(i18n)

const WORKSPACE_ACTIONS = ['workspace.view', 'workspace.member.manage', 'workspace.team.manage', 'workspace.admin', 'workspace.project.create']
const MEMBER_ACTIONS = ['project.member.read', 'project.member.manage']

const DETAIL = {
  workspace_id: 'w1', name: 'WS 1', status: 'active', is_default: true, member_count: 0, project_count: 0, ai_policy_mode: 'off', owner: null,
  my_role: 'admin', can_manage: true, can_admin: false, capabilities: block(WORKSPACE_ACTIONS, WORKSPACE_ACTIONS),
  members: [], projects: [], active_project_count: 0,
  access: { defaults: { owner: 'admin', admin: 'admin', member: 'dev' }, exceptions: [] },
  policy: { ai_mode: 'off', allowlist: [], project_create: 'members' },
}

beforeEach(() => {
  i18n.global.locale.value = 'ko'
  setCurrentUser({ username: 'pa', email: null, isAdmin: false, capabilities: block(['system.settings.read', 'system.user.read'], []) })
  serveSeededUserRefresh()
  serveAccessLists([{
    workspace_id: 'w1', name: 'WS 1', status: 'active', is_default: true, member_count: 3, project_count: 1, ai_policy_mode: 'off', owner: null,
    my_role: 'admin', can_manage: true, can_admin: false, capabilities: block(WORKSPACE_ACTIONS, WORKSPACE_ACTIONS),
  }], [{ project_id: 'p1', project_name: 'P1', description: null, is_active: 1, modules: [], capabilities: block(MEMBER_ACTIONS, MEMBER_ACTIONS) }])
  apiFake.on('GET /api/v1/workspaces/w1', apiFake.ok(DETAIL))
  apiFake.on('GET /api/v1/workspaces/w1/teams', apiFake.ok({ teams: [] }))
})

afterEach(() => {
  resetSettingsAccess()
  setCurrentUser(null)
})

describe('Management › Workspace settings (one workspace)', () => {
  it('teams stays listed next to the workspace settings when the settings screen is opened', async () => {
    resetSettingsAccess()
    await loadSettingsAccess(true)
    const router = createRouter({
      history: createMemoryHistory('/app'),
      routes: [{ path: '/:rest(.*)*', component: { template: '<div />' } }, ...settingsPageRoutes()],
    })
    await router.push('/settings')
    const w = mount(WorkspaceDetailView, { props: { workspaceId: 'w1' }, global: { plugins: [i18n, router], stubs: { teleport: true } } })
    await settle(3)
    const keys = w.findAll('[data-subnav]').map((item) => item.attributes('data-subnav'))
    expect(keys).toEqual(expect.arrayContaining(['teams', 'workspace', 'members', 'projects']))
    expect(w.get('[data-subnav="workspace"]').attributes('aria-current')).toBe('page')
    expect(w.get('[data-subnav="teams"]').attributes('href')).toBe('/app/settings/manage/teams')
  })
})
