import { afterEach, beforeAll, beforeEach, describe, expect, it } from 'vitest'
import { apiFake } from '@testkit/network/apiFake'
import {
  ADMIN_ME,
  MEMBER_ME,
  PERMISSION_LIST_READS,
  expectNoManagementDom,
  expectStartupLoadingOnly,
  locationPath,
  managementRequests,
  pageElement,
  requestLines,
  serveStartup,
  startApp,
  storeToken,
  unmountStartedApp,
  warmApp,
  watchFor,
} from '@testkit/seed/app/appBootstrap'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'

// The real start of /app: src/app/main.ts runs as the browser runs it (token, /auth/me, router install, mount on #app).
// /auth/me is held until the test answers it, so "before the answer" is what a direct entry or a refresh really shows.

// The former /settings/system/projects stays here: redirected, then judged like the new address.
const LOADING_URLS = ['/settings/system/agents', '/settings/project', '/settings/system/projects', '/settings/project/p1/paths', '/settings/project/p1/git']
// Manage > Users at its address and at the former one (redirected first) are checked on their own.
const USERS_URLS = ['/settings/manage/users', '/settings/system/users']

beforeAll(async () => {
  await warmApp()
  await import('@/features/settings/views/SettingsHubView.vue')
})

beforeEach(() => {
  storeToken()
})

afterEach(() => {
  unmountStartedApp()
})

describe('the start of /app shows a neutral loading state until /auth/me answers', () => {
  it.each(LOADING_URLS)('%s, answer without system actions, opens the overview with the access notice and sends no management request beyond menu permission reads', async (url) => {
    const { me } = serveStartup()
    const router = await startApp(url, ['hub'])
    expectStartupLoadingOnly(router, url)

    me.release(apiFake.ok(MEMBER_ME))
    await waitUntil(() => pageElement('.settings-hub') !== null)
    await settle()

    expect(router.currentRoute.value.fullPath).toBe('/settings')
    expect(locationPath()).toBe('/app/settings')
    expect(pageElement('[data-testid="app-startup-loading"]')).toBeNull()
    expect(pageElement('.gui-app-shell .settings-hub')).not.toBeNull()
    expect(pageElement('[data-testid="settings-access-notice"]')).not.toBeNull()
    expectNoManagementDom()
    expect(managementRequests().filter((line) => !PERMISSION_LIST_READS.includes(line))).toEqual([])
  })

  // Two separate checks. Before the answer: the loading state and GET /auth/me only. After the refusal: the overview with
  // the notice, the Users view was never mounted, and GET /system/users was never sent; the permission list reads of the
  // settings menu are allowed.
  it.each(USERS_URLS)('%s, answer without system actions, opens the overview with the access notice and never mounts the Users view', async (url) => {
    const { me } = serveStartup()
    const router = await startApp(url, ['hub'])
    expectStartupLoadingOnly(router, url)

    const usersView = watchFor('[data-panel="users"]')
    me.release(apiFake.ok(MEMBER_ME))
    await waitUntil(() => pageElement('.settings-hub') !== null)
    await settle()
    usersView.stop()

    expect(router.currentRoute.value.fullPath).toBe('/settings')
    expect(locationPath()).toBe('/app/settings')
    expect(pageElement('[data-testid="app-startup-loading"]')).toBeNull()
    expect(pageElement('.gui-app-shell .settings-hub')).not.toBeNull()
    expect(pageElement('[data-testid="settings-access-notice"]')).not.toBeNull()
    expect(usersView.seen()).toBe(false)
    expectNoManagementDom()
    expect(managementRequests().filter((line) => !PERMISSION_LIST_READS.includes(line))).toEqual([])
    expect(requestLines()).not.toContain('GET /api/v1/system/users')
  })

  it('keeps the requested URL outside /settings', async () => {
    const { me } = serveStartup()
    const router = await startApp('/projects?tab=x')
    expectStartupLoadingOnly(router, '/projects?tab=x')

    me.release(apiFake.ok(ADMIN_ME))
    await waitUntil(() => pageElement('.gui-app-shell') !== null)
    await settle()

    expect(router.currentRoute.value.fullPath).toBe('/projects?tab=x')
    expect(locationPath()).toBe('/app/projects?tab=x')
    expect(pageElement('[data-testid="app-startup-loading"]')).toBeNull()
  })
})
