// Server answers and the app boot of the specs that open /app/designer through src/app/main.ts for three kinds of person.
import { onTestFinished, vi } from 'vitest'
import { apiFake } from '@testkit/network/apiFake'
import { notFound } from '@testkit/network/httpErrors'
import { signedIn } from '@testkit/network/signedIn'
import { PROJECT_ACTIONS, SYSTEM_ACTIONS, WORKSPACE_ACTIONS, wireBlock } from '@testkit/seed/shared/permissions/capabilities'

export type EntryRole = 'system_admin' | 'project_manager' | 'viewer'

export const ENTRY_ROLES: readonly EntryRole[] = ['system_admin', 'project_manager', 'viewer']

/** The one project the opened-project spec works in. */
export const ENTRY_PROJECT = 'opa1128'

const WORKSPACE_NAME = 'OPUS RBAC 1128'

const refusedAll = (actions: readonly string[], reason: string) =>
  Object.fromEntries(actions.map((action) => [action, { reason }]))

/** The sign-in name of each kind of person. */
export function entryUsername(role: EntryRole): string {
  if (role === 'system_admin') return 'admin'
  return role === 'project_manager' ? 'pm1128' : 'viewer1128'
}

function systemBlock(role: EntryRole) {
  return role === 'system_admin'
    ? wireBlock(SYSTEM_ACTIONS, 'system_admin')
    : wireBlock(SYSTEM_ACTIONS, null, refusedAll(SYSTEM_ACTIONS, 'system_admin_only'))
}

/** The body of `GET /auth/me`; `managerRole` is the role the project manager holds on the project. */
function meFor(role: EntryRole, managerRole: string) {
  const admin = role === 'system_admin'
  const projectRole = role === 'project_manager' ? managerRole : 'role_viewer'
  return {
    username: entryUsername(role),
    email: null,
    is_admin: admin,
    capabilities: systemBlock(role),
    teams: [],
    projects: admin
      ? [{ project_id: ENTRY_PROJECT, role: managerRole, sources: ['system_admin'], grants: {} }]
      : [{ project_id: ENTRY_PROJECT, role: projectRole, sources: ['direct'], grants: { direct: projectRole } }],
  }
}

const UI_SETTINGS = { settings: { designer_taskbar_style: 'modern' } }

/** Answers of the entry spec: who is signed in, the default workspace and the display settings; everything else is not found. */
export function serveDesignerEntry(role: EntryRole): void {
  apiFake.on('* /*', notFound())
  signedIn({ username: entryUsername(role), admin: role === 'system_admin' })
  const admin = role === 'system_admin'
  const refused = admin ? {} : { 'workspace.project.create': { reason: 'role_limit' } }
  apiFake.on('GET /auth/me', apiFake.ok(meFor(role, 'role_project_manager')))
  apiFake.on('GET /api/v1/workspaces', apiFake.ok({
    workspaces: [{ workspace_id: 'ws_default', is_default: true, capabilities: wireBlock(WORKSPACE_ACTIONS, admin ? 'admin' : 'member', refused) }],
  }))
  apiFake.on('GET /api/v1/me/ui-settings', apiFake.ok(UI_SETTINGS))
}

// The role_viewer rows of the deployed role table: exactly these six project actions.
const VIEWER_HOLDS = ['project.view', 'project.document.read', 'project.group.read', 'project.git.read', 'project.settings.read', 'project.member.read']

function projectBlock(role: EntryRole) {
  if (role === 'viewer') {
    return wireBlock(PROJECT_ACTIONS, 'role_viewer', refusedAll(PROJECT_ACTIONS.filter((action) => !VIEWER_HOLDS.includes(action)), 'role_limit'))
  }
  // A project manager is role_admin on the project; a system administrator holds every action.
  return wireBlock(PROJECT_ACTIONS, 'role_admin')
}

