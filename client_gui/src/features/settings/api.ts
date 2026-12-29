// Environment Settings API adapter. Reuses the `@shared/api` transport.
// The routes answer {"detail": {"code"}}; a known code is shown as gui.settings.errors.<code>.

import { deleteRequest, extractApiErrorMessage, getRequest, patchRequest, postRequest, putRequest } from '@shared/api'
import { normalizeApiError } from '@shared/apiErrors'
import i18n from '@shared/i18n'
import type {
  AgentEnrollment,
  AiMode,
  ChangeAnswer,
  ChangeMode,
  ChangePreview,
  ChangeRequest,
  CreateUserInput,
  EnvVar,
  EnvVarChanges,
  EnvVarCreate,
  EnvVarsResponse,
  MemberCandidate,
  PolicyResource,
  ProjectAccess,
  ProjectCommitMessage,
  ProjectCreatePolicy,
  ProjectDirectMember,
  ProjectGitConfigView,
  ProjectMemberCandidates,
  ProjectStorageRoot,
  ProjectTeamRole,
  RegisteredCommand,
  RegisteredCommandChanges,
  ResourceType,
  SecurityPolicy,
  ScratchUnit,
  TestImageFormat,
  SecurityResponse,
  SystemAgent,
  SystemAgentChanges,
  SystemAgentCreate,
  SystemPath,
  SystemPathsResponse,
  SystemSettingRow,
  SystemStorageRoot,
  SystemUser,
  SystemUserDetail,
  SystemUsersResponse,
  Team,
  TeamCatalogDetail,
  TeamCatalogEntry,
  TeamDetail,
  TeamListResponse,
  UserCredentialResult,
  WorkspaceDetail,
  WorkspaceListResponse,
  WorkspaceRole,
  WorkspaceTeam,
  WorkspaceTeamLink,
  WorkspaceTeamRole,
} from './types'

const API = '/api/v1'
const ws = (id: string) => `${API}/workspaces/${encodeURIComponent(id)}`
const user = (id: string) => `${API}/system/users/${encodeURIComponent(id)}`
const agent = (id: string) => `${API}/system/agents/${encodeURIComponent(id)}`
const project = (id: string) => `${API}/projects/${encodeURIComponent(id)}`

export class SettingsRequestError extends Error {
  /**
   * `status` is the HTTP status when there was a response (401 / 403 / 500 …), else null.
   * `details` holds the other fields of the error body next to `code` (e.g. workspace_not_empty's counts);
   * empty when there were none.
   */
  constructor(
    message: string,
    readonly code: string | null,
    readonly status: number | null = null,
    readonly details: Readonly<Record<string, unknown>> = {},
  ) {
    super(message)
    this.name = 'SettingsRequestError'
  }
}

function codeOf(error: unknown): string | null {
  const { code, status } = normalizeApiError(error)
  // require_permission answers a bare 403 "Forbidden" without a code.
  return code ?? (status === 403 ? 'forbidden' : null)
}

/** The error body's fields other than `code` ({"detail": {"code", …}} or {"error": {"code", …}}). */
function detailsOf(error: unknown): Readonly<Record<string, unknown>> {
  const rest: Record<string, unknown> = { ...normalizeApiError(error).source }
  delete rest.code
  return Object.freeze(rest)
}

const countOf = (value: unknown): number => (typeof value === 'number' && Number.isFinite(value) && value > 0 ? value : 0)

/**
 * A refusal whose body carries more than the code, worded with those fields; null when the fields are missing
 * (the code's plain message is shown then).
 * - workspace_not_empty: the projects / members / teams still there, leaving out the ones at 0.
 * - workspace_owner: the workspaces whose Owner the person is (hand them over first).
 */
