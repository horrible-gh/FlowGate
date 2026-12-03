import { existsSync, readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h } from 'vue'
import { createMemoryHistory, createRouter, RouterView } from 'vue-router'

// Settings menu move: Users goes from System to Manage (/settings/manage/users, still system.user.read),
// and the all-projects table leaves the System menu for the project selection screen, where a system
// administrator sees it before choosing a project. The former addresses redirect to the new ones.

vi.mock('@/features/settings/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/features/settings/api')>()
  const mocked: Record<string, unknown> = { SettingsRequestError: actual.SettingsRequestError }
  for (const [name, value] of Object.entries(actual)) {
    if (typeof value === 'function' && name !== 'SettingsRequestError') mocked[name] = vi.fn()
  }
  return mocked
})

// The shared capability store reads the visible projects from GET /api/v1/projects.
const shared = vi.hoisted(() => ({ projectRows: [] as unknown[] }))
vi.mock('@shared/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@shared/api')>()),
  getRequest: vi.fn(async (path: string) => {
    if (path === '/api/v1/projects') return { data: { projects: shared.projectRows } }
    throw new Error(`unexpected GET ${path}`)
  }),
}))

import i18n from '@shared/i18n'
import { registerAppMessages } from '@/app/i18n'
import appRouter from '@/app/router/index'
import { setCurrentUser } from '@/core/auth/currentUser'
import * as api from '@/features/settings/api'
import { resetSettingsAccess } from '@/features/settings/capabilities'
import { SETTINGS_PAGES } from '@/features/settings/settingsMenu'
import ProjectSettingsLayout from '@/features/settings/views/ProjectSettingsLayout.vue'
import { ensureProjectCapabilityList, parseCapabilities, setSystemCapabilities } from '@shared/permissions/capabilities'
import { PROJECT_ACTIONS, SYSTEM_ACTIONS, resetCapabilities, setCurrentUserWithCaps, wireBlock } from '../../helpers/capabilities'

registerAppMessages(i18n)
const m = vi.mocked(api)

const SRC = resolve(__dirname, '../../../src')
const source = (path: string) => readFileSync(resolve(SRC, path), 'utf8')

/** The system block of /auth/me allowing exactly `allowed`. */
const grantSystem = (allowed: readonly string[]) => setSystemCapabilities(parseCapabilities(wireBlock(
  SYSTEM_ACTIONS, null, Object.fromEntries(SYSTEM_ACTIONS.filter((a) => !allowed.includes(a)).map((a) => [a, { reason: 'system_admin_only' }])))))

const ROWS = [
  { project_id: 'p1', project_name: 'Alpha', description: 'First project', is_active: 1, modules: [{ name: 'v01' }] },
  { project_id: 'p2', project_name: 'Bravo', description: null, is_active: 0, modules: [] },
  { project_id: 'p3', project_name: 'Charlie', description: null, is_active: 1, modules: [{ name: 'main' }] },
]

beforeEach(() => {
  i18n.global.locale.value = 'ko'
  for (const fn of Object.values(m)) if (typeof fn === 'function' && 'mockReset' in fn) (fn as ReturnType<typeof vi.fn>).mockReset()
  m.listWorkspaces.mockResolvedValue({ can_create: false, workspaces: [] } as never)
  m.listAllProjects.mockResolvedValue(ROWS as never)
  m.listSystemUsers.mockReturnValue(new Promise(() => undefined) as never)
  resetSettingsAccess()
  resetCapabilities()
  shared.projectRows = []
  setCurrentUser(null)
  window.__accessToken__ = 'token-settings-menu-move'
})

afterEach(() => {
  resetSettingsAccess()
  setCurrentUserWithCaps(null)
  delete window.__accessToken__
})

describe('menu definition', () => {
  it('Manage lists Users, Teams, Workspaces in that order with three different icons', () => {
    const manage = SETTINGS_PAGES.filter((page) => page.scope === 'manage')
    expect(manage.map((page) => page.key)).toEqual(['users', 'teams', 'workspace'])
    expect(manage.map((page) => page.icon)).toEqual(['user', 'users', 'grid'])
    const users = manage[0]
    expect(users).toMatchObject({ path: '/settings/manage/users', routeName: 'settings-manage-users', requires: { system: ['system.user.read'] } })
    // Users reads the existing /system/users API, so it is not limited to servers that report capabilities.
    expect(users.modern).toBeUndefined()
  })

  it('System no longer lists Users or All projects, and its pages need no "accounts" group', () => {
    const system = SETTINGS_PAGES.filter((page) => page.scope === 'system')
    expect(system.map((page) => page.key)).toEqual(['general', 'connection', 'keys', 'logs', 'voice', 'work', 'commands', 'env', 'agents'])
    expect(SETTINGS_PAGES.some((page) => /^\/settings\/system\/(users|projects)/.test(page.path))).toBe(false)
    expect(system.map((page) => page.groupKey)).not.toContain('gui.settings.system_groups.accounts')
  })
})

