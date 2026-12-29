// Environment Settings (Preferences) domain types — mirrors the server's
// /api/v1/workspaces and /api/v1/system/{users,security} payloads.

import type { CapabilityBlock, MyProject, MyTeam } from '@/core/auth/currentUser'

export type WorkspaceRole = 'owner' | 'admin' | 'member'
export type ProjectAccess = 'admin' | 'dev' | 'review' | 'none'
export type UserState = 'active' | 'invited' | 'disabled'
export type WorkspaceStatus = 'active' | 'disabled'
export type AiMode = 'all' | 'allow'
export type ProjectCreatePolicy = 'owner' | 'owner_admin' | 'all'
export type ResourceType = 'provider' | 'agent'

export interface WorkspaceOwner {
  user_id: string
  username: string
  email: string | null
}

export interface WorkspaceSummary {
  workspace_id: string
  name: string
  status: WorkspaceStatus
  is_default: boolean
  member_count: number
  project_count: number
  /**
   * What keeps the workspace from being deleted, counted as the server's delete does: projects, direct
   * members other than the owner, teams added to it. Missing on a server that predates it.
   */
  delete_blockers?: { projects: number; members: number; teams: number }
  ai_policy_mode: 'off' | 'allowlist'
  owner: WorkspaceOwner | null
  my_role: WorkspaceRole | null
  can_manage: boolean
  can_admin: boolean
  /** Whether this user may hand over the Owner (absent from an older server). */
  can_transfer_owner?: boolean
  /** The server's own per-action answer for this workspace (current servers). */
  capabilities?: CapabilityBlock
}

export interface WorkspaceListResponse {
  workspaces: WorkspaceSummary[]
  can_create: boolean
}

export interface WorkspaceMember {
  user_id: string
  username: string
  email: string | null
  role: WorkspaceRole
  state: UserState
  is_system_admin: boolean
  last_login_at: string | null
  joined_at: string | null
  project_count: number
  /** the role of the direct row; null = in only through teams (absent from an older server). */
  direct_role?: WorkspaceRole | null
  /** How the person is in the workspace: directly and / or through the teams added to it. */
  sources?: WorkspaceMemberSource[]
}

export interface WorkspaceProject {
  project_id: string
  project_name: string
  is_active: boolean
}

export interface AccessException {
  project_id: string
  user_id: string
  access: ProjectAccess
}

export interface AllowEntry {
  resource_type: ResourceType
  resource_id: string
  name: string
  available: boolean
  status: string
  source: string
}

export interface WorkspacePolicy {
  ai_mode: AiMode
  allowlist: AllowEntry[]
  project_create: ProjectCreatePolicy
}

export interface WorkspaceDetail extends WorkspaceSummary {
  members: WorkspaceMember[]
  projects: WorkspaceProject[]
  active_project_count: number
  access: {
    defaults: Record<WorkspaceRole, ProjectAccess>
    exceptions: AccessException[]
  }
  policy: WorkspacePolicy
}

export interface MemberCandidate {
  user_id: string
  username: string
  email: string | null
  state: UserState
}

export interface PolicyResource {
  resource_type: ResourceType
  resource_id: string
  name: string
  enabled: boolean
}

export interface SystemUserWorkspace {
  workspace_id: string
  name: string
  role: WorkspaceRole
}

/** how the person signs in — a FlowGate password ('local') or an OS account ('os'). */
export type AuthSource = 'local' | 'os'

export interface SystemUser {
  user_id: string
  username: string
  email: string | null
  is_admin: boolean
  state: UserState
  tfa_enabled: boolean
  workspaces: SystemUserWorkspace[]
  last_login_at: string | null
  created_at: string | null
  /** Absent from an older server: read as 'local'. */
  auth_source?: AuthSource
}

/** GET /system/users/{id}: the row plus the teams the person is in and the final role on each project. */
export interface SystemUserDetail extends SystemUser {
  teams: MyTeam[]
  projects: MyProject[]
}

export interface SystemUsersSummary {
  total: number
  active: number
  invited: number
  disabled: number
  admins: number
  tfa_missing: number
  tfa_enabled: number
  no_workspace: number
}

export interface SystemUsersResponse {
  users: SystemUser[]
  summary: SystemUsersSummary
  workspaces: { workspace_id: string; name: string }[]
}

/** POST /system/users. the screen no longer picks a workspace, so the
 *  body carries no workspace_id at all (not even an empty one); the server's field stays. */
