// Project list, storage-root, git and commit message answers for the project settings screens' specs, on apiFake.
import { useCurrentUser, type CurrentUser } from '@/core/auth/currentUser'
import { loadSettingsAccess, resetSettingsAccess } from '@/features/settings/capabilities'
import { parseCapabilities } from '@shared/permissions/capabilities'
import { PROJECT_ACTIONS, SYSTEM_ACTIONS, serveSeededUserRefresh, setCurrentUserWithCaps, wireBlock } from '@testkit/seed/shared/permissions/capabilities'
import { settle } from '@testkit/time/settle'
import { apiFake } from '@testkit/network/apiFake'
import { httpError, notFound, serverError } from '@testkit/network/httpErrors'
import { callOf } from '@testkit/seed/features/settings/settingsReplies'

export const LIST = 'GET /api/v1/projects?status=all'
export const ROOT = (id: string) => `GET /api/v1/projects/${id}/storage-root`
export const GIT = (id: string) => `GET /api/v1/projects/${id}/git/config`
export const SETTINGS = (id: string) => `GET /api/v1/projects/${id}/settings`
export const SAVE_SETTINGS = (id: string) => `PATCH /api/v1/projects/${id}/settings`
export const SECRET_MASK = 'ghp_****9f2c'

export const P1_ROOT = { project_id: 'p1', configured_value: '/srv/flowgate-system', project_override: '/data/p1-override', effective_value: '/env/flowgate', effective_source: 'env', env_override: true }
export const P2_ROOT = { project_id: 'p2', configured_value: null, project_override: null, effective_value: '/opt/flowgate/storage', effective_source: 'default', env_override: false }
export const P3_ROOT = { project_id: 'p3', configured_value: '/srv/flowgate-system', project_override: null, effective_value: '/srv/flowgate-system', effective_source: 'system_setting', env_override: false }
export const P1_GIT = {
  ok: true,
  configured: true,
  config: {
    project_id: 'p1', repo_url: 'https://git.example.com/team/alpha.git', provider: 'gitea', username: 'bot-user',
    secret_masked: SECRET_MASK, has_secret: true, base_branch: 'develop', default_finalize_action: 'push', enabled: true,
    translate_url: 'http://translate.local', author_name: 'Alpha Bot', author_email: 'alpha-bot@example.com',
    tr_scope_stage: 'warn', updated_at: '2026-10-19T01:02:03Z',
  },
}
export const P3_GIT = {
  ok: true,
  configured: true,
  config: {
    project_id: 'p3', repo_url: 'git@git.example.com:team/charlie.git', provider: 'generic', username: null,
    secret_masked: null, has_secret: false, base_branch: 'main', default_finalize_action: 'wait', enabled: false,
    translate_url: null, author_name: null, author_email: null, tr_scope_stage: 'observe', updated_at: null,
  },
}

/** The server state the screens read. `fail` maps a request ("METHOD /path?query") to the status it is refused with. */
export const projectState = {
  projects: [] as unknown[],
  listBody: null as unknown,
  roots: {} as Record<string, unknown>,
  gits: {} as Record<string, unknown>,
  /** The commit message style of a project; one that is not here has the default. */
  styles: {} as Record<string, { commit_message_mode: string; commit_message_style: string }>,
  fail: {} as Record<string, number>,
  /** Rows of the capability probe (GET /api/v1/projects?status=active): the projects the person can see. */
  capRows: [] as unknown[],
}

// p1 active (override shadowed by FLOWGATE_STORAGE_DIR, Git configured with a secret), p2 inactive
// (no override, Git not configured), p3 active (system Root, Git configured without secret / author).
// The database answers is_active as 1 / 0; __SYSTEM__ is the bookkeeping row every list drops.
export function projectFixtures(): unknown[] {
  return [
    { project_id: '__SYSTEM__', project_name: 'System', description: null, is_active: 1, color: null, modules: [] },
    { project_id: 'p1', project_name: 'Alpha', description: 'First project', is_active: 1, color: '#ff0000', workspace_id: 'w1', modules: [{ name: 'v01', title: 'Version 1' }, { name: 'v02', title: 'v02' }] },
    { project_id: 'p2', project_name: 'Bravo (archived)', description: null, is_active: 0, color: null, modules: [] },
    { project_id: 'p3', project_name: 'Charlie', description: '', is_active: 1, color: null, modules: [{ name: 'main', title: 'main' }] },
  ]
}

