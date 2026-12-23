import { describe, expect, it } from 'vitest'
import { SETTINGS_PAGES } from '@/features/settings/settingsMenu'

describe('settings menu definition', () => {
  it('Manage lists Users, Teams, Workspaces in that order with three different icons', () => {
    const manage = SETTINGS_PAGES.filter((page) => page.scope === 'manage')
    expect(manage.map((page) => page.key)).toEqual(['users', 'teams', 'workspace'])
    expect(manage.map((page) => page.icon)).toEqual(['user', 'users', 'grid'])
    const users = manage[0]
    expect(users).toMatchObject({ path: '/settings/manage/users', routeName: 'settings-manage-users', requires: { system: ['system.user.read'] } })
    // Users reads the existing system users API, so it is not limited to servers that report capabilities.
    expect(users.modern).toBeUndefined()
  })

  it('System no longer lists Users or All projects, and its pages need no "accounts" group', () => {
    const system = SETTINGS_PAGES.filter((page) => page.scope === 'system')
    expect(system.map((page) => page.key)).toEqual(['general', 'connection', 'keys', 'logs', 'voice', 'tools', 'work', 'commands', 'env', 'agents'])
    expect(SETTINGS_PAGES.some((page) => /^\/settings\/system\/(users|projects)/.test(page.path))).toBe(false)
    expect(system.map((page) => page.groupKey)).not.toContain('gui.settings.system_groups.accounts')
  })
})
