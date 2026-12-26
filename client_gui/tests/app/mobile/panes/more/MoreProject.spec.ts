import type { VueWrapper } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { useMobileContext } from '@/app/mobile/mobileContext'
import MoreProject from '@/app/mobile/panes/more/MoreProject.vue'
import { setCurrentUser } from '@/core/auth/currentUser'
import { useProjectStore } from '@/features/project'
import { resetSettingsAccess } from '@/features/settings/capabilities'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake } from '@testkit/network/apiFake'
import { block, serveAccessLists, signIn } from '@testkit/seed/features/settings/settingsReplies'
import { resetCapabilities } from '@testkit/seed/shared/permissions/capabilities'
import { waitUntil } from '@testkit/time/waitUntil'

// More › Projects on a phone: the projects by name, one project's screens and the way to its flows.

const ACTIONS = ['project.settings.read', 'project.member.read', 'project.member.manage']
const row = (id: string, name: string, active: number, allowed: string[]) =>
  ({ project_id: id, project_name: name, description: null, is_active: active, modules: [], capabilities: block(ACTIONS, allowed) })
const ctx = useMobileContext()

function person(systemAllowed: string[]) {
  setCurrentUser({ username: 'pa', email: null, isAdmin: false, capabilities: block(['system.settings.read'], systemAllowed) })
}

async function mountScreen() {
  const { wrapper } = await mountApp(MoreProject, { route: '/' })
  await waitUntil(() => wrapper.find('.mrow, .ui-empty-state').exists())
  return wrapper
}

const names = (wrapper: VueWrapper) => wrapper.findAll('.mrow').map((item) => item.text().replace('›', ''))
const tabs = (wrapper: VueWrapper) => wrapper.findAll('.mchips [role="tab"]').map((tab) => tab.text())

beforeEach(() => {
  signIn()
  resetCapabilities()
  resetSettingsAccess()
  person(['system.settings.read'])
  ctx.showTab('more')
  serveAccessLists([], [row('p1', 'Alpha', 1, ACTIONS), row('p2', 'Beta', 0, ['project.settings.read'])])
  apiFake.on('GET /rbac/projects/p1/members', apiFake.ok([{ user_id: 'u2', project_id: 'p1', role_id: 'role_reviewer', username: '이두리', email: 'lee@x' }]))
  apiFake.on('GET /rbac/projects/p1/team-roles', apiFake.ok({ teams: [] }))
  apiFake.on('GET /rbac/projects/p1/member-candidates', apiFake.ok({ users: [], teams: [] }))
})

afterEach(() => {
  resetSettingsAccess()
  setCurrentUser(null)
  ctx.showTab('home')
})

describe('More › Projects', () => {
  it('marks an inactive project, finds one by name and offers only the screens it allows', async () => {
    const wrapper = await mountScreen()
    expect(names(wrapper)).toEqual(['Alpha', 'Beta비활성'])
    await wrapper.get('[data-test="mobile-more-project-search"]').setValue('bet')
    expect(names(wrapper)).toEqual(['Beta비활성'])
    await wrapper.get('.mrow').trigger('click')
    await waitUntil(() => tabs(wrapper).length === 3)
    expect(wrapper.get('h1').text()).toBe('Beta')
    expect(wrapper.get('[data-test="mobile-more-project-flows"]').attributes('disabled')).toBeDefined()
    await wrapper.get('.mhead-back').trigger('click')
    expect(names(wrapper)).toEqual(['Beta비활성'])
    await wrapper.get('.mhead-back').trigger('click')
    expect(wrapper.emitted('back')).toHaveLength(1)
  })

  it('lists the members as rows and opens one with its role and removal', async () => {
    const wrapper = await mountScreen()
    await wrapper.get('.mrow').trigger('click')
    await waitUntil(() => tabs(wrapper).length === 4)
    await wrapper.get('.mchips [data-tab="members"]').trigger('click')
    await waitUntil(() => wrapper.find('[data-member-row="user:u2"]').exists())
    expect(wrapper.find('.fgs-dtable').exists()).toBe(false)
    await wrapper.get('[data-member-row="user:u2"]').trigger('click')
    const role = document.querySelector<HTMLSelectElement>('.ui-modal-surface [data-testid="role-user:u2"]')
    expect(role?.value).toBe('role_reviewer')
    expect(document.querySelector('.ui-modal-surface [data-testid="remove-user:u2"]')).not.toBeNull()
  })

  it('opens the project and shows its flows', async () => {
    const wrapper = await mountScreen()
    await wrapper.get('.mrow').trigger('click')
    await wrapper.get('[data-test="mobile-more-project-flows"]').trigger('click')
    expect(useProjectStore().currentProjectId).toBe('p1')
    expect([ctx.state.tab, ctx.state.homeStep]).toEqual(['home', 'flows'])
  })

  it('says so when no project screen is allowed, as on the PC', async () => {
    person([])
    serveAccessLists([], [row('p1', 'Alpha', 1, [])])
    const wrapper = await mountScreen()
    expect(wrapper.text()).toContain('프로젝트 목록을 볼 권한이 없습니다')
    expect(names(wrapper)).toEqual([])
  })
})
