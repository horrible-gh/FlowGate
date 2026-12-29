import { afterEach, beforeAll, beforeEach, describe, expect, it } from 'vitest'
import { apiFake } from '@testkit/network/apiFake'
import {
  ADMIN_ME,
  PERMISSION_LIST_READS,
  expectStartupLoadingOnly,
  locationPath,
  managementRequests,
  pageElement,
  requestLines,
  serveStartup,
  startApp,
  storeToken,
  type StartScreen,
  unmountStartedApp,
  warmApp,
} from '@testkit/seed/app/appBootstrap'
import { STARTUP_ROUTE, STARTUP_VIEW } from '@testkit/seed/features/settings/components/startupFixtures'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'

// An administrator's settings screens open from a direct entry too, and each starts its own reads only after /auth/me
// answered: the view, the project list GET and then that project's own GETs.

beforeAll(async () => {
  await warmApp()
  await Promise.all([
    import('@/features/settings/views/SystemUsersView.vue'),
    import('@/features/settings/views/SystemAgentSettingsView.vue'),
    import('@/features/settings/views/ProjectSettingsLayout.vue'),
    import('@/features/settings/views/ProjectPathsReadView.vue'),
    import('@/features/settings/views/ProjectGitReadView.vue'),
  ])
})

beforeEach(() => {
  storeToken()
})

afterEach(() => {
  unmountStartedApp()
})

describe('an administrator opening a settings screen directly', () => {
  it('mounts the Users view and starts its GET only after the answer', async () => {
    const { me } = serveStartup()
    const router = await startApp('/settings/manage/users', ['users'])
    expectStartupLoadingOnly(router, '/settings/manage/users')

    me.release(apiFake.ok(ADMIN_ME))
    await waitUntil(() => pageElement('[data-panel="users"]') !== null)
    await settle()

    expect(router.currentRoute.value.fullPath).toBe('/settings/manage/users')
    expect(locationPath()).toBe('/app/settings/manage/users')
    expect(pageElement('[data-testid="app-startup-loading"]')).toBeNull()
    expect(pageElement('.gui-app-shell [data-panel="users"]')).not.toBeNull()
    expect(requestLines()[0]).toBe('GET /auth/me')
    // Besides the permission list reads of the settings menu: the view's one GET.
    expect(managementRequests().filter((line) => !PERMISSION_LIST_READS.includes(line))).toEqual(['GET /api/v1/system/users'])
  })

  // The registered System Agent is judged like the Users view: its view and its one GET start only now.
  it('mounts the System Agent view and starts its GET only after the answer', async () => {
    const { me } = serveStartup()
    apiFake.on(STARTUP_ROUTE, apiFake.ok(STARTUP_VIEW))
    const router = await startApp('/settings/system/agents', ['agents'])
    expectStartupLoadingOnly(router, '/settings/system/agents')

    me.release(apiFake.ok(ADMIN_ME))
    await waitUntil(() => pageElement('[data-panel="system-agents"]') !== null)
    await settle()

    expect(router.currentRoute.value.fullPath).toBe('/settings/system/agents')
    expect(locationPath()).toBe('/app/settings/system/agents')
    expect(pageElement('[data-testid="app-startup-loading"]')).toBeNull()
    expect(pageElement('.gui-app-shell [data-panel="system-agents"]')).not.toBeNull()
    expect(requestLines()[0]).toBe('GET /auth/me')
    // The settings shell reads the project list and the system navigation's startup status.
    expect(managementRequests()).toEqual(['GET /api/v1/projects?status=all', STARTUP_ROUTE, 'GET /api/v1/system/agents'])
  })

  // The all-projects table lives on the project selection (the former System > All projects address redirects there),
  // and the project sections read the project list first and then their own data.
  it.each([
    ['/settings/project', '[data-card="all-projects"]', ['GET /api/v1/projects?status=all'], '/settings/project', ['projectLayout']],
    ['/settings/system/projects', '[data-card="all-projects"]', ['GET /api/v1/projects?status=all'], '/settings/project', ['projectLayout']],
    ['/settings/project/p1/paths', '[data-panel="project-paths"]', ['GET /api/v1/projects?status=all', 'GET /api/v1/projects/p1/storage-root'], '/settings/project/p1/paths', ['projectLayout', 'projectPaths']],
    ['/settings/project/p1/git', '[data-panel="project-git"]', ['GET /api/v1/projects?status=all', 'GET /api/v1/projects/p1/settings', 'GET /api/v1/projects/p1/git/config'], '/settings/project/p1/git', ['projectLayout', 'projectGit']],
  ] as [string, string, string[], string, StartScreen[]][])('%s opens its view and starts its GETs only after the answer', async (url, panel, calls, shown, screens) => {
    const { me } = serveStartup()
    const router = await startApp(url, screens)
    expectStartupLoadingOnly(router, url)

    me.release(apiFake.ok(ADMIN_ME))
    await waitUntil(() => pageElement(panel) !== null)
    await settle()

    expect(router.currentRoute.value.fullPath).toBe(shown)
    expect(locationPath()).toBe(`/app${shown}`)
    expect(pageElement('[data-testid="app-startup-loading"]')).toBeNull()
    expect(pageElement(`.gui-app-shell ${panel}`)).not.toBeNull()
    expect(requestLines()[0]).toBe('GET /auth/me')
    expect(managementRequests()).toEqual(calls)
  })
})
