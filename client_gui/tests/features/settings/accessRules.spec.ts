import { describe, expect, it } from 'vitest'
import { toCurrentUser } from '@/core/auth/currentUser'
import { decideSettingsAccess } from '@/features/settings/access'
import { allows, evaluateRequirement, type AccessLists } from '@/features/settings/capabilities'
import { block } from '@testkit/seed/features/settings/settingsReplies'

const SYSTEM_ACTIONS = ['system.settings.read', 'system.settings.manage', 'system.user.read', 'system.user.create', 'system.user.update', 'system.user.disable', 'system.user.assign_admin', 'system.workspace.create']
const WORKSPACE_ACTIONS = ['workspace.view', 'workspace.member.manage', 'workspace.team.manage', 'workspace.admin', 'workspace.project.create']

const ADMIN = { username: 'admin', email: null, isAdmin: true, capabilities: block(SYSTEM_ACTIONS, SYSTEM_ACTIONS) }
const PROJECT_ADMIN = { username: 'pa', email: null, isAdmin: false, capabilities: block(SYSTEM_ACTIONS, []) }

describe('toCurrentUser', () => {
  it('reads what /auth/me sends: capabilities, teams and project roles', () => {
    const user = toCurrentUser({
      username: 'kim', email: null, is_admin: false,
      capabilities: { role: null, sources: [], actions: { 'system.user.read': { allowed: false, reason: 'system_admin_only' } } },
      teams: [{ team_id: 't1', name: '디자인팀', workspace_id: 'w1' }],
      projects: [{ project_id: 'p1', role: 'role_developer', sources: ['team'], grants: { team: 'role_developer' } }],
    })
    expect(user?.capabilities?.actions['system.user.read']).toEqual({ allowed: false, reason: 'system_admin_only' })
    expect(user?.teams).toEqual([{ team_id: 't1', name: '디자인팀', workspace_id: 'w1' }])
    expect(user?.projects?.[0]).toEqual({ project_id: 'p1', role: 'role_developer', sources: ['team'], grants: { team: 'role_developer' } })
  })

  it('an older server\'s answer keeps the old shape: no capabilities, teams or projects keys', () => {
    expect(toCurrentUser({ username: 'admin', email: 'a@b', is_admin: true })).toEqual({ username: 'admin', email: 'a@b', isAdmin: true })
    expect(Object.keys(toCurrentUser({ username: 'admin', is_admin: true })!)).toEqual(['username', 'email', 'isAdmin'])
  })
})

describe('evaluateRequirement', () => {
  const lists = (status: AccessLists['status'], allowed: string[] = []): AccessLists => ({
    status,
    workspaces: [],
    projects: [{ project_id: 'p1', project_name: 'P1', is_active: true, capabilities: block(['project.member.read', 'project.settings.read'], allowed) }],
  })
  const members = { scope: 'project', actions: ['project.member.read'] } as const

  it('system scope follows the system-scope entries of /auth/me', () => {
    expect(evaluateRequirement({ scope: 'system', actions: ['system.user.read'] }, ADMIN, null)).toBe('allow')
    expect(evaluateRequirement({ scope: 'system', actions: ['system.user.read'] }, PROJECT_ADMIN, null)).toBe('deny')
  })

  it('workspace and project scope waits for the lists, then allows when ANY target allows it', () => {
    expect(evaluateRequirement(members, PROJECT_ADMIN, lists('idle'))).toBe('pending')
    expect(evaluateRequirement(members, PROJECT_ADMIN, lists('loading'))).toBe('pending')
    expect(evaluateRequirement(members, PROJECT_ADMIN, lists('ready', ['project.member.read']))).toBe('allow')
    expect(evaluateRequirement(members, PROJECT_ADMIN, lists('ready', ['project.settings.read']))).toBe('deny')
    expect(evaluateRequirement(members, PROJECT_ADMIN, lists('failed'))).toBe('deny')
  })

  it('an older server without capabilities: administrators only, nothing to wait for', () => {
    expect(evaluateRequirement(members, { isAdmin: true }, null)).toBe('allow')
    expect(evaluateRequirement(members, { isAdmin: false }, lists('ready', ['project.member.read']))).toBe('deny')
  })

  it('a missing entry is a refusal, never an allowance', () => {
    expect(allows(undefined, 'project.member.read')).toBe(false)
    expect(allows({ actions: {} }, 'project.member.read')).toBe(false)
  })
})