export interface CreateUserInput {
  name: string
  email: string
  start: 'invite' | 'password'
  is_admin: boolean
  /** 'os' creates an OS user — no invitation, no temporary password. Default 'local'. */
  auth_source?: AuthSource
  /** The OS account name (DOMAIN\user or user) of an OS user; the server normalises it. */
  username?: string
}

/** A one-time credential the administrator hands over: an invitation link or a temporary
 *  password. The server never sends mail (no transport is configured). */
export interface UserCredentialResult {
  user: SystemUser
  invite_path?: string
  invite_expires_at?: string
  temp_password?: string
}

export type TfaScope = 'off' | 'admin' | 'all'
export type IdleTimeout = '30m' | '2h' | '8h' | '7d'

export interface SecurityPolicy {
  tfa_scope: TfaScope
  tfa_grace_days: 0 | 7 | 14 | 30
  recovery_codes: boolean
  password_min_length: 8 | 10 | 12
  lock_attempts: 3 | 5 | 10
  lock_minutes: 5 | 15 | 60
  idle_timeout: IdleTimeout
  logout_on_tighten: boolean
  tfa_policy_changed_at?: string | null
}

export interface SecurityPerson {
  user_id: string
  username: string
  is_admin: boolean
  tfa_enabled: boolean
  state: UserState
}

export interface SecurityResponse {
  policy: SecurityPolicy
  people: SecurityPerson[]
  signed_out?: number
}

// ── System › General ─────────────────────────────

/** GET /system/storage-root (storage/paths.describe_storage_root). Read only here. */
export interface SystemStorageRoot {
  project_id: string | null
  /** The stored system_settings.storage_root; null when unset. */
  configured_value: string | null
  project_override: string | null
  effective_value: string
  effective_source: 'env' | 'project_override' | 'system_setting' | 'default'
  env_override: boolean
}

/** One row of GET /system/settings `settings` and PATCH `updated`. */
export interface SystemSettingRow {
  setting_key: string
  setting_value: string | null
  value_type: string
}

export type ScratchUnit = 'minute' | 'hour' | 'day'

/** How a test evidence image is stored (system setting test_image_format). */
export type TestImageFormat = 'png256_webp' | 'webp' | 'png256' | 'original'

// ── System › System Agent ─────────────────────

export type AgentLocation = 'local' | 'remote'
export type AgentCapability = 'ai_cli' | 'ai_api' | 'storage'
export type AgentCapabilities = Record<AgentCapability, boolean>

/** One Agent of GET /system/agents (services/agent_registry.detail); also the answer of POST, PATCH
 *  and credential/revoke. Holds no secret: the enrollment token is only in AgentEnrollment. */
export interface SystemAgent {
  scope?: 'system' | 'personal'
  owner_user_id?: string | null
  agent_id: string
  name: string
  enabled: boolean
  location: AgentLocation
  /** 'agent_pull' for remote, null for local. */
  connection_mode: 'agent_pull' | null
  local_executable_path: string | null
  /** the directory sent to this Agent's Jobs; `${AGENT_JOB_ID}` is replaced by the Job id. null = not set. */
  remote_workdir?: string | null
  /** the Agent deletes finished Job folders after the retention time (default ON). */
  workspace_cleanup_enabled?: boolean
  /** whole hours 1..720 (default 24), kept while cleanup is OFF. */
  workspace_cleanup_retention_hours?: number
  max_concurrent_jobs?: number
  running_jobs?: number
  queued_jobs?: number
  configured_capabilities: AgentCapabilities
  /** null until the Agent reported (heartbeat); local never reports. */
  reported_capabilities: Record<AgentCapability, boolean | null>
  effective_capabilities: AgentCapabilities
  registration_status: 'registered' | 'revoked' | 'unregistered'
  credential_status: 'active' | 'revoked' | 'none'
  has_registration_history: boolean
  enrollment_status: 'pending' | 'none'
  enrollment_expires_at: string | null
  online_status: 'online' | 'offline' | 'not_applicable'
  last_seen_at: string | null
  agent_version: string | null
  protocol_version: number | null
  protocol_compatibility: 'unknown' | 'compatible' | 'incompatible'
  last_rejected_protocol_version: number | null
  last_protocol_rejection_at: string | null
  os: string | null
  architecture: string | null
}