function detailedMessage(code: string | null, details: Readonly<Record<string, unknown>>): string | null {
  const t = (key: string, params: Record<string, unknown>) => String(i18n.global.t(key, params))
  if (code === 'workspace_not_empty') {
    const fields = (['projects', 'members', 'teams'] as const).filter((field) => countOf(details[field]) > 0)
    if (!fields.length) return null
    const list = fields.map((field) => t(`gui.settings.workspaces.not_empty_${field}`, { n: countOf(details[field]) })).join(', ')
    // Korean picks the subject particle by the last item: a list ending in members has its own wording rather than the item-counter wording.
    return t(fields[fields.length - 1] === 'members' ? 'gui.settings.workspaces.not_empty_counts_members' : 'gui.settings.workspaces.not_empty_counts', { list })
  }
  if (code === 'workspace_owner') {
    const rows = Array.isArray(details.workspaces) ? details.workspaces : []
    const names = rows
      .map((row) => (row && typeof row === 'object' ? (row as { name?: unknown; workspace_id?: unknown }) : null))
      .map((row) => (typeof row?.name === 'string' && row.name ? row.name : typeof row?.workspace_id === 'string' ? row.workspace_id : ''))
      .filter(Boolean)
    return names.length ? t('gui.settings.users.workspace_owner_names', { names: names.join(', ') }) : null
  }
  return null
}

/**
 * Why a workspace cannot be deleted, from the counts its list row carries (`delete_blockers`): the same
 * wording as the server's workspace_not_empty refusal. null when nothing is left.
 */
export const workspaceNotEmptyMessage = (counts: Readonly<Record<string, unknown>>): string | null =>
  detailedMessage('workspace_not_empty', counts)

async function call<T>(request: () => Promise<{ data: T }>, fallbackKey: string): Promise<T> {
  try {
    return (await request()).data
  } catch (error) {
    const code = codeOf(error)
    const details = detailsOf(error)
    const key = code ? `gui.settings.errors.${code}` : ''
    const fallback = String(i18n.global.t(`gui.settings.errors.${fallbackKey}`))
    const message =
      detailedMessage(code, details) ?? (key && i18n.global.te(key) ? String(i18n.global.t(key)) : extractApiErrorMessage(error, fallback))
    throw new SettingsRequestError(message, code, normalizeApiError(error).status, details)
  }
}

// ── Workspaces (mockup 11 / 12) ────────────────────────────────────────────────

export const listWorkspaces = () =>
  call(() => getRequest<WorkspaceListResponse>(`${API}/workspaces`), 'load_failed')

export const createWorkspace = (name: string, ownerUserId: string | null) =>
  call(() => postRequest<WorkspaceDetail>(`${API}/workspaces`, { name, owner_user_id: ownerUserId }), 'save_failed')

export const getWorkspace = (id: string) => call(() => getRequest<WorkspaceDetail>(ws(id)), 'load_failed')

export const updateWorkspace = (id: string, patch: { name?: string; status?: 'active' | 'disabled' }) =>
  call(() => patchRequest<WorkspaceDetail>(ws(id), patch), 'save_failed')

export const deleteWorkspace = (id: string) =>
  call(() => deleteRequest<{ ok: boolean }>(ws(id)), 'save_failed')

export const listMemberCandidates = async (id: string, q: string) =>
  (await call(() => getRequest<{ users: MemberCandidate[] }>(`${ws(id)}/member-candidates`, { q }), 'load_failed')).users

// ── Access changes: preview first, then apply with the revision ────────────
// Every change of who may do what — workspace members and defaults, teams, project roles — goes
// through the server's common change path. The same method, path and body are sent twice: first with
// `?preview=true` (nothing is written; the answer is { revision, impact }), then with
// `?revision=<that number>` (applied; the answer is { revision, result }). When someone changed
// access in between the server answers 409 revision_conflict and the screen previews again.

/** The path of one access-change call in the given mode. */
function changePath(path: string, mode: ChangeMode): string {
  return `${path}${'preview' in mode ? '?preview=true' : `?revision=${encodeURIComponent(String(mode.revision))}`}`
}