describe('decideSettingsAccess with capabilities', () => {
  const target = (path: string, registered = true) => ({ path, registered, adminOnly: false })
  const ready = (user: typeof ADMIN | typeof PROJECT_ADMIN, lists: AccessLists) => ({ status: 'ready' as const, user, lists })
  const projectLists: AccessLists = {
    status: 'ready',
    workspaces: [{ workspace_id: 'w1', name: 'WS', status: 'active', capabilities: block(WORKSPACE_ACTIONS, ['workspace.view']) }],
    projects: [{ project_id: 'p1', project_name: 'P1', is_active: true, capabilities: block(['project.settings.read', 'project.member.read'], ['project.member.read']) }],
  }

  it('a project administrator opens the project screens but not users, system or teams', () => {
    const auth = ready(PROJECT_ADMIN, projectLists)
    expect(decideSettingsAccess(target('/settings/project/p1/members'), auth)).toEqual({ kind: 'allow' })
    expect(decideSettingsAccess(target('/settings/workspaces/w1'), auth)).toEqual({ kind: 'allow' })
    expect(decideSettingsAccess(target('/settings/manage/users'), auth)).toEqual({ kind: 'home', notice: 'no_permission' })
    expect(decideSettingsAccess(target('/settings/system/users'), auth)).toEqual({ kind: 'home', notice: 'no_permission' })
    expect(decideSettingsAccess(target('/settings/system/general'), auth)).toEqual({ kind: 'home', notice: 'no_permission' })
    expect(decideSettingsAccess(target('/settings/manage/teams'), auth)).toEqual({ kind: 'home', notice: 'no_permission' })
  })

  it('a workspace or project screen waits for the lists before it decides', () => {
    const waiting: AccessLists = { status: 'loading', workspaces: [], projects: [] }
    expect(decideSettingsAccess(target('/settings/project/p1/members'), ready(PROJECT_ADMIN, waiting))).toEqual({ kind: 'pending' })
    expect(decideSettingsAccess(target('/settings/manage/teams'), ready(PROJECT_ADMIN, waiting))).toEqual({ kind: 'pending' })
    // a system screen needs no list: /auth/me alone decides
    expect(decideSettingsAccess(target('/settings/manage/users'), ready(PROJECT_ADMIN, waiting))).toEqual({ kind: 'home', notice: 'no_permission' })
  })

  it('teams need a workspace member-manage right, not only a system settings manage right', () => {
    // the server answers 403 to the teams list unless the person is an administrator or may manage workspace members
    const manageOnly = { ...PROJECT_ADMIN, capabilities: block(SYSTEM_ACTIONS, ['system.settings.manage']) }
    expect(decideSettingsAccess(target('/settings/manage/teams'), ready(manageOnly, projectLists))).toEqual({ kind: 'home', notice: 'no_permission' })
    const manager: AccessLists = { ...projectLists, workspaces: [{ workspace_id: 'w1', name: 'WS', status: 'active', capabilities: block(WORKSPACE_ACTIONS, ['workspace.view', 'workspace.member.manage']) }] }
    expect(decideSettingsAccess(target('/settings/manage/teams'), ready(manageOnly, manager))).toEqual({ kind: 'allow' })
  })

  it('the system administrator opens every screen the server allows, the workspace screens included', () => {
    const auth = ready(ADMIN, { status: 'ready', workspaces: [{ workspace_id: 'w1', name: 'WS', status: 'active', capabilities: block(WORKSPACE_ACTIONS, WORKSPACE_ACTIONS) }], projects: projectLists.projects })
    expect(decideSettingsAccess(target('/settings/manage/users'), auth)).toEqual({ kind: 'allow' })
    expect(decideSettingsAccess(target('/settings/manage/teams'), auth)).toEqual({ kind: 'allow' })
    expect(decideSettingsAccess(target('/settings/workspaces'), auth)).toEqual({ kind: 'allow' })
  })

  it('screens that need the new server API stay closed on an older server, even for an administrator', () => {
    const older = { status: 'ready' as const, user: { isAdmin: true } }
    for (const path of ['/settings/workspaces', '/settings/workspaces/w1', '/settings/manage/teams', '/settings/project/p1/members']) {
      expect(decideSettingsAccess(target(path), older)).toEqual({ kind: 'home', notice: null })
    }
    // Users keeps working on an older server: it reads the existing system users API, so only the other
    // screens under /settings/manage need the new server API.
    expect(decideSettingsAccess(target('/settings/manage/users'), older)).toEqual({ kind: 'allow' })
    expect(decideSettingsAccess(target('/settings/project/p1/git'), older)).toEqual({ kind: 'allow' })
  })
})

describe('the users screen on an older server', () => {
  it('a non-administrator is refused with the administrators-only notice', () => {
    const olderMember = { status: 'ready' as const, user: { isAdmin: false } }
    expect(decideSettingsAccess({ path: '/settings/manage/users', registered: true, adminOnly: false }, olderMember)).toEqual({ kind: 'home', notice: 'admin_only' })
  })
})
