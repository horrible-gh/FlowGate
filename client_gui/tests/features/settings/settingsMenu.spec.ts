import { beforeEach, describe, expect, it } from 'vitest'
import { defineComponent, h } from 'vue'
import { setCurrentUser } from '@/core/auth/currentUser'
import { SETTINGS_PAGES, useSettingsMenu } from '@/features/settings/settingsMenu'
import { resetSettingsAccess } from '@/features/settings/capabilities'
import { parseCapabilities, setSystemCapabilities } from '@shared/permissions/capabilities'
import { apiFake } from '@testkit/network/apiFake'
import { unprocessable } from '@testkit/network/httpErrors'
import { mountApp } from '@testkit/mount/mountApp'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'
import { settingsPageRoutes } from '@testkit/seed/features/settings/settingsReplies'
import { PROJECT_ACTIONS, SYSTEM_ACTIONS, resetCapabilities, wireBlock } from '@testkit/seed/shared/permissions/capabilities'

// The settings menu offers a page when the server's capabilities allow it, never from `is_admin` alone.

let projects: unknown[] = []

const Probe = defineComponent({
  setup() {
    const menu = useSettingsMenu()
    return () => h('ul', menu.value.map((page) => h('li', { 'data-page': `${page.scope}:${page.key}` })))
  },
})

async function keys(): Promise<string[]> {
  const { wrapper } = await mountApp(Probe, { route: '/settings', routes: [{ path: '/:rest(.*)*', component: { template: '<div />' } }, ...settingsPageRoutes()] })
  await settle(3)
  return wrapper.findAll('li').map((li) => li.attributes('data-page') as string)
}

const system = (allowed: readonly string[]) => setSystemCapabilities(parseCapabilities(wireBlock(
  SYSTEM_ACTIONS, null, Object.fromEntries(SYSTEM_ACTIONS.filter((a) => !allowed.includes(a)).map((a) => [a, { reason: 'system_admin_only' }])))))

const ME = ['me:account', 'me:theme', 'me:agents', 'me:security']

beforeEach(() => {
  resetCapabilities()
  resetSettingsAccess()
  apiFake.on('GET /api/v1/workspaces', unprocessable('workspaces unavailable'))
  apiFake.on('GET /api/v1/projects', () => apiFake.ok({ projects }))
  projects = []
  setCurrentUser({ username: 'x', email: null, isAdmin: false })
})

describe('the settings menu follows the server\'s capabilities', () => {
  it('a person with no system action and no project settings sees the me scope only', async () => {
    system([])
    expect(await keys()).toEqual(ME)
    await waitUntil(async () => expect(await keys()).toEqual(ME))
  })

  it('system.user.read opens the users screen and none of the system pages', async () => {
    system(['system.user.read'])
    expect(await keys()).toEqual([...ME, 'manage:users'])
  })

  it('system.settings.read opens general and the project screens; agents and voice need system.settings.manage', async () => {
    system(['system.settings.read'])
    expect(await keys()).toEqual(expect.arrayContaining(['system:general', 'project:project']))
    expect(await keys()).not.toContain('system:projects')
    expect(await keys()).not.toContain('system:agents')
    expect(await keys()).not.toContain('system:voice')
    system(['system.settings.read', 'system.settings.manage'])
    expect(await keys()).toEqual(expect.arrayContaining(['system:agents', 'system:voice']))
  })

  it('a project administrator without any system action gets the project screens once the project list says so', async () => {
    system([])
    projects = [{ project_id: 'p1', capabilities: wireBlock(PROJECT_ACTIONS, 'role_admin') }]
    await keys() // starts asking
    await waitUntil(async () => expect(await keys()).toEqual([...ME, 'project:project']))
  })

  it('a project where the person may not read the settings does not open the project screens', async () => {
    system([])
    projects = [{ project_id: 'p1', capabilities: wireBlock(PROJECT_ACTIONS, 'role_viewer', { 'project.settings.read': { reason: 'role_limit', minimum_role: 'role_admin' } }) }]
    await keys()
    await settle(3)
    expect(await keys()).toEqual(ME)
  })

  it('menu order puts users before the project and keeps the old addresses out of the pages', async () => {
    system(['system.user.read', 'system.settings.read', 'system.settings.manage'])
    expect(await keys()).toEqual([...ME, 'manage:users', 'project:project', 'system:general', 'system:connection', 'system:keys', 'system:logs', 'system:voice', 'system:work', 'system:commands', 'system:env', 'system:agents'])
    const users = SETTINGS_PAGES.find((p) => p.key === 'users')!
    expect(users).toMatchObject({ scope: 'manage', routeName: 'settings-manage-users', path: '/settings/manage/users', requires: { system: ['system.user.read'] } })
    expect(users.modern).toBeFalsy()
    expect(SETTINGS_PAGES.map((p) => p.path)).not.toEqual(expect.arrayContaining(['/settings/system/users']))
    expect(SETTINGS_PAGES.map((p) => p.path)).not.toEqual(expect.arrayContaining(['/settings/system/projects']))
    expect(SETTINGS_PAGES.filter((p) => p.scope === 'manage').map((p) => p.key)).toEqual(['users', 'teams', 'workspace'])
  })

  // system.settings.read alone opens general only; system.settings.manage opens the other pages and environment variables / PATH.
  it('system.settings.read alone opens general only under the system scope; system.settings.manage adds the other pages', async () => {
    system(['system.settings.read'])
    expect((await keys()).filter((k) => k.startsWith('system:'))).toEqual(['system:general'])
    system(['system.settings.read', 'system.settings.manage'])
    expect((await keys()).filter((k) => k.startsWith('system:'))).toEqual(['system:general', 'system:connection', 'system:keys', 'system:logs', 'system:voice', 'system:work', 'system:commands', 'system:env', 'system:agents'])
    expect(SETTINGS_PAGES.find((p) => p.key === 'env')!.requires).toEqual({ system: ['system.settings.manage'], systemAdmin: true })
  })

  it('before /auth/me has answered nothing that needs a permission is offered', async () => {
    setCurrentUser(null)
    resetCapabilities()
    expect(await keys()).toEqual(ME)
  })
})
