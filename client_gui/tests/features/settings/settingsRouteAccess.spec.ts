import { beforeEach, describe, expect, it } from 'vitest'
import i18n from '@shared/i18n'
import { registerAppMessages } from '@/app/i18n'
import appRouter from '@/app/router/index'
import { setCurrentUser } from '@/core/auth/currentUser'
import { resetSettingsAccess } from '@/features/settings/capabilities'
import { parseCapabilities, setSystemCapabilities } from '@shared/permissions/capabilities'
import { apiFake } from '@testkit/network/apiFake'
import { settle } from '@testkit/time/settle'
import { callLog, signIn } from '@testkit/seed/features/settings/settingsReplies'
import { SYSTEM_ACTIONS, resetCapabilities, setCurrentUserWithCaps, wireBlock } from '@testkit/seed/shared/permissions/capabilities'

// The former System addresses redirect to the new screens, and the URL follows the same rule as the menu.

registerAppMessages(i18n)

const ROWS = [
  { project_id: 'p1', project_name: 'Alpha', description: 'First project', is_active: 1, modules: [{ name: 'v01' }] },
  { project_id: 'p2', project_name: 'Bravo', description: null, is_active: 0, modules: [] },
  { project_id: 'p3', project_name: 'Charlie', description: null, is_active: 1, modules: [{ name: 'main' }] },
]

/** The system block of /auth/me allowing exactly `allowed`. */
const grantSystem = (allowed: readonly string[]) => setSystemCapabilities(parseCapabilities(wireBlock(
  SYSTEM_ACTIONS, null, Object.fromEntries(SYSTEM_ACTIONS.filter((a) => !allowed.includes(a)).map((a) => [a, { reason: 'system_admin_only' }])))))

async function go(url: string) {
  await appRouter.push(url)
  await settle(2)
  return appRouter.currentRoute.value
}

beforeEach(async () => {
  i18n.global.locale.value = 'ko'
  resetCapabilities()
  resetSettingsAccess()
  setCurrentUser(null)
  signIn('token-settings-menu-move')
  apiFake.on('GET /api/v1/workspaces', apiFake.ok({ can_create: false, workspaces: [] }))
  apiFake.on('GET /api/v1/projects', (request) => apiFake.ok({ projects: request.query.status === 'active' ? [] : ROWS }))
  apiFake.on('GET /api/v1/system/users', apiFake.hold().reply)
  setCurrentUserWithCaps({ username: 'admin', email: null, isAdmin: true })
  await go('/')
})

describe('former addresses on the app router', () => {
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

  // AI Run became AI work; Server startup settings was split by subject and starts with Connection.
  it('/settings/system/run opens AI Work and /settings/system/startup opens Connection', async () => {
    expect((await go('/settings/system/run')).name).toBe('settings-system-work')
    await go('/')
    expect((await go('/settings/system/startup')).name).toBe('settings-system-connection')
    await go('/')
    expect((await go('/settings/system/connection')).fullPath).toBe('/settings/system/connection')
  })

  // A read-only account (system.settings.read) opens general only; typing a managing screen, or a former address
  // that redirects to one, lands on the overview.
  it('a read-only account is sent to the overview from every managing System screen and from run / startup', async () => {
    setCurrentUser({ username: 'viewer', email: null, isAdmin: false })
    grantSystem(['system.settings.read'])
    expect((await go('/settings/system/general')).name).toBe('settings-system-general')
    for (const url of ['connection', 'keys', 'logs', 'work', 'commands', 'voice', 'tools', 'agents', 'env', 'run', 'startup?x=1#y'].map((s) => `/settings/system/${s}`)) {
      await go('/')
      expect((await go(url)).fullPath, url).toBe('/settings')
    }
  })

  it('a delegated manager (system.settings.manage, not an administrator) opens the managing screens and environment variables / PATH', async () => {
    setCurrentUser({ username: 'delegated', email: null, isAdmin: false })
    grantSystem(['system.settings.read', 'system.settings.manage'])
    for (const [url, name] of [
      ['/settings/system/keys', 'settings-system-keys'],
      ['/settings/system/logs', 'settings-system-logs'],
      ['/settings/system/tools', 'settings-system-tools'],
      ['/settings/system/commands', 'settings-system-commands'],
      ['/settings/system/env', 'settings-system-env'],
      ['/settings/system/run', 'settings-system-work'],
      ['/settings/system/startup', 'settings-system-connection'],
    ]) {
      await go('/')
      expect((await go(url)).name, url).toBe(name)
    }
  })

  it('a person with system.user.read only opens Manage › Users at the new and the former address', async () => {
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
    expect(callLog().filter((call) => call.includes('/system/users'))).toEqual([])
  })
})