export const isPreview = <T>(answer: ChangeAnswer<T>): answer is ChangePreview => 'impact' in answer

export const addMember = (id: string, userId: string, role: Exclude<WorkspaceRole, 'owner'>): ChangeRequest<WorkspaceDetail> => (mode) =>
  call(() => postRequest<ChangeAnswer<WorkspaceDetail>>(changePath(`${ws(id)}/members`, mode), { user_id: userId, role }), 'save_failed')

export const changeMemberRole = (id: string, userId: string, role: Exclude<WorkspaceRole, 'owner'>): ChangeRequest<WorkspaceDetail> => (mode) =>
  call(() => patchRequest<ChangeAnswer<WorkspaceDetail>>(changePath(`${ws(id)}/members/${encodeURIComponent(userId)}`, mode), { role }), 'save_failed')

export const removeMember = (id: string, userId: string): ChangeRequest<WorkspaceDetail> => (mode) =>
  call(() => deleteRequest<ChangeAnswer<WorkspaceDetail>>(changePath(`${ws(id)}/members/${encodeURIComponent(userId)}`, mode)), 'save_failed')

/**
 * Hand the workspace's Owner to a member; the current owner becomes Admin (workspace.admin). Someone in only
 * through a team is accepted too: they become a direct Owner and stay in the team.
 */
export const transferOwner = (id: string, userId: string): ChangeRequest<WorkspaceDetail> => (mode) =>
  call(() => postRequest<ChangeAnswer<WorkspaceDetail>>(changePath(`${ws(id)}/owner`, mode), { user_id: userId }), 'save_failed')

export const setDefaultAccess = (id: string, defaults: Partial<Record<WorkspaceRole, ProjectAccess>>): ChangeRequest<WorkspaceDetail> => (mode) =>
  call(() => putRequest<ChangeAnswer<WorkspaceDetail>>(changePath(`${ws(id)}/access/defaults`, mode), defaults), 'save_failed')

export const setProjectAccess = (id: string, projectId: string, userId: string, access: ProjectAccess | 'default'): ChangeRequest<WorkspaceDetail> => (mode) =>
  call(
    () => putRequest<ChangeAnswer<WorkspaceDetail>>(changePath(`${ws(id)}/access/exceptions`, mode), { project_id: projectId, user_id: userId, access }),
    'save_failed',
  )

// ── Teams (Settings › Team) ─────────────────────────────────────────────────────────────
// A team belongs to no workspace: /api/v1/teams. Changing one is for system administrators only.
const teams = `${API}/teams`
const team = (teamId: string) => `${teams}/${encodeURIComponent(teamId)}`

export const listTeams = () => call(() => getRequest<TeamListResponse>(teams), 'load_failed')

export const getTeam = (teamId: string) => call(() => getRequest<TeamDetail>(team(teamId)), 'load_failed')

export const createTeam = (name: string): ChangeRequest<Team> => (mode) =>
  call(() => postRequest<ChangeAnswer<Team>>(changePath(teams, mode), { name }), 'save_failed')

export const renameTeam = (teamId: string, name: string): ChangeRequest<Team> => (mode) =>
  call(() => patchRequest<ChangeAnswer<Team>>(changePath(team(teamId), mode), { name }), 'save_failed')

export const disableTeam = (teamId: string): ChangeRequest<Team> => (mode) =>
  call(() => postRequest<ChangeAnswer<Team>>(changePath(`${team(teamId)}/disable`, mode), {}), 'save_failed')

/** Turn a disabled team back on: the same request and answer as disableTeam. */
export const enableTeam = (teamId: string): ChangeRequest<Team> => (mode) =>
  call(() => postRequest<ChangeAnswer<Team>>(changePath(`${team(teamId)}/enable`, mode), {}), 'save_failed')

export const addTeamMember = (teamId: string, userId: string): ChangeRequest<unknown> => (mode) =>
  call(() => putRequest<ChangeAnswer<unknown>>(changePath(`${team(teamId)}/members/${encodeURIComponent(userId)}`, mode), {}), 'save_failed')