export function resetProjectState(): void {
  projectState.projects = projectFixtures()
  projectState.listBody = null
  projectState.roots = { p1: P1_ROOT, p2: P2_ROOT, p3: P3_ROOT }
  projectState.gits = { p1: P1_GIT, p3: P3_GIT }
  projectState.styles = {}
  projectState.fail = {}
  projectState.capRows = []
}

const failure = (status: number) => httpError(status, { detail: status === 403 ? 'Forbidden' : `status ${status}` })
const projectIdOf = (path: string) => decodeURIComponent(path.split('/')[4] ?? '')

/** The project reads — the list, the storage root, the git config and the settings (the probe shares the list route) — and the settings save. */
export function serveProjects(withCapabilities = false): void {
  // Any other read is refused, so an unexpected request shows up in the request log.
  apiFake.on('GET /api/v1/*', serverError('unexpected request in test'))
  apiFake.on('GET /api/v1/projects', (request) => {
    if (request.query.status === 'active') return apiFake.ok({ projects: projectState.capRows })
    const status = projectState.fail[callOf(request)]
    if (status) return failure(status)
    if (projectState.listBody !== null) return apiFake.ok(projectState.listBody)
    if (!withCapabilities) return apiFake.ok({ projects: projectState.projects })
    const admin = useCurrentUser().user.value?.isAdmin === true
    const overrides = projectState.capRows as { project_id: string; capabilities: unknown }[]
    const projects = (projectState.projects as { project_id: string }[]).map((row) => ({
      ...row,
      capabilities: overrides.find((entry) => entry.project_id === row.project_id)?.capabilities
        ?? (admin ? wireBlock(PROJECT_ACTIONS, 'role_admin') : wireBlock(PROJECT_ACTIONS, 'role_viewer', {
          'project.settings.read': { reason: 'role_limit' },
          'project.member.read': { reason: 'role_limit' },
        })),
    }))
    return apiFake.ok({ projects })
  })
  apiFake.on('GET /api/v1/projects/:id/storage-root', (request) => {
    const status = projectState.fail[callOf(request)]
    if (status) return failure(status)
    const id = projectIdOf(request.path)
    if (!(id in projectState.roots)) return notFound('Project not found')
    return apiFake.ok(projectState.roots[id])
  })
  apiFake.on('GET /api/v1/projects/:id/git/config', (request) => {
    const status = projectState.fail[callOf(request)]
    if (status) return failure(status)
    return apiFake.ok(projectState.gits[projectIdOf(request.path)] ?? { ok: true, configured: false, config: null })
  })
  const settingsOf = (id: string) => ({
    project_id: id, digits_group: 4, ...(projectState.styles[id] ?? { commit_message_mode: 'default', commit_message_style: '' }),
  })
  apiFake.on('GET /api/v1/projects/:id/settings', (request) => {
    const status = projectState.fail[callOf(request)]
    return status ? failure(status) : apiFake.ok(settingsOf(projectIdOf(request.path)))
  })
  apiFake.on('PATCH /api/v1/projects/:id/settings', (request) => {
    const status = projectState.fail[callOf(request)]
    if (status) return failure(status)
    const id = projectIdOf(request.path)
    const { commit_message_mode, commit_message_style } = { ...settingsOf(id), ...(request.body as object) }
    projectState.styles[id] = { commit_message_mode, commit_message_style }
    return apiFake.ok(settingsOf(id))
  })
}

/** Current settings access is established by reading the menu's permission lists before exercising project-screen reads. */
export async function seedProjectSettingsAccess(user: CurrentUser): Promise<void> {
  const refused = user.isAdmin ? {} : Object.fromEntries(SYSTEM_ACTIONS.map((action) => [action, { reason: 'system_admin_only' }]))
  setCurrentUserWithCaps({ ...user, capabilities: parseCapabilities(wireBlock(SYSTEM_ACTIONS, user.isAdmin ? 'system_admin' : null, refused)) })
  serveSeededUserRefresh()
  apiFake.on('GET /api/v1/workspaces', apiFake.ok({ workspaces: [], can_create: user.isAdmin }))
  apiFake.on('GET /api/v1/system/agents', apiFake.ok({ agents: [] }))
  await settle()
  resetSettingsAccess()
  await loadSettingsAccess()
}