describe('links and clean-up', () => {
  it('the workspace and security screens link to the new Users address', () => {
    expect(source('features/settings/views/WorkspaceDetailView.vue')).toContain('to="/settings/manage/users?create=1"')
    expect(source('features/settings/views/SystemSecurityView.vue')).toContain('to="/settings/manage/users#2fa=none"')
    for (const path of ['features/settings/views/WorkspaceDetailView.vue', 'features/settings/views/SystemSecurityView.vue']) {
      expect(source(path)).not.toContain('/settings/system/users')
    }
  })

  it('the former all-projects view and its three message keys are gone in ko / en / ja; the table keys stay', () => {
    expect(existsSync(resolve(SRC, 'features/settings/views/SystemProjectsReadView.vue'))).toBe(false)
    for (const locale of ['ko', 'en', 'ja']) {
      for (const key of ['gui.settings.system_nav.projects', 'gui.settings.page_sub.system_projects', 'gui.settings.system_groups.accounts']) {
        expect(i18n.global.te(key, locale), `${locale} ${key}`).toBe(false)
      }
      expect(i18n.global.te('gui.settings.projects.filters.inactive', locale)).toBe(true)
      expect(i18n.global.te('gui.settings.system_groups.server', locale)).toBe(true)
    }
  })
})

describe('former addresses on the app router', () => {
  async function go(url: string) {
    await appRouter.push(url)
    await flushPromises()
    return appRouter.currentRoute.value
  }

  beforeEach(async () => {
    setCurrentUserWithCaps({ username: 'admin', email: null, isAdmin: true })
    await go('/')
  })

  it('/settings/system/users opens /settings/manage/users with its query and hash', async () => {
    const route = await go('/settings/system/users?create=1#2fa=none')
    expect(route.fullPath).toBe('/settings/manage/users?create=1#2fa=none')
    expect(route.name).toBe('settings-manage-users')
    expect(route.query).toEqual({ create: '1' })
    expect(route.hash).toBe('#2fa=none')
  })

  it('/settings/system/projects opens the project selection', async () => {
    const route = await go('/settings/system/projects')
    expect(route.fullPath).toBe('/settings/project')
    expect(route.name).toBe('settings-project')
  })

  // F127-2: AI 실행 became AI 작업; 서버 시작 설정 was split by subject and starts with 접속.
  it('/settings/system/run opens AI 작업 and /settings/system/startup opens 접속', async () => {
    expect((await go('/settings/system/run')).name).toBe('settings-system-work')
    await go('/')
    expect((await go('/settings/system/startup')).name).toBe('settings-system-connection')
    await go('/')
    expect((await go('/settings/system/connection')).fullPath).toBe('/settings/system/connection')
  })

  // F127-2: the URL follows the same rule as the menu. A read-only account (system.settings.read) opens 일반 only;
  // typing a managing screen, or a former address that redirects to one, lands on the overview.
  it('a read-only account is sent to the overview from every managing System screen and from run / startup', async () => {
    setCurrentUser({ username: 'viewer', email: null, isAdmin: false })
    grantSystem(['system.settings.read'])
    expect((await go('/settings/system/general')).name).toBe('settings-system-general')
    for (const url of ['connection', 'keys', 'logs', 'work', 'commands', 'voice', 'agents', 'env', 'run', 'startup?x=1#y'].map((s) => `/settings/system/${s}`)) {
      await go('/')
      expect((await go(url)).fullPath, url).toBe('/settings')
    }
  })

  it('a delegated manager (system.settings.manage, not an administrator) opens the managing screens and 환경변수 · PATH', async () => {
    setCurrentUser({ username: 'delegated', email: null, isAdmin: false })
    grantSystem(['system.settings.read', 'system.settings.manage'])
    for (const [url, name] of [
      ['/settings/system/keys', 'settings-system-keys'],
      ['/settings/system/logs', 'settings-system-logs'],
      ['/settings/system/commands', 'settings-system-commands'],
      ['/settings/system/env', 'settings-system-env'],
      ['/settings/system/run', 'settings-system-work'],
      ['/settings/system/startup', 'settings-system-connection'],
    ]) {
      await go('/')
      expect((await go(url)).name, url).toBe(name)
    }
  })

  it('a person with system.user.read only opens Manage › Users (new and former address)', async () => {
    setCurrentUser({ username: 'helpdesk', email: null, isAdmin: false })
    grantSystem(['system.user.read'])
    expect((await go('/settings/manage/users')).name).toBe('settings-manage-users')
    await go('/')
    expect((await go('/settings/system/users')).name).toBe('settings-manage-users')
  })

  it('a person without system.user.read is sent to the overview from both addresses; no users request', async () => {
    setCurrentUserWithCaps({ username: 'kim', email: null, isAdmin: false })
    expect((await go('/settings/manage/users')).fullPath).toBe('/settings')
    await go('/')
    expect((await go('/settings/system/users?create=1')).fullPath).toBe('/settings')
    expect(m.listSystemUsers).not.toHaveBeenCalled()
  })
})