/** POST /system/agents: every field (the route has no defaults). */
export interface SystemAgentCreate {
  name: string
  remote_workdir?: string | null
  workspace_cleanup_enabled?: boolean
  workspace_cleanup_retention_hours?: number
  max_concurrent_jobs?: number
}

/** PATCH /system/agents/{aid}: only the changed fields; location / connection_mode are never sent. */
export type SystemAgentChanges = Partial<Pick<SystemAgent, 'name' | 'enabled' | 'local_executable_path' | 'remote_workdir'
  | 'workspace_cleanup_enabled' | 'workspace_cleanup_retention_hours' | 'max_concurrent_jobs' | 'configured_capabilities'>>

/** POST /system/agents/{aid}/enrollments (201): the token exists only in this answer. */
export interface AgentEnrollment {
  agent_id: string
  enrollment_token: string
  expires_at: string
}

// ── Project lookup · System › All Projects ─────

/** One module of a project row (GET /projects attaches `name` and `title`). */
export interface ProjectModuleRef {
  name: string
  title: string
}

/** One row of GET /projects?status=all, read as the server sends it. `is_active` is the stored
 *  archive flag (1/0 from the database, a boolean from some stores) — not "the current project". */
export interface ProjectRow {
  project_id: string
  project_name: string
  description: string | null
  is_active: boolean
  modules: ProjectModuleRef[]
}

/** GET /projects/{project_id}/storage-root (storage/paths.describe_storage_root). Read only here.
 *  A different contract from GET /system/settings/storage-root, which this screen never calls. */
export interface ProjectStorageRoot {
  project_id: string
  /** The stored system_settings.storage_root; null when unset. */
  configured_value: string | null
  /** The stored project storage_root_override; null when unset. */
  project_override: string | null
  effective_value: string
  effective_source: 'env' | 'project_override' | 'system_setting' | 'default'
  env_override: boolean
}

/** `config` of GET /projects/{project_id}/git/config (services/git/config._config_view): the secret
 *  is only reported as registered or not (and masked); this screen shows only whether it is. */
export interface ProjectGitConfig {
  repo_url: string
  provider: string
  enabled: boolean
  base_branch: string
  default_finalize_action: string
  author_name: string | null
  author_email: string | null
  has_secret: boolean
}

/** GET /projects/{project_id}/git/config. `configured: false` with `config: null` is Not configured, not an error. */
export type ProjectGitConfigView =
  | { configured: true; config: ProjectGitConfig }
  | { configured: false; config: null }

/** 'default' = `type(scope): summary`, 'custom' = in the style the project wrote. */
export type CommitMessageMode = 'default' | 'custom'

/** The two fields of GET / PATCH /projects/{project_id}/settings the Git section uses. The style stays while the default is chosen. */
export interface ProjectCommitMessage {
  commit_message_mode: CommitMessageMode
  commit_message_style: string
}

// ── teams, project members and the change protocol ─────────────

/** The four fixed project roles (the server stores nothing else). */
export type ProjectRoleId = 'role_admin' | 'role_developer' | 'role_reviewer' | 'role_viewer'
export const PROJECT_ROLE_IDS: readonly ProjectRoleId[] = ['role_admin', 'role_developer', 'role_reviewer', 'role_viewer']

/** A workspace a team was added to, and the role the team holds there (read only on the team screen). */
export interface TeamWorkspace {
  workspace_id: string
  name: string
  status: 'active' | 'disabled' | string
  role: 'admin' | 'member' | string
}

/** A team belongs to no workspace (GET /teams): the list row also carries `member_count` and `workspaces`. */
export interface Team {
  team_id: string
  name: string
  is_active: boolean | number
  created_at?: string | null
  updated_at?: string | null
  member_count?: number
  workspaces?: TeamWorkspace[]
}

export interface TeamMember {
  user_id: string
  username: string
  email: string | null
  state: UserState
  added_at?: string | null
}

/** GET /teams → the teams and whether the caller may change them (system administrators only). */
export interface TeamListResponse {
  teams: Team[]
  can_manage: boolean
}

/** GET /teams/{team}: `workspaces` are the workspaces the team was added to, `project_roles` the roles it holds. */
export interface TeamDetail extends Team {
  created_by?: string | null
  members: TeamMember[]
  workspaces: TeamWorkspace[]
  project_roles: { project_id: string; project_name?: string | null; workspace_id?: string | null; role_id: string }[]
  can_manage: boolean
}

