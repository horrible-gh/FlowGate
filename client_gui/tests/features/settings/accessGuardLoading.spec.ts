import type { VueWrapper } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { loadCurrentUser } from '@/core/auth/currentUser'
import { apiFake } from '@testkit/network/apiFake'
import { serverError } from '@testkit/network/httpErrors'
import {
  HUB_ADMIN_READ, ME_ADMIN, ME_P, PERMISSION_LIST_READS, USERS_READ, USERS_URLS, expectNoManagementDom, expectOnlyPermissionListReads,
  mountHost, requestLines, router, settingsRequests, shownUrl, startSession, waitForRoute,
} from '@testkit/seed/features/settings/settingsAccessFixtures'
import { setCurrentUserWithCaps } from '@testkit/seed/shared/permissions/capabilities'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'

// While /auth/me is still out nothing that needs a permission mounts: a neutral loading state shows until the answer arrives.

const LOADING_URLS = ['/settings/system/agents', '/settings/project', '/settings/system/projects', '/settings/project/p1/paths', '/settings/project/p1/git', '/settings/system/general']
// The former addresses are redirected before the guard runs, so the URL already shows the new one.
const MOVED: Record<string, string> = { '/settings/system/users': '/settings/manage/users', '/settings/system/projects': '/settings/project' }
const shownAs = (url: string) => MOVED[url] ?? url

let me: Awaited<ReturnType<typeof startSession>>['me']

beforeEach(async () => {
  setCurrentUserWithCaps(null)
  me = (await startSession()).me
})
afterEach(() => setCurrentUserWithCaps(null))

async function enterWhileLoading(url: string): Promise<VueWrapper> {
  void loadCurrentUser().catch(() => undefined)
  window.history.replaceState({}, '', `/app${url}`)
  await router.replace(url)
  const w = mountHost()
  await settle()
  expect(router.currentRoute.value.fullPath).toBe(shownAs(url))
  expect(w.find('[data-testid="settings-loading"]').exists()).toBe(true)
  expect(w.find('.settings-hub').exists()).toBe(false)
  expectNoManagementDom(w)
  expect(requestLines()).toEqual(['GET /auth/me'])
  return w
}

describe('settings screens while the permission answer is out', () => {
  it.each(LOADING_URLS)('%s, answer P: the overview with the notice and no management request', async (url) => {
    const w = await enterWhileLoading(url)
    me.release(apiFake.ok(ME_P))
    await waitForRoute('/settings')
    expect(shownUrl()).toBe('/app/settings')
    expect(w.find('[data-testid="settings-loading"]').exists()).toBe(false)
    expect(w.find('[data-testid="settings-access-notice"]').exists()).toBe(true)
    expectNoManagementDom(w)
    expectOnlyPermissionListReads(settingsRequests())
  })

  // Before the answer: the loading state and GET /auth/me only. After the refusal: only the permission list reads,
  // the Users view never mounts and GET /system/users is never sent.
  it.each(USERS_URLS)('%s, answer P: the overview with the notice; the Users view never mounts and /system/users is never read', async (url) => {
    const w = await enterWhileLoading(url)
    me.release(apiFake.ok(ME_P))
    await waitForRoute('/settings')
    expect(shownUrl()).toBe('/app/settings')
    expect(w.find('[data-testid="settings-loading"]').exists()).toBe(false)
    expect(w.find('[data-testid="settings-access-notice"]').exists()).toBe(true)
    expect(w.find('[data-panel="users"]').exists()).toBe(false)
    expectNoManagementDom(w)
    expectOnlyPermissionListReads(settingsRequests())
  })

  it('the users screen, answer A: the view mounts only now and starts its read', async () => {
    const w = await enterWhileLoading('/settings/manage/users')
    me.release(apiFake.ok(ME_ADMIN))
    await waitUntil(() => w.find('[data-panel="users"]').exists())
    await settle()
    expect(router.currentRoute.value.fullPath).toBe('/settings/manage/users')
    // Besides the permission list reads of the settings menu: /auth/me, then the view's one read.
    expect(settingsRequests().filter((r) => !PERMISSION_LIST_READS.includes(r))).toEqual([USERS_READ])
  })

  it('the general system screen, answer A: the view mounts only now and starts its two reads', async () => {
    const w = await enterWhileLoading('/settings/system/general')
    me.release(apiFake.ok(ME_ADMIN))
    await waitUntil(() => w.find('[data-panel="system-general"]').exists())
    await settle()
    expect(router.currentRoute.value.fullPath).toBe('/settings/system/general')
    expect(settingsRequests().filter((r) => !PERMISSION_LIST_READS.includes(r))).toEqual(['GET /api/v1/system/startup-settings', 'GET /api/v1/system/storage-root', 'GET /api/v1/system/settings'])
  })

  it('the system agents screen, answer A: the view mounts only now and starts its one read', async () => {
    const w = await enterWhileLoading('/settings/system/agents')
    me.release(apiFake.ok(ME_ADMIN))
    await waitUntil(() => w.find('[data-panel="system-agents"]').exists())
    await settle()
    expect(router.currentRoute.value.fullPath).toBe('/settings/system/agents')
    expect(settingsRequests().filter((r) => !PERMISSION_LIST_READS.includes(r))).toEqual(['GET /api/v1/system/agents'])
  })

  it.each([
    ['/settings/project', '[data-card="all-projects"]', ['GET /api/v1/projects?status=all']],
    ['/settings/system/projects', '[data-card="all-projects"]', ['GET /api/v1/projects?status=all']],
    ['/settings/project/p1/paths', '[data-panel="project-paths"]', ['GET /api/v1/projects?status=all', 'GET /api/v1/projects/p1/storage-root']],
    ['/settings/project/p1/git', '[data-panel="project-git"]', ['GET /api/v1/projects?status=all', 'GET /api/v1/projects/p1/settings', 'GET /api/v1/projects/p1/git/config']],
  ])('%s, answer A: the view mounts only now with the list read, then the reads of that project', async (url, panel, calls) => {
    const w = await enterWhileLoading(url)
    me.release(apiFake.ok(ME_ADMIN))
    await waitUntil(() => w.find(panel).exists())
    await settle()
    expect(router.currentRoute.value.fullPath).toBe(shownAs(url))
    expect(w.find(panel).exists()).toBe(true)
    expect(settingsRequests().filter((r) => r !== 'GET /api/v1/workspaces')).toEqual(calls)
  })

  it('a project address without a section, answer A: not a screen, so the overview and no request', async () => {
    const w = await enterWhileLoading('/settings/project/p1')
    me.release(apiFake.ok(ME_ADMIN))
    await waitForRoute('/settings')
    expect(w.find('.settings-hub').exists()).toBe(true)
    expect(w.find('[data-testid="settings-access-notice"]').exists()).toBe(false)
    // no project request; only the overview's needs-attention read
    expect(settingsRequests().filter((r) => !PERMISSION_LIST_READS.includes(r))).toEqual(HUB_ADMIN_READ)
  })

  it('a failed /auth/me never opens an administrator screen', async () => {
    const w = await enterWhileLoading('/settings/manage/users')
    me.release(serverError())
    await waitForRoute('/settings')
    expect(w.find('[data-testid="settings-access-notice"]').exists()).toBe(true)
    expectNoManagementDom(w)
    expect(settingsRequests()).toEqual([])
  })
})
