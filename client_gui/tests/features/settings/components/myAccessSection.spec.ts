import { mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'
import i18n from '@shared/i18n'
import { registerAppMessages } from '@/app/i18n'
import { setCurrentUser, type CapabilityBlock } from '@/core/auth/currentUser'
import { loadSettingsAccess, resetSettingsAccess } from '@/features/settings/capabilities'
import MyAccessSection from '@/features/settings/components/MyAccessSection.vue'
import { settle } from '@testkit/time/settle'
import { block, callLog, serveAccessLists, settingsPageRoutes } from '@testkit/seed/features/settings/settingsReplies'

// The account screen's "my teams, projects and roles" section. It reads the workspace and project lists only when the person has a team or a project role.

registerAppMessages(i18n)

const SYSTEM_ACTIONS = ['system.settings.read', 'system.user.read']
const WORKSPACE_ACTIONS = ['workspace.view', 'workspace.member.manage', 'workspace.team.manage']
const ME = { username: 'pa', email: null, isAdmin: false, capabilities: block(SYSTEM_ACTIONS, []) }

const projectCaps: CapabilityBlock = {
  role: 'role_developer',
  sources: [{ kind: 'direct', role: 'role_reviewer' }, { kind: 'team', team_id: 't1', name: '디자인팀', role: 'role_developer' }],
  actions: {
    'project.document.update': { allowed: true },
    'project.run': { allowed: true },
    'project.document.approve': { allowed: false, reason: 'role_limit', minimum_role: 'role_reviewer' },
  },
} as CapabilityBlock

const listReads = (): string[] => callLog().filter((call) => call.startsWith('GET /api/v1/workspaces') || call.startsWith('GET /api/v1/projects'))

async function mountSection() {
  const router = createRouter({
    history: createMemoryHistory('/app'),
    routes: [{ path: '/:rest(.*)*', component: { template: '<div />' } }, ...settingsPageRoutes()],
  })
  await router.push('/settings')
  const w = mount(MyAccessSection, { global: { plugins: [i18n, router], stubs: { teleport: true } } })
  await settle(3)
  return w
}

beforeEach(() => {
  i18n.global.locale.value = 'ko'
})

afterEach(() => {
  resetSettingsAccess()
  setCurrentUser(null)
})

describe('My settings › Account › My teams · Project · Role', () => {
  it('shows the teams, the final role, where it came from and what the server allows', async () => {
    setCurrentUser({
      ...ME,
      teams: [{ team_id: 't1', name: '디자인팀', workspace_id: 'w1' }],
      projects: [{ project_id: 'p1', role: 'role_developer', sources: ['direct', 'team'], grants: { direct: 'role_reviewer', team: 'role_developer' } }],
    })
    serveAccessLists([{
      workspace_id: 'w1', name: 'WS 1', status: 'active', is_default: true, member_count: 3, project_count: 1, ai_policy_mode: 'off', owner: null,
      my_role: 'admin', can_manage: true, can_admin: false, capabilities: block(WORKSPACE_ACTIONS, ['workspace.view']),
    }], [{ project_id: 'p1', project_name: 'P1', description: null, is_active: 1, modules: [], capabilities: projectCaps }])
    resetSettingsAccess()
    await loadSettingsAccess(true)
    const w = await mountSection()
    expect(w.get('[data-my-team="t1"]').text()).toContain('디자인팀')
    expect(w.get('[data-my-team="t1"]').text()).toContain('WS 1')
    const row = w.get('[data-my-project="p1"]')
    expect(row.text()).toContain('P1')
    expect(row.get('[data-testid="my-project-role"]').text()).toBe('개발자')
    expect(row.get('[data-testid="my-project-source"]').text()).toContain('직접: 리뷰어')
    expect(row.get('[data-testid="my-project-source"]').text()).toContain('팀: 개발자')
    expect(row.get('[data-testid="my-project-source"]').text()).toContain('디자인팀')
    const actions = row.get('[data-testid="my-project-actions"]').text()
    expect(actions).toContain('편집')
    expect(actions).toContain('실행')
    expect(actions).not.toContain('승인') // the server marked approve refused
  })

  it('reads the project and workspace lists only when the person has a team or a project role', async () => {
    setCurrentUser({ ...ME, teams: [], projects: [] })
    const w = await mountSection()
    expect(listReads()).toEqual([])
    expect(w.get('[data-testid="my-teams-empty"]').exists()).toBe(true)
    expect(w.get('[data-testid="my-projects-empty"]').exists()).toBe(true)
  })

  it('draws nothing on an older server without capabilities', async () => {
    setCurrentUser({ username: 'kim', email: null, isAdmin: false })
    const w = await mountSection()
    expect(w.find('[data-card="my-access"]').exists()).toBe(false)
    expect(listReads()).toEqual([])
  })
})