export const removeTeamMember = (teamId: string, userId: string): ChangeRequest<unknown> => (mode) =>
  call(() => deleteRequest<ChangeAnswer<unknown>>(changePath(`${team(teamId)}/members/${encodeURIComponent(userId)}`, mode)), 'save_failed')

// ── Teams added to a workspace ─────────────────────────────────
// Teams live outside the workspaces (/teams); a workspace adds a team with a role (admin | member,
// never owner) and its people become members. Adding / changing / taking out goes through the
// common change path like the other access changes.
const workspaceTeam = (workspaceId: string, teamId: string) => `${ws(workspaceId)}/teams/${encodeURIComponent(teamId)}`

/** The teams added to the workspace with their people (workspace.member.manage). */
export const listWorkspaceTeams = async (workspaceId: string) =>
  (await call(() => getRequest<{ teams: WorkspaceTeam[] }>(`${ws(workspaceId)}/teams`), 'load_failed')).teams

/** Every team, to pick the one to add (system admin, or workspace.member.manage on some workspace). */
export const listTeamCatalog = async () =>
  (await call(() => getRequest<{ teams: TeamCatalogEntry[] }>(`${API}/teams`), 'load_failed')).teams

export const getTeamCatalogDetail = (teamId: string) =>
  call(() => getRequest<TeamCatalogDetail>(`${API}/teams/${encodeURIComponent(teamId)}`), 'load_failed')

/** Add the team to the workspace, or change its role when it is already in. */
export const setWorkspaceTeam = (workspaceId: string, teamId: string, role: WorkspaceTeamRole): ChangeRequest<WorkspaceTeamLink> => (mode) =>
  call(() => putRequest<ChangeAnswer<WorkspaceTeamLink>>(changePath(workspaceTeam(workspaceId, teamId), mode), { role }), 'save_failed')

export const removeWorkspaceTeam = (workspaceId: string, teamId: string): ChangeRequest<WorkspaceTeamLink> => (mode) =>
  call(() => deleteRequest<ChangeAnswer<WorkspaceTeamLink>>(changePath(workspaceTeam(workspaceId, teamId), mode)), 'save_failed')

// ── Project members (Settings › Project › Members): the /rbac routes ───────────────────────
const rbacProject = (projectId: string) => `/rbac/projects/${encodeURIComponent(projectId)}`

export const listProjectMembers = (projectId: string) =>
  call(() => getRequest<ProjectDirectMember[]>(`${rbacProject(projectId)}/members`), 'load_failed')

export const listProjectTeamRoles = async (projectId: string) =>
  (await call(() => getRequest<{ teams: ProjectTeamRole[] }>(`${rbacProject(projectId)}/team-roles`), 'load_failed')).teams

/** Only for someone who may manage the project's members (403 otherwise). */
export const getProjectMemberCandidates = (projectId: string) =>
  call(() => getRequest<ProjectMemberCandidates>(`${rbacProject(projectId)}/member-candidates`), 'load_failed')

export const assignProjectUserRole = (projectId: string, userId: string, roleId: string): ChangeRequest<unknown> => (mode) =>
  call(
    () => postRequest<ChangeAnswer<unknown>>(changePath(`/rbac/users/${encodeURIComponent(userId)}/roles`, mode), { project_id: projectId, role_id: roleId }),
    'save_failed',
  )

export const revokeProjectUserRole = (projectId: string, userId: string): ChangeRequest<unknown> => (mode) =>
  call(
    () => deleteRequest<ChangeAnswer<unknown>>(changePath(`/rbac/users/${encodeURIComponent(userId)}/roles/${encodeURIComponent(projectId)}`, mode)),
    'save_failed',
  )

