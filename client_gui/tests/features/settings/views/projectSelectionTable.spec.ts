import { mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it } from 'vitest'
import { defineComponent, h } from 'vue'
import { createMemoryHistory, createRouter, RouterView } from 'vue-router'
import i18n from '@shared/i18n'
import { registerAppMessages } from '@/app/i18n'
import { setCurrentUser } from '@/core/auth/currentUser'
import { resetSettingsAccess } from '@/features/settings/capabilities'
import { SETTINGS_PAGES } from '@/features/settings/settingsMenu'
import ProjectSettingsLayout from '@/features/settings/views/ProjectSettingsLayout.vue'
import { ensureProjectCapabilityList } from '@shared/permissions/capabilities'
import { apiFake } from '@testkit/network/apiFake'
import { settle } from '@testkit/time/settle'
import { callLog, signIn } from '@testkit/seed/features/settings/settingsReplies'
import { PROJECT_ACTIONS, resetCapabilities, setCurrentUserWithCaps, wireBlock } from '@testkit/seed/shared/permissions/capabilities'

// The project selection area holds the all-projects table for a person who may read the system settings.

registerAppMessages(i18n)

const ROWS = [
  { project_id: 'p1', project_name: 'Alpha', description: 'First project', is_active: 1, modules: [{ name: 'v01' }, { name: 'v02' }] },
  { project_id: 'p2', project_name: 'Bravo', description: null, is_active: 0, modules: [] },
  { project_id: 'p3', project_name: 'Charlie', description: null, is_active: 1, modules: [{ name: 'main' }] },
]

/** The rows the capability probe (status=active) answers: the projects this person can see. */
let capRows: unknown[] = []

async function openSelection() {
  const stub = { template: '<div />' }
  const router = createRouter({
    history: createMemoryHistory('/app'),
    routes: [
      ...SETTINGS_PAGES.filter((page) => page.routeName !== 'settings-project').map((page) => ({ path: page.path, name: page.routeName, component: stub })),
      {
        path: '/settings/project',
        component: ProjectSettingsLayout,
        children: [
          { path: '', name: 'settings-project', component: stub },
          { path: ':projectId/general', name: 'settings-project-general', component: stub },
          { path: ':projectId/paths', name: 'settings-project-paths', component: stub },
          { path: ':projectId/git', name: 'settings-project-git', component: stub },
        ],
      },
      { path: '/:rest(.*)*', component: stub },
    ],
  })
  await router.push('/settings/project')
  const Host = defineComponent({ render: () => h(RouterView) })
  const w = mount(Host, { global: { plugins: [i18n, router], stubs: { teleport: true } } })
  await settle(3)
  return { w, router }
}

const rowIds = (w: Awaited<ReturnType<typeof openSelection>>['w']) => w.findAll('[data-project-row]').map((row) => row.attributes('data-project-row'))

beforeEach(() => {
  i18n.global.locale.value = 'ko'
  resetCapabilities()
  resetSettingsAccess()
  signIn('token-projects-0076')
  capRows = []
  apiFake.on('GET /api/v1/workspaces', apiFake.ok({ can_create: false, workspaces: [] }))
  apiFake.on('GET /api/v1/projects', (request) => apiFake.ok({ projects: request.query.status === 'active' ? capRows : ROWS }))
})

describe('project selection: the all-projects table', () => {
  it('a system administrator sees every project, active and inactive, instead of the hint', async () => {
    setCurrentUserWithCaps({ username: 'admin', email: null, isAdmin: true })
    const { w } = await openSelection()
    const table = w.get('[data-panel="project-select"] [data-card="all-projects"]')
    expect(w.find('[data-testid="project-select-hint"]').exists()).toBe(false)
    expect(rowIds(w)).toEqual(['p1', 'p2', 'p3'])
    expect(table.findAll('[data-project-row]').map((row) => Array.from(row.element.children).slice(0, 5).map((c) => c.textContent?.trim()))).toEqual([
      ['p1', 'Alpha', 'First project', '활성', 'v01, v02'],
      ['p2', 'Bravo', '—', '비활성', '—'],
      ['p3', 'Charlie', '—', '활성', 'main'],
    ])
    expect(table.findAll('button').map((b) => b.attributes('data-filter'))).toEqual(['all', 'active', 'inactive'])
    expect(table.findAll('input, select, textarea, form')).toHaveLength(0)
  })

  it('has the whole description and every module name as the tooltip of a cell that may be cut', async () => {
    setCurrentUserWithCaps({ username: 'admin', email: null, isAdmin: true })
    const { w } = await openSelection()
    const titles = (id: string) => ['.desc', '.mods'].map((cell) => w.get(`[data-project-row="${id}"] ${cell}`).attributes('title'))
    expect(titles('p1')).toEqual(['First project', 'v01, v02'])
    expect(titles('p2')).toEqual([undefined, undefined])
  })

  it('the filter is a display rule only: no request, and the counts follow the rows', async () => {
    setCurrentUserWithCaps({ username: 'admin', email: null, isAdmin: true })
    const { w } = await openSelection()
    const before = callLog().length
    expect(w.get('[data-filter="all"] .n').text()).toBe('3')
    expect(w.get('[data-filter="active"] .n').text()).toBe('2')
    expect(w.get('[data-filter="inactive"] .n').text()).toBe('1')
    await w.get('[data-filter="inactive"]').trigger('click')
    expect(rowIds(w)).toEqual(['p2'])
    await w.get('[data-filter="active"]').trigger('click')
    expect(rowIds(w)).toEqual(['p1', 'p3'])
    await w.get('[data-filter="all"]').trigger('click')
    expect(rowIds(w)).toEqual(['p1', 'p2', 'p3'])
    await settle(2)
    expect(callLog().length).toBe(before)
    expect(callLog().filter((call) => /storage-root|git\/config/.test(call))).toEqual([])
  })

  it('a row opens the first section of that project', async () => {
    setCurrentUserWithCaps({ username: 'admin', email: null, isAdmin: true })
    const { w, router } = await openSelection()
    expect(w.get('[data-project-row="p2"]').attributes('href')).toBe('/app/settings/project/p2/general')
    await w.get('[data-project-row="p2"]').trigger('click')
    await settle(2)
    expect(router.currentRoute.value.fullPath).toBe('/settings/project/p2/general')
    expect(w.find('[data-card="all-projects"]').exists()).toBe(false)
  })

  it('a project administrator without system.settings.read keeps the selection hint and gets no table', async () => {
    setCurrentUserWithCaps({ username: 'pa', email: null, isAdmin: false })
    capRows = [{ project_id: 'p1', capabilities: wireBlock(PROJECT_ACTIONS, 'role_admin') }]
    await ensureProjectCapabilityList()
    const { w } = await openSelection()
    expect(callLog()).toContain('GET /api/v1/projects?status=all')
    expect(w.find('[data-testid="project-select-hint"]').exists()).toBe(true)
    expect(w.find('[data-card="all-projects"]').exists()).toBe(false)
    expect(w.find('[data-project-row]').exists()).toBe(false)
  })

  it('an older server without capabilities shows the table to an administrator, as its menus do', async () => {
    setCurrentUser({ username: 'admin', email: null, isAdmin: true })
    const { w } = await openSelection()
    expect(rowIds(w)).toEqual(['p1', 'p2', 'p3'])
  })
})