/** Answers of the opened-project spec: the entry answers plus one project of the workspace with its tree, Git status and capabilities. */
export function serveDesignerProjectEntry(role: EntryRole): void {
  apiFake.on('* /*', notFound())
  signedIn({ username: entryUsername(role), admin: role === 'system_admin' })
  const admin = role === 'system_admin'
  const workspace = { workspace_id: 'ws_opus_rbac_1128', name: WORKSPACE_NAME }
  const refused = admin
    ? {}
    : {
        'workspace.project.create': { reason: 'role_limit' },
        'workspace.admin': { reason: 'role_limit' },
        'workspace.member.manage': { reason: 'role_limit' },
        'workspace.team.manage': { reason: 'role_limit' },
      }
  apiFake.on('GET /auth/me', apiFake.ok(meFor(role, 'role_admin')))
  apiFake.on('GET /api/v1/workspaces', apiFake.ok({
    workspaces: [{ ...workspace, is_default: true, capabilities: wireBlock(WORKSPACE_ACTIONS, admin ? 'admin' : 'member', refused) }],
  }))
  apiFake.on('GET /api/v1/me/ui-settings', apiFake.ok(UI_SETTINGS))
  apiFake.on('GET /api/v1/projects', apiFake.ok({
    projects: [{
      project_id: ENTRY_PROJECT,
      project_name: ENTRY_PROJECT,
      description: WORKSPACE_NAME,
      is_active: 1,
      workspace_id: workspace.workspace_id,
      modules: [],
      capabilities: projectBlock(role),
    }],
  }))
  apiFake.on(`GET /api/v1/projects/${ENTRY_PROJECT}/capabilities`, apiFake.ok({ capabilities: projectBlock(role) }))
  apiFake.on(`GET /api/v1/projects/${ENTRY_PROJECT}/groups/tree`, apiFake.ok({
    data: {
      nodes: [{
        id: `project:${ENTRY_PROJECT}`, parent_id: null, node_type: 'project', label: ENTRY_PROJECT,
        type_code: null, number: null, filename: null, has_md: false, md_path: null,
      }],
    },
  }))
  apiFake.on(`GET /api/v1/projects/${ENTRY_PROJECT}/git/status`, apiFake.ok({
    ok: true,
    status: { enabled: true, base_branch: 'v0.2', base_branch_configured: true, slots: [] },
  }))
  apiFake.on('GET /api/v1/ai-invoke/active', apiFake.ok({ ok: true, active: false }))
  apiFake.on('GET /api/v1/ai-invoke/project-activity', apiFake.ok({ ok: true, flows: [] }))
}

/** Run src/app/main.ts for `/app<url>` with an empty `#app` host, as the browser loads the page. The app is taken down after the test. */
export async function bootMainAt(url: string): Promise<void> {
  window.history.replaceState({}, '', `/app${url}`)
  document.body.insertAdjacentHTML('beforeend', '<div id="app"></div>')
  const host = document.querySelector('#app') as (Element & { __vue_app__?: { unmount: () => void } }) | null
  onTestFinished(() => { host?.__vue_app__?.unmount() })
  vi.resetModules()
  // The Designer is loaded first so the boot, which loads it on demand, does not wait for the module to be built.
  await import('@/features/designer')
  await import('@/app/main')
}

/** How many times `GET <path>` left since request number `since` (the index in the request list). */
export function readsOf(path: string, since = 0): number {
  return apiFake.requests.slice(since).filter((request) => request.method === 'GET' && request.path === path).length
}

/** The permission-related reads the entry specs count; `rounds` is the combined read of a permission round. */
export function permissionReads(since = 0): { rounds: number; me: number; uiSettings: number; workspaces: number } {
  return {
    rounds: readsOf('/api/v1/me/capabilities', since),
    me: readsOf('/auth/me', since),
    uiSettings: readsOf('/api/v1/me/ui-settings', since),
    workspaces: readsOf('/api/v1/workspaces', since),
  }
}