export const assignProjectTeamRole = (projectId: string, teamId: string, roleId: string): ChangeRequest<unknown> => (mode) =>
  call(
    () => putRequest<ChangeAnswer<unknown>>(changePath(`${rbacProject(projectId)}/team-roles/${encodeURIComponent(teamId)}`, mode), { role_id: roleId }),
    'save_failed',
  )

export const revokeProjectTeamRole = (projectId: string, teamId: string): ChangeRequest<unknown> => (mode) =>
  call(() => deleteRequest<ChangeAnswer<unknown>>(changePath(`${rbacProject(projectId)}/team-roles/${encodeURIComponent(teamId)}`, mode)), 'save_failed')

export const setWorkspacePolicy = (id: string, patch: { ai_mode?: AiMode; project_create?: ProjectCreatePolicy }) =>
  call(() => putRequest<WorkspaceDetail>(`${ws(id)}/policy`, patch), 'save_failed')

export const listPolicyResources = (id: string) =>
  call(() => getRequest<{ providers: PolicyResource[]; agents: PolicyResource[] }>(`${ws(id)}/policy/resources`), 'load_failed')

export const allowResource = (id: string, resourceType: ResourceType, resourceId: string) =>
  call(
    () => postRequest<WorkspaceDetail>(`${ws(id)}/policy/allowlist`, { resource_type: resourceType, resource_id: resourceId }),
    'save_failed',
  )

export const revokeResource = (id: string, resourceType: ResourceType, resourceId: string) =>
  call(
    () => deleteRequest<WorkspaceDetail>(
      `${ws(id)}/policy/allowlist/${encodeURIComponent(resourceType)}/${encodeURIComponent(resourceId)}`,
    ),
    'save_failed',
  )

// ── System › "사용자" (mockup 13) ─────────────────────────────────────────────────

export const listSystemUsers = () =>
  call(() => getRequest<SystemUsersResponse>(`${API}/system/users`), 'load_failed')

/** One person with the teams they are in and the final role on each project. */
export const getSystemUser = (id: string) =>
  call(() => getRequest<SystemUserDetail>(user(id)), 'load_failed')

/**
 * A FlowGate account: only the four fields the server reads; workspace_id is never sent.
 * An OS user: auth_source 'os' with the OS account name, the name, is_admin and the
 * email only when one was typed (optional); never start or a password.
 */
export const createSystemUser = (input: CreateUserInput) =>
  call(
    () => postRequest<UserCredentialResult>(
      `${API}/system/users`,
      input.auth_source === 'os'
        ? {
            auth_source: 'os', username: input.username ?? '', name: input.name, is_admin: input.is_admin,
            ...(input.email ? { email: input.email } : {}),
          }
        : { name: input.name, email: input.email, start: input.start, is_admin: input.is_admin },
    ),
    'save_failed',
  )

export const setSystemAdmin = (id: string, isAdmin: boolean) =>
  call(() => putRequest<SystemUser>(`${user(id)}/admin`, { is_admin: isAdmin }), 'save_failed')

export const disableSystemUser = (id: string) =>
  call(() => postRequest<SystemUser>(`${user(id)}/disable`, {}), 'save_failed')

export const enableSystemUser = (id: string) =>
  call(() => postRequest<SystemUser>(`${user(id)}/enable`, {}), 'save_failed')

export const resendInvite = (id: string) =>
  call(() => postRequest<UserCredentialResult>(`${user(id)}/invite`, {}), 'save_failed')

export const resetPassword = (id: string) =>
  call(() => postRequest<UserCredentialResult>(`${user(id)}/password-reset`, {}), 'save_failed')

export const resetTfa = (id: string) =>
  call(() => postRequest<SystemUser>(`${user(id)}/tfa-reset`, {}), 'save_failed')

// ── System › General ─────────────────────────────
// Two read contracts — the Root of GET /system/storage-root (never /system/settings/storage-root)
// and the rows of GET /system/settings — and separate saves on PATCH /system/settings: the
// Scratch value/unit pair together in one request (the server writes it in one transaction), and
// attach_upload_max_mb alone, test_image_format alone, and flow_work_dir alone. Nothing else rides along;
// storage_root is never in `updates`.
// (ai_repeat_count_max is no longer edited from this screen.)

