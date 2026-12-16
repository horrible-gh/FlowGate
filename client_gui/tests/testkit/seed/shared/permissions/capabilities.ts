import { setCurrentUser, useCurrentUser, type CurrentUser } from '@/core/auth/currentUser'
import { apiFake } from '@testkit/network/apiFake'
import { forbidden } from '@testkit/network/httpErrors'
import {
  parseCapabilities,
  resetCapabilities,
  setProjectCapabilities,
  setSystemCapabilities,
  setWorkspaceCapabilityList,
} from '@shared/permissions/capabilities'

// Builders for the server's capability answers (the shapes of rbac/capabilities.py). A screen reads them from the
// shared store; a test that needs an administrator gives the store what the server would have sent.

export const SYSTEM_ACTIONS = [
  'system.settings.read', 'system.settings.manage', 'system.user.read', 'system.user.create',
  'system.user.update', 'system.user.disable', 'system.user.assign_admin', 'system.workspace.create',
] as const

export const PROJECT_ACTIONS = [
  'project.view', 'project.document.read', 'project.document.create', 'project.document.update',
  'project.document.delete', 'project.document.approve', 'project.document.reject', 'project.group.read',
  'project.group.manage', 'project.run', 'project.git.read', 'project.git.write', 'project.git.merge',
  'project.storage.write', 'project.settings.read', 'project.settings.edit', 'project.document_type.manage',
  'project.numbering.manage', 'project.member.read', 'project.member.manage',
] as const

export const WORKSPACE_ACTIONS = [
  'workspace.view', 'workspace.member.manage', 'workspace.team.manage', 'workspace.admin', 'workspace.project.create',
] as const

type Wire = Record<string, { allowed: boolean; reason?: string; minimum_role?: string; rule?: string }>

type Refusals = Record<string, { reason: string; minimum_role?: string; rule?: string }>

/** The wire shape of one block: every action in `all` allowed except those in `refused` (action -> refusal). */
export function wireBlock(all: readonly string[], role: string | null, refused: Refusals = {}) {
  const actions: Wire = {}
  for (const action of all) actions[action] = refused[action] ? { allowed: false, ...refused[action] } : { allowed: true }
  return { role, sources: [{ kind: role ? 'direct' : 'none', role }], actions }
}

/** A system administrator, as /auth/me reports one. */
export function grantSystemAdmin(): void {
  setSystemCapabilities(parseCapabilities(wireBlock(SYSTEM_ACTIONS, 'system_admin')))
}

/** A person with no system action at all (an ordinary member). */
export function grantSystemNothing(): void {
  const refused = Object.fromEntries(SYSTEM_ACTIONS.map((action) => [action, { reason: 'system_admin_only' }]))
  setSystemCapabilities(parseCapabilities(wireBlock(SYSTEM_ACTIONS, null, refused)))
}

/** One project's answer for a role. `refused` lists the actions that role may not do. */
export function grantProject(projectId: string, role: string, refused: Refusals = {}): void {
  setProjectCapabilities(projectId, parseCapabilities(wireBlock(PROJECT_ACTIONS, role, refused)))
}

export { resetCapabilities }

/**
 * `setCurrentUser` for a test that describes a person by `isAdmin`: the person is set, and the store gets the system
 * answer the server would have sent for that kind of person (an administrator: every system action; anyone else:
 * none). Production code never derives one from the other — only seed data does.
 */
export function setCurrentUserWithCaps(user: CurrentUser | null): void {
  setCurrentUser(user)
  if (!user) resetCapabilities()
  else if (user.isAdmin) grantSystemAdmin()
  else grantSystemNothing()
}

/** The default workspace's answer for [New project]: allowed, or refused (a plain member of a closed policy). */
export function grantNewProject(allowed: boolean): void {
  const refused: Refusals = allowed ? {} : { 'workspace.project.create': { reason: 'role_limit' } }
  setWorkspaceCapabilityList([{
    workspace_id: 'ws_default', is_default: true, capabilities: wireBlock(WORKSPACE_ACTIONS, 'member', refused),
  }])
}


// The server refreshes /auth/me after mutations or permission refusals. For fixtures that seed a user,
// return that same person's current server-side role; don't turn unrelated permission checks into admin access.
export function serveSeededUserRefresh(): void {
  apiFake.on('GET /auth/me', () => {
    const user = useCurrentUser().user.value
    if (!user) return forbidden()
    const refused = user.isAdmin ? {} : Object.fromEntries(SYSTEM_ACTIONS.map((action) => [action, { reason: 'system_admin_only' }]))
    return apiFake.ok({
      username: user.username, email: user.email, is_admin: user.isAdmin,
      capabilities: user.capabilities ?? wireBlock(SYSTEM_ACTIONS, user.isAdmin ? 'system_admin' : null, refused),
      teams: user.teams ?? [], projects: user.projects ?? [], auth_source: user.authSource,
    })
  })
}