describe('project selection: the all-projects table', () => {
  let wrapper: VueWrapper | null = null

  afterEach(() => {
    wrapper?.unmount()
    wrapper = null
  })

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
    wrapper = mount(Host, { global: { plugins: [i18n, router], stubs: { teleport: true } } })
    await flushPromises()
    return { w: wrapper, router }
  }

  const rowIds = (w: VueWrapper) => w.findAll('[data-project-row]').map((row) => row.attributes('data-project-row'))

  it('a system administrator sees every project, active and inactive, instead of the hint', async () => {
    setCurrentUserWithCaps({ username: 'admin', email: null, isAdmin: true })
    const { w } = await openSelection()
    const table = w.get('[data-panel="project-select"] [data-card="all-projects"]')
    expect(w.find('[data-testid="project-select-hint"]').exists()).toBe(false)
    expect(rowIds(w)).toEqual(['p1', 'p2', 'p3'])
    expect(table.findAll('[data-project-row]').map((row) => Array.from(row.element.children).slice(0, 5).map((c) => c.textContent?.trim()))).toEqual([
      ['p1', 'Alpha', 'First project', '활성', 'v01'],
      ['p2', 'Bravo', '—', '비활성', '—'],
      ['p3', 'Charlie', '—', '활성', 'main'],
    ])
    expect(table.findAll('button').map((b) => b.attributes('data-filter'))).toEqual(['all', 'active', 'inactive'])
    expect(table.findAll('input, select, textarea, form')).toHaveLength(0)
  })

  it('the filter is a display rule only: no request, and the counts follow the rows', async () => {
    setCurrentUserWithCaps({ username: 'admin', email: null, isAdmin: true })
    const { w } = await openSelection()
    const calls = m.listAllProjects.mock.calls.length
    expect(w.get('[data-filter="all"] .n').text()).toBe('3')
    expect(w.get('[data-filter="active"] .n').text()).toBe('2')
    expect(w.get('[data-filter="inactive"] .n').text()).toBe('1')
    await w.get('[data-filter="inactive"]').trigger('click')
    expect(rowIds(w)).toEqual(['p2'])
    await w.get('[data-filter="active"]').trigger('click')
    expect(rowIds(w)).toEqual(['p1', 'p3'])
    await w.get('[data-filter="all"]').trigger('click')
    expect(rowIds(w)).toEqual(['p1', 'p2', 'p3'])
    await flushPromises()
    expect(m.listAllProjects.mock.calls.length).toBe(calls)
    expect(m.getProjectStorageRoot).not.toHaveBeenCalled()
    expect(m.getProjectGitConfig).not.toHaveBeenCalled()
  })

  it('a row opens the first section of that project', async () => {
    setCurrentUserWithCaps({ username: 'admin', email: null, isAdmin: true })
    const { w, router } = await openSelection()
    expect(w.get('[data-project-row="p2"]').attributes('href')).toBe('/app/settings/project/p2/general')
    await w.get('[data-project-row="p2"]').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.fullPath).toBe('/settings/project/p2/general')
    expect(w.find('[data-card="all-projects"]').exists()).toBe(false)
  })

  it('a project administrator without system.settings.read keeps the selection hint and gets no table', async () => {
    setCurrentUserWithCaps({ username: 'pa', email: null, isAdmin: false })
    shared.projectRows = [{ project_id: 'p1', capabilities: wireBlock(PROJECT_ACTIONS, 'role_admin') }]
    await ensureProjectCapabilityList()
    const { w } = await openSelection()
    expect(m.listAllProjects).toHaveBeenCalled()
    expect(w.find('[data-testid="project-select-hint"]').exists()).toBe(true)
    expect(w.find('[data-card="all-projects"]').exists()).toBe(false)
    expect(w.find('[data-project-row]').exists()).toBe(false)
  })

  it('an older server (no capabilities) shows the table to an administrator, as its menus do', async () => {
    setCurrentUser({ username: 'admin', email: null, isAdmin: true })
    const { w } = await openSelection()
    expect(rowIds(w)).toEqual(['p1', 'p2', 'p3'])
  })
})