export const getSystemStorageRoot = () =>
  call(() => getRequest<SystemStorageRoot>(`${API}/system/storage-root`), 'load_failed')

export const getSystemSettings = async () =>
  (await call(() => getRequest<{ settings?: SystemSettingRow[] }>(`${API}/system/settings`), 'load_failed')).settings

/** Both keys as the strings the API stores — never converted to minutes. */
export const saveScratchRetention = async (value: string, unit: ScratchUnit) =>
  (await call(
    () => patchRequest<{ updated?: SystemSettingRow[] }>(`${API}/system/settings`, {
      updates: { scratch_ttl_value: value, scratch_ttl_unit: unit },
    }),
    'save_failed',
  )).updated

/** Attachment upload limit per file in whole MB (attach_upload_max_mb, 1~100), alone. The server corrects
 *  the value by the same rule as the screen and answers the stored one. */
export const saveAttachUploadMaxMb = async (value: string) =>
  (await call(
    () => patchRequest<{ updated?: SystemSettingRow[] }>(`${API}/system/settings`, { updates: { attach_upload_max_mb: value } }),
    'save_failed',
  )).updated

/** How a test evidence image is stored (test_image_format), alone. The server refuses a value it does not know. */
export const saveTestImageFormat = async (value: TestImageFormat) =>
  (await call(
    () => patchRequest<{ updated?: SystemSettingRow[] }>(`${API}/system/settings`, { updates: { test_image_format: value } }),
    'save_failed',
  )).updated

/** The Flow `work` folder (flow_work_dir), alone. A blank value clears the stored one: the server then answers its
 *  default `${FLOWGATE_STORAGE_ROOT}/${FLOWGATE_FLOWS_BASE}/${FLOWGATE_GROUP}/${FLOWGATE_FLOW_NUMBER}/work`. */
export const saveFlowWorkDir = async (value: string) =>
  (await call(
    () => patchRequest<{ updated?: SystemSettingRow[] }>(`${API}/system/settings`, { updates: { flow_work_dir: value } }),
    'save_failed',
  )).updated

// ── System › System Agent ─────────────────────
// Only the /system/agents management family of api/v1/agent_routes.py (the one the old
// client/src/settings AgentsView used). The Agent runtime routes /agent/enrollments and
// /agent/heartbeat are never called from here. Errors come as {"ok":false,"error":{"code"}} and go
// through the same code → gui.settings.errors.<code> mapping. Bodies are built field by field so
// nothing else rides along: PATCH never carries location / connection_mode, and the two actions
// without input send the route's Empty model as {} (the body itself is required).

export const listSystemAgents = async () =>
  (await call(() => getRequest<{ agents?: SystemAgent[] }>(`${API}/system/agents`), 'load_failed')).agents

export const createSystemAgent = (input: SystemAgentCreate) =>
  call(
    () => postRequest<SystemAgent>(`${API}/system/agents`, {
      name: input.name,
      remote_workdir: input.remote_workdir,
      workspace_cleanup_enabled: input.workspace_cleanup_enabled,
      workspace_cleanup_retention_hours: input.workspace_cleanup_retention_hours,
      max_concurrent_jobs: input.max_concurrent_jobs,
    }),
    'save_failed',
  )

export const updateSystemAgent = (id: string, changes: SystemAgentChanges) => {
  const body: SystemAgentChanges = {}
  if (changes.max_concurrent_jobs !== undefined) body.max_concurrent_jobs = changes.max_concurrent_jobs
  if (changes.name !== undefined) body.name = changes.name
  if (changes.enabled !== undefined) body.enabled = changes.enabled
  if (changes.remote_workdir !== undefined) body.remote_workdir = changes.remote_workdir
  if (changes.workspace_cleanup_enabled !== undefined) body.workspace_cleanup_enabled = changes.workspace_cleanup_enabled
  if (changes.workspace_cleanup_retention_hours !== undefined) body.workspace_cleanup_retention_hours = changes.workspace_cleanup_retention_hours
  return call(() => patchRequest<SystemAgent>(agent(id), body), 'save_failed')
}

