import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import {
  ADMIN, HUB_ADMIN_READ, NON_ADMINS, enterDirectly, mountHost, requestLines, router, shownUrl, startSession, waitForRoute,
} from '@testkit/seed/features/settings/settingsAccessFixtures'
import { setCurrentUser } from '@/core/auth/currentUser'
import { setCurrentUserWithCaps } from '@testkit/seed/shared/permissions/capabilities'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'

// Workspace addresses are retired only on older servers, without capability answers. Their redirects
// remain supported; the current-server workspace routes are covered by the settings access specs.

const RETIRED_URLS = [
  '/settings/workspaces',
  '/settings/workspaces/w1?tab=policy#members',
  '/settings/system/security',
]

beforeEach(async () => {
  setCurrentUserWithCaps(null)
  await startSession()
})
afterEach(() => setCurrentUserWithCaps(null))

describe('retired and moved settings addresses on older servers', () => {
  for (const [label, person] of [['A', ADMIN], ['P', NON_ADMINS[0][1]]] as const) {
    it.each(RETIRED_URLS)(`${label}: direct entry or refresh of %s`, async (url) => {
      setCurrentUser(person)
      const w = await enterDirectly(url)
      expect(router.currentRoute.value.fullPath).toBe('/settings')
      // no query or hash of the old screen survives
      expect(shownUrl()).toBe('/app/settings')
      expect(w.find('.settings-hub').exists()).toBe(true)
      expect(w.find('[data-testid="settings-access-notice"]').exists()).toBe(false)
      expect(w.find('[data-workspace], [data-tfa-scope], [data-testid="ws-search"]').exists()).toBe(false)
      expect(requestLines()).toEqual(label === 'A' ? HUB_ADMIN_READ : [])
    })
  }

  it.each([['A', ADMIN], ['P', NON_ADMINS[0][1]]] as const)('%s: Back onto an old workspace entry lands on the overview once, then moves on', async (label, person) => {
    setCurrentUser(person)
    await router.push('/projects')
    // The entry an earlier build's workspace screen left in this tab's history (vue-router state included).
    const previous = window.history.state as { current: string; position: number }
    const retired = '/settings/workspaces/w1?tab=policy#members'
    window.history.pushState(
      { back: previous.current, current: retired, forward: null, position: previous.position + 1, replaced: false, scroll: null },
      '',
      `/app${retired}`,
    )
    await router.push('/settings')
    const w = mountHost()
    await settle()
    const depth = window.history.length

    const landed = new Promise<void>((resolve) => {
      const off = router.afterEach(() => {
        off()
        resolve()
      })
    })
    router.back()
    await landed
    await settle()
    expect(router.currentRoute.value.fullPath).toBe('/settings')
    expect(shownUrl()).toBe('/app/settings')
    // replaced in place, nothing pushed
    expect(window.history.length).toBe(depth)

    router.back()
    await waitForRoute('/projects')
    expect(router.currentRoute.value.fullPath).toBe('/projects')
    expect(w.find('[data-workspace], [data-testid="ws-search"]').exists()).toBe(false)
    expect(requestLines()).toEqual(label === 'A' ? HUB_ADMIN_READ : [])
  })

  it('A: the old users address opens the user management with its query and hash kept', async () => {
    setCurrentUser(ADMIN)
    const w = await enterDirectly('/settings/system/users?create=1#2fa=none')
    const route = router.currentRoute.value
    expect(route.path).toBe('/settings/manage/users')
    expect(route.name).toBe('settings-manage-users')
    expect(route.query).toEqual({ create: '1' })
    expect(route.hash).toBe('#2fa=none')
    expect(shownUrl()).toBe('/app/settings/manage/users?create=1#2fa=none')
    expect(w.find('[data-panel="users"]').exists()).toBe(true)
    expect(w.find('[data-testid="settings-access-notice"]').exists()).toBe(false)
  })

  it('A: the old all-projects address opens the project selection with the projects table', async () => {
    setCurrentUser(ADMIN)
    const w = await enterDirectly('/settings/system/projects')
    await waitUntil(() => w.find('[data-card="all-projects"]').exists())
    expect(router.currentRoute.value.fullPath).toBe('/settings/project')
    expect(shownUrl()).toBe('/app/settings/project')
    expect(w.find('[data-panel="project-select"]').exists()).toBe(true)
    expect(w.find('[data-card="all-projects"] [data-project-row="p1"]').exists()).toBe(true)
  })

  it('P: the old users address is judged as the user management: the overview with the notice and no request', async () => {
    setCurrentUser(NON_ADMINS[0][1])
    const w = await enterDirectly('/settings/system/users?create=1#2fa=none')
    expect(router.currentRoute.value.fullPath).toBe('/settings')
    expect(shownUrl()).toBe('/app/settings')
    expect(w.find('[data-testid="settings-access-notice"]').exists()).toBe(true)
    expect(requestLines()).toEqual([])
  })

  it('other unknown settings paths go to the overview; paths outside settings keep their URL', async () => {
    setCurrentUser(ADMIN)
    await enterDirectly('/settings/whatever/deep?x=1')
    expect(router.currentRoute.value.fullPath).toBe('/settings')

    await router.push('/projects?tab=x')
    expect(router.currentRoute.value.fullPath).toBe('/projects?tab=x')
    expect(shownUrl()).toBe('/app/projects?tab=x')
    await router.push('/settingsx')
    expect(router.currentRoute.value.name).toBe('not-found')
  })
})