/** One person whose role on one project would change (preview of any access change). */
export interface ChangeImpactRow {
  user_id: string
  project_id: string
  before: string | null
  after: string | null
  gained: string[]
  lost: string[]
}

/** `?preview=true`: nothing is written; `revision` is what the apply call must send back. */
export interface ChangePreview {
  revision: number
  impact: ChangeImpactRow[]
}

/** `?revision=N`: applied; `result` is the changed object (null for a revoke). */
export interface ChangeApplied<T = unknown> {
  revision: number
  result: T
}

export type ChangeAnswer<T = unknown> = ChangePreview | ChangeApplied<T>
export type ChangeMode = { preview: true } | { revision: number }
/** One access change, sent as a preview first and then applied with the revision the preview gave. */
export type ChangeRequest<T = unknown> = (mode: ChangeMode) => Promise<ChangeAnswer<T>>

export interface ProjectDirectMember {
  user_id: string
  project_id: string
  role_id: string
  granted_at?: string | null
  granted_by?: string | null
  username: string
  email: string | null
  role_name?: string
  /** The account is enabled (users.is_active); absent from an older server. */
  is_active?: boolean | number
}

export interface ProjectMemberCandidates {
  users: { user_id: string; username: string; role: string }[]
  teams: { team_id: string; name: string }[]
}

export interface ProjectTeamRole {
  team_id: string
  name: string
  is_active: boolean | number
  role_id: string
}

// ── teams added to a workspace (/workspaces/{id}/teams, /teams) ──────────

/** A team's role in a workspace; a team is never Owner. */
export type WorkspaceTeamRole = Exclude<WorkspaceRole, 'owner'>

/** One way a person is in the workspace (`members[].sources` of GET /workspaces/{id}). */
export interface WorkspaceMemberSource {
  kind: 'direct' | 'team'
  role: WorkspaceRole
  team_id?: string
  name?: string
}

export interface WorkspaceTeamMember {
  user_id: string
  username: string
  email: string | null
  state: UserState
  added_at?: string | null
}

/** GET /workspaces/{id}/teams: a team added to the workspace with its role and people. */
export interface WorkspaceTeam {
  team_id: string
  name: string
  is_active: boolean | number
  role: WorkspaceTeamRole
  added_at?: string | null
  member_count: number
  members: WorkspaceTeamMember[]
}

/** PUT / DELETE /workspaces/{id}/teams/{team}: `role` is null once the team was taken out. */
export interface WorkspaceTeamLink {
  workspace_id: string
  team_id: string
  role: WorkspaceTeamRole | null
}

/** GET /teams: every team (outside the workspaces) with the workspaces it was added to. */
export interface TeamCatalogEntry {
  team_id: string
  name: string
  is_active: boolean | number
  member_count: number
  workspaces: { workspace_id: string; name: string; status: WorkspaceStatus; role: WorkspaceTeamRole }[]
}

/** GET /teams/{team}: the team with its people (only the fields this screen reads). */
export interface TeamCatalogDetail {
  team_id: string
  name: string
  is_active: boolean | number
  members: WorkspaceTeamMember[]
}

// ── System › Environment variables · PATH ──

/** A row of GET /env-vars. `value` is always null for a secret row (read it with GET /env-vars/{id}/value). */
export interface EnvVar {
  var_id: string
  name: string
  value: string | null
  is_secret: boolean
  created_at: string
  updated_at: string
}

/** GET /env-vars: the registered rows and the names FlowGate fills in by itself. */
export interface EnvVarsResponse {
  env_vars: EnvVar[]
  builtin: string[]
}

export interface EnvVarCreate {
  name: string
  value: string
  is_secret: boolean
}

/** PUT /env-vars/{id}: a missing `value` keeps the stored value. */
export interface EnvVarChanges {
  name?: string
  value?: string
  is_secret?: boolean
}

/** A row of GET /system-paths (position ascending). `exists`: the folder is present on the server. */
export interface SystemPath {
  path_id: string
  dir: string
  position: number
  exists: boolean
}

/** GET /system-paths: the registered folders and the server process PATH that follows them. */
export interface SystemPathsResponse {
  paths: SystemPath[]
  server_path: string[]
}

/** A row of GET /commands. */
export interface RegisteredCommand {
  command_id: string
  name: string
  template: string
  created_at: string
  updated_at: string
}

export interface RegisteredCommandChanges {
  name?: string
  template?: string
}