export const issueAgentEnrollment = (id: string) =>
  call(() => postRequest<AgentEnrollment>(`${agent(id)}/enrollments`, {}), 'action_failed')

export const revokeAgentCredential = (id: string) =>
  call(() => postRequest<SystemAgent>(`${agent(id)}/credential/revoke`, {}), 'action_failed')

export const deleteSystemAgent = (id: string) =>
  call(() => deleteRequest<unknown>(agent(id)), 'action_failed')

// Personal management keeps the same DTOs; ownership is assigned by the server.
const personalAgent = (id: string) => `${API}/me/agents/${encodeURIComponent(id)}`
export const listPersonalAgents = async () =>
  (await call(() => getRequest<{ agents?: SystemAgent[] }>(`${API}/me/agents`), 'load_failed')).agents
export const createPersonalAgent = (input: SystemAgentCreate) =>
  call(() => postRequest<SystemAgent>(`${API}/me/agents`, {
    name: input.name, remote_workdir: input.remote_workdir,
    workspace_cleanup_enabled: input.workspace_cleanup_enabled,
    workspace_cleanup_retention_hours: input.workspace_cleanup_retention_hours,
    max_concurrent_jobs: input.max_concurrent_jobs,
  }), 'save_failed')
export const updatePersonalAgent = (id: string, changes: SystemAgentChanges) => {
  const body: SystemAgentChanges = {}
  if (changes.max_concurrent_jobs !== undefined) body.max_concurrent_jobs = changes.max_concurrent_jobs
  if (changes.name !== undefined) body.name = changes.name
  if (changes.enabled !== undefined) body.enabled = changes.enabled
  if (changes.remote_workdir !== undefined) body.remote_workdir = changes.remote_workdir
  if (changes.workspace_cleanup_enabled !== undefined) body.workspace_cleanup_enabled = changes.workspace_cleanup_enabled
  if (changes.workspace_cleanup_retention_hours !== undefined) body.workspace_cleanup_retention_hours = changes.workspace_cleanup_retention_hours
  return call(() => patchRequest<SystemAgent>(personalAgent(id), body), 'save_failed')
}
export const issuePersonalAgentEnrollment = (id: string) =>
  call(() => postRequest<AgentEnrollment>(`${personalAgent(id)}/enrollments`, {}), 'action_failed')
export const deletePersonalAgent = (id: string) =>
  call(() => deleteRequest<unknown>(personalAgent(id)), 'action_failed')

// ── Project lookup · project selection and its all-projects table (D §2.3/§2.4/§2.8) ──────
// Four existing GETs: the project list (status=all; the "활성" filter is the screen's own display
// rule, not a server permission filter), one project's storage Root, its Git config and its settings
// (for the commit message style). The one write is the PATCH of that style, the changed field only.
// No paths GET, no /system/settings/storage-root, no legacy /projects · /list/projects, and no other
// write (other settings / paths PATCH, storage migrate, Git PUT / DELETE / test-connection /
// provision / reconnect / finalize). The answers are returned as sent; the views check their shape.

export const listAllProjects = async () =>
  (await call(() => getRequest<{ projects?: unknown } | null>(`${API}/projects`, { status: 'all' }), 'load_failed'))?.projects

export const getProjectStorageRoot = (id: string) =>
  call(() => getRequest<ProjectStorageRoot>(`${project(id)}/storage-root`), 'load_failed')

export const getProjectGitConfig = (id: string) =>
  call(() => getRequest<ProjectGitConfigView>(`${project(id)}/git/config`), 'load_failed')

