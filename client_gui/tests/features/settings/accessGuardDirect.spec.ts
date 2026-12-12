import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import {
  NON_ADMINS, USERS_URLS, enterDirectly, expectNoManagementDom, expectOnlyPermissionListReads, requestLines, router,
  shownUrl, startSession,
} from '@testkit/seed/features/settings/settingsAccessFixtures'
import { setCurrentUserWithCaps } from '@testkit/seed/shared/permissions/capabilities'
import { settle } from '@testkit/time/settle'

// A person the server does not allow an administrator address is sent back to the overview before any view mounts.

const ADMIN_URLS = [
  '/settings/system/general',
  '/settings/system/agents',
  '/settings/manage/users',
  // old addresses: they redirect first, then the guard judges (and refuses) the new address
  '/settings/system/users',
  '/settings/system/projects',
  '/settings/project',
  '/settings/project/p1/general',
  '/settings/project/p1/paths',
  '/settings/project/p1/git',
]

beforeEach(async () => {
  setCurrentUserWithCaps(null)
  await startSession()
})
afterEach(() => setCurrentUserWithCaps(null))

describe('a non-administrator opening an administrator address directly', () => {
  for (const [label, person] of NON_ADMINS) {
    it.each(ADMIN_URLS)(`${label}: %s is replaced by the overview with the no-access notice and no management request`, async (url) => {
      setCurrentUserWithCaps(person)
      const w = await enterDirectly(url)
      expect(router.currentRoute.value.fullPath).toBe('/settings')
      expect(shownUrl()).toBe('/app/settings')
      expect(w.get('[data-testid="settings-access-notice"]').text()).toContain('이 화면을 열 권한이 없어')
      expectNoManagementDom(w)
      expectOnlyPermissionListReads(requestLines())
    })
  }

  for (const [label, person] of NON_ADMINS) {
    it.each(USERS_URLS)(`${label}: %s is replaced by the overview with the no-access notice; the Users view never mounts and /system/users is never read`, async (url) => {
      setCurrentUserWithCaps(person)
      const w = await enterDirectly(url)
      expect(router.currentRoute.value.fullPath).toBe('/settings')
      expect(shownUrl()).toBe('/app/settings')
      expect(w.get('[data-testid="settings-access-notice"]').text()).toContain('이 화면을 열 권한이 없어')
      expect(w.find('[data-panel="users"]').exists()).toBe(false)
      expectNoManagementDom(w)
      expectOnlyPermissionListReads(requestLines())
    })
  }

  it('an in-app move to an administrator address is refused the same way, whatever the letter case of the path', async () => {
    setCurrentUserWithCaps(NON_ADMINS[0][1])
    const w = await enterDirectly('/settings')
    await router.push('/settings/System/Users')
    await settle()
    expect(router.currentRoute.value.fullPath).toBe('/settings')
    expect(w.find('[data-testid="settings-access-notice"]').exists()).toBe(true)
    expectNoManagementDom(w)
    expectOnlyPermissionListReads(requestLines())
  })

  it('the notice is shown once: leaving and coming back to the overview drops it', async () => {
    setCurrentUserWithCaps(NON_ADMINS[0][1])
    const w = await enterDirectly('/settings/system/agents')
    expect(w.find('[data-testid="settings-access-notice"]').exists()).toBe(true)
    await router.push('/projects')
    await router.push('/settings')
    await settle()
    expect(w.find('[data-testid="settings-access-notice"]').exists()).toBe(false)
  })
})
