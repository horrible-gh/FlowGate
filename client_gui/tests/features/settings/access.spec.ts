import { describe, expect, it } from 'vitest'
import { decideSettingsAccess, settingsRequirementOf } from '@/features/settings/access'
import { parseCapabilities } from '@shared/permissions/capabilities'
import { SYSTEM_ACTIONS, wireBlock } from '@testkit/seed/shared/permissions/capabilities'

// The server's answer is handed in: `allowed` holds the system actions it said yes to, `project` whether some visible
// project allows `project.settings.read` (undefined = that answer is still out).
const person = (allowed: readonly string[], project?: boolean) => ({
  status: 'ready' as const,
  user: {
    username: 'x',
    capabilities: parseCapabilities(wireBlock(SYSTEM_ACTIONS, null, Object.fromEntries(
      SYSTEM_ACTIONS.filter((action) => !allowed.includes(action)).map((action) => [action, { reason: 'system_admin_only' }]),
    ))),
  },
  requirement: (req: { system: readonly string[]; project?: string }) => {
    if (req.system.some((a) => allowed.includes(a))) return 'allowed' as const
    if (req.project) return project === undefined ? ('pending' as const) : project ? ('allowed' as const) : ('denied' as const)
    return 'denied' as const
  },
})
const admin = person(['system.settings.read', 'system.settings.manage', 'system.user.read'])
const nobody = person([], false)
const target = (path: string, registered = true, adminOnly = false) => ({ path, registered, adminOnly })

describe('decideSettingsAccess', () => {
  it('follows the access rules with the server\'s capabilities', () => {
    expect(decideSettingsAccess(target('/projects/x'), nobody)).toEqual({ kind: 'allow' })
    expect(decideSettingsAccess(target('/settings'), nobody)).toEqual({ kind: 'allow' })
    // The legacy server never exposes workspace screens. The modern answer requires workspace access.
    expect(decideSettingsAccess(target('/settings/workspaces/w1', false), { ...admin, user: { username: 'x' } })).toEqual({ kind: 'home', notice: null })
    expect(decideSettingsAccess(target('/settings/workspaces/w1', false), admin)).toEqual({ kind: 'home', notice: 'no_permission' })
    expect(decideSettingsAccess(target('/settings/system/security', false), nobody)).toEqual({ kind: 'home', notice: null })
    expect(decideSettingsAccess(target('/settings/manage/users', true, true), { ...nobody, status: 'loading', user: null })).toEqual({ kind: 'pending' })
    expect(decideSettingsAccess(target('/settings/manage/users', true, true), nobody)).toEqual({ kind: 'home', notice: 'no_permission' })
    expect(decideSettingsAccess(target('/settings/manage/users', true, true), admin)).toEqual({ kind: 'allow' })
    expect(decideSettingsAccess(target('/settings/project/p1/git', false), admin)).toEqual({ kind: 'home', notice: null })
    expect(decideSettingsAccess(target('/settings/PROJECT', false), nobody)).toEqual({ kind: 'home', notice: 'no_permission' })
    expect(decideSettingsAccess(target('/settings/manage/users', true, true), { ...nobody, status: 'failed', user: null })).toEqual({ kind: 'home', notice: 'no_permission' })
    expect(decideSettingsAccess(target('/settings/manage/users', true, true), { ...nobody, status: 'idle', user: null })).toEqual({ kind: 'home', notice: 'no_permission' })
    expect(decideSettingsAccess(target('/settings/me/account', false), nobody)).toEqual({ kind: 'home', notice: null })
  })

  it('each screen needs its own action: a person with only the user read action gets Users but not Agents', () => {
    const usersOnly = person(['system.user.read'], false)
    expect(decideSettingsAccess(target('/settings/manage/users'), usersOnly)).toEqual({ kind: 'allow' })
    // the old address, same rule
    expect(decideSettingsAccess(target('/settings/system/users'), usersOnly)).toEqual({ kind: 'allow' })
    expect(decideSettingsAccess(target('/settings/system/agents', true, true), usersOnly)).toEqual({ kind: 'home', notice: 'no_permission' })
    expect(decideSettingsAccess(target('/settings/system/general'), usersOnly)).toEqual({ kind: 'home', notice: 'no_permission' })
  })

  it('a read-only account opens the general screen only; the managing system screens and their former addresses need the manage action at the URL as in the menu', () => {
    const readOnly = person(['system.settings.read'], false)
    const manager = person(['system.settings.read', 'system.settings.manage'], false)
    expect(decideSettingsAccess(target('/settings/system/general', true, true), readOnly)).toEqual({ kind: 'allow' })
    for (const screen of ['connection', 'keys', 'logs', 'work', 'commands', 'voice', 'tools', 'agents', 'env', 'run', 'startup']) {
      expect(decideSettingsAccess(target(`/settings/system/${screen}`, true, true), readOnly), screen).toEqual({ kind: 'home', notice: 'no_permission' })
      expect(decideSettingsAccess(target(`/settings/system/${screen}`, true, true), manager), screen).toEqual({ kind: 'allow' })
    }
    expect(settingsRequirementOf('/settings/system/keys')).toEqual({ system: ['system.settings.manage'] })
    expect(settingsRequirementOf('/settings/system/env')).toEqual({ system: ['system.settings.manage'], systemAdmin: true })
  })

  it('a project administrator with no system action opens the project screens, and waits while that answer is out', () => {
    const projectAdmin = person([], true)
    expect(decideSettingsAccess(target('/settings/project'), projectAdmin)).toEqual({ kind: 'allow' })
    expect(decideSettingsAccess(target('/settings/project/p1/git'), projectAdmin)).toEqual({ kind: 'allow' })
    expect(decideSettingsAccess(target('/settings/manage/users'), projectAdmin)).toEqual({ kind: 'home', notice: 'no_permission' })
    expect(decideSettingsAccess(target('/settings/project'), person([], undefined))).toEqual({ kind: 'pending' })
  })
})