export const getProjectCommitMessage = (id: string) =>
  call(() => getRequest<ProjectCommitMessage>(`${project(id)}/settings`), 'load_failed')

export const updateProjectCommitMessage = (id: string, changes: Partial<ProjectCommitMessage>) => {
  const body: Partial<ProjectCommitMessage> = {}
  if (changes.commit_message_mode !== undefined) body.commit_message_mode = changes.commit_message_mode
  if (changes.commit_message_style !== undefined) body.commit_message_style = changes.commit_message_style
  return call(() => patchRequest<ProjectCommitMessage>(`${project(id)}/settings`, body), 'save_failed')
}

// ── System › "보안" (mockup 14) ───────────────────────────────────────────────────

export const getSecurity = () => call(() => getRequest<SecurityResponse>(`${API}/system/security`), 'load_failed')

export const saveSecurity = (patch: Partial<SecurityPolicy>) =>
  call(() => putRequest<SecurityResponse>(`${API}/system/security`, patch), 'save_failed')

// ── System › Environment variables · PATH ───────────────────────────────
// The common contract of cards 1~5: /env-vars, /system-paths and /commands (administrators only).
// Bodies are built field by field; a PUT /env-vars without `value` keeps the stored (secret) value.

const envVar = (id: string) => `${API}/env-vars/${encodeURIComponent(id)}`
const systemPath = (id: string) => `${API}/system-paths/${encodeURIComponent(id)}`
const command = (id: string) => `${API}/commands/${encodeURIComponent(id)}`

export const listEnvVars = () => call(() => getRequest<EnvVarsResponse>(`${API}/env-vars`), 'load_failed')

export const getEnvVarValue = async (id: string) =>
  (await call(() => getRequest<{ value: string | null }>(`${envVar(id)}/value`), 'load_failed')).value

export const createEnvVar = (input: EnvVarCreate) =>
  call(() => postRequest<EnvVar>(`${API}/env-vars`, { name: input.name, value: input.value, is_secret: input.is_secret }), 'save_failed')

export const updateEnvVar = (id: string, changes: EnvVarChanges) => {
  const body: EnvVarChanges = {}
  if (changes.name !== undefined) body.name = changes.name
  if (changes.value !== undefined) body.value = changes.value
  if (changes.is_secret !== undefined) body.is_secret = changes.is_secret
  return call(() => putRequest<EnvVar>(envVar(id), body), 'save_failed')
}

export const deleteEnvVar = (id: string) => call(() => deleteRequest<unknown>(envVar(id)), 'action_failed')

export const listSystemPaths = () => call(() => getRequest<SystemPathsResponse>(`${API}/system-paths`), 'load_failed')

export const addSystemPath = (dir: string) =>
  call(() => postRequest<SystemPath>(`${API}/system-paths`, { dir }), 'save_failed')

/** Every path_id in the new order; answers the reordered list. */
export const reorderSystemPaths = async (pathIds: string[]) =>
  (await call(() => putRequest<{ paths: SystemPath[] }>(`${API}/system-paths/order`, { path_ids: pathIds }), 'save_failed')).paths

export const deleteSystemPath = (id: string) => call(() => deleteRequest<unknown>(systemPath(id)), 'action_failed')

export const listCommands = async () =>
  (await call(() => getRequest<{ commands?: RegisteredCommand[] }>(`${API}/commands`), 'load_failed')).commands ?? []

export const createCommand = (name: string, template: string) =>
  call(() => postRequest<RegisteredCommand>(`${API}/commands`, { name, template }), 'save_failed')

export const updateCommand = (id: string, changes: RegisteredCommandChanges) => {
  const body: RegisteredCommandChanges = {}
  if (changes.name !== undefined) body.name = changes.name
  if (changes.template !== undefined) body.template = changes.template
  return call(() => putRequest<RegisteredCommand>(command(id), body), 'save_failed')
}

export const deleteCommand = (id: string) => call(() => deleteRequest<unknown>(command(id)), 'action_failed')
