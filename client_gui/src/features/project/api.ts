// Project API adapter. Reuses the existing `@shared/api` transport
// (same helper client/src's v0.1 screens already call) instead of a new client — this file
// only adds the request shape + snake_case-to-frontend-model normalization boundary that
// assigns to features/project. the plan the earlier implementation scoped it to three endpoints:
// active project list, create, and identifier suggestion. the earlier change adds the
// read-only project group tree (fetchProjectGroupTree) so the Designer and later v0.2 screens
// share one tree request path instead of each growing one. the earlier change the earlier implementation adds the
// read-only Flow file context the Designer File Explorer needs (project Git status, Flow
// tree, Base-relative changes, one-file diff, AI activity) below. the earlier change widens the
// Git status / AI activity normalization with the fields the Designer Git part reads and adds
// the Base file and merge review file diff reads. the earlier change adds the Base remote state
// (ahead/behind, unpushed) of git/status and the scope floor / line counts / tool artifact count
// of the group change list, and keeps the transport error of the change list and file diff.
// archive/restore/source-path and Git mutation endpoints are still not called here (the Git
// part's own api.ts owns those).
// adds the existing server contracts the Designer context menu runs:
// Group title (PATCH modules), Flow title (PUT groups), Flow dispose (DC), and the Flow worktree's folder / file
// create, download, upload and delete — each with the Flow's group_id, never a Base fallback. No permanent delete,
// document delete or branch delete is called.

import api, {
  downloadBlobRequest,
  extractApiErrorMessage,
  getRequest,
  patchRequest,
  postFormRequest,
  postRequest,
  putRequest,
} from '@shared/api'
import { normalizeApiError } from '@shared/apiErrors'
import { serverDetailOf } from '../../core/i18n/serverDetail'
import { projectCreateConflictOf } from './createConflict'
import type {
  BaseFileDiff,
  CreateFlowInput,
  WorkBaseOptions,
  FlowWorkBase,
  FlowWorkBaseUpdate,
  CreateGroupInput,
  CreateProjectInput,
  CreatedFlow,
  CreatedGroup,
  FlowAiActivity,
  FlowChangeSet,
  FlowFileDiff,
  FlowGitExecution,
  FlowFileNode,
  FlowFileTree,
  GroupScopeFloor,
  GroupTreeNode,
  GroupTreeNodeKind,
  MergeReviewFileDiff,
  Project,
  ProjectGitPendingPlan,
  ProjectGitPendingRow,
  ProjectGitStatus,
  ProjectGitUnpushed,
  ProjectGitUnpushedMerge,
  ProjectModule,
  SourceDownload,
  SourceMutationRefusal,
  SourceUploadResult,
  GroupArchiveResult,
  GroupRenameResult,
} from './types'

// the Project / Group / Flow list and create calls below throw an Error whose
// message is only the server's own diagnostic ('' when it sent none). The screen that shows the
// failure owns the localized general text (gui.project.* / gui.designer.file_menu.* /
// gui.designer.project_explorer.*), so an English transport line or an English default from this
// adapter is never what a ko/ja person reads first.

interface RawProjectModule {
  name: string
  title?: string | null
}

interface RawProject {
  project_id: string
  project_name: string
  description?: string | null
  color?: string | null
  is_active: number | boolean
  created_at?: string | null
  updated_at?: string | null
  modules?: RawProjectModule[] | null
}

interface RawProjectListResponse {
  projects?: RawProject[]
}

// Every current backend/v0.1 list response filters this row out — it is a
// bookkeeping project, not a real one a user can select.
const SYSTEM_PROJECT_ID = '__SYSTEM__'

function toProjectModule(raw: RawProjectModule): ProjectModule {
  return { name: raw.name, title: raw.title || raw.name }
}

function toProject(raw: RawProject): Project {
  return {
    id: raw.project_id,
    name: raw.project_name,
    description: raw.description ?? '',
    color: raw.color ?? null,
    isActive: raw.is_active === 1 || raw.is_active === true,
    createdAt: raw.created_at ?? null,
    updatedAt: raw.updated_at ?? null,
    modules: Array.isArray(raw.modules) ? raw.modules.map(toProjectModule) : [],
  }
}

/** GET /api/v1/projects?status=active, normalized and with the system row dropped. */
export async function fetchActiveProjects(): Promise<Project[]> {
  try {
    const response = await getRequest<RawProjectListResponse | RawProject[]>(
      '/api/v1/projects',
      { status: 'active' },
    )
    const raw = Array.isArray(response.data) ? response.data : response.data?.projects ?? []
    return raw.filter((p) => p.project_id !== SYSTEM_PROJECT_ID).map(toProject)
  } catch (error) {
    throw new Error(serverDetailOf(error))
  }
}

/**
 * POST /api/v1/projects with exactly the fields the backend reads (project_name/
 * project_id/description/color) — the v0.1 create form's unconnected decorative fields
 * (structure/storage type/custom path/members) are not part of this input type at all
 *.
 */
export async function createProject(input: CreateProjectInput): Promise<Project> {
  try {
    const response = await postRequest<RawProject>('/api/v1/projects', {
      project_name: input.name,
      project_id: input.id,
      description: input.description ?? null,
      color: input.color ?? null,
    })
    return toProject(response.data)
  } catch (error) {
    throw projectCreateConflictOf(error) ?? new Error(serverDetailOf(error))
  }
}

/** POST /api/v1/slug/romanize — the existing project-id suggestion endpoint. */
export async function suggestProjectSlug(text: string): Promise<string | null> {
  const trimmed = text.trim()
  if (!trimmed) return null
  try {
    const response = await postRequest<{ suggested?: string | null }>(
      '/api/v1/slug/romanize',
      { text: trimmed },
    )
    return response.data?.suggested || null
  } catch (error) {
    throw new Error(extractApiErrorMessage(error, 'Failed to suggest a project id.'))
  }
}

// ── Group tree ───────────────────────────────────────────────────
interface RawGroupTreeNode {
  archived_at?: string | null
  flow_total?: number | null
  /** flowgate.v02test.0077: a group (Flow) node's display number (`"F77"`), made by the server from the group id. */
  flow_label?: string | null
  id: string
  parent_id: string | null
  node_type: string
  label?: string | null
  title?: string | null
  number?: string | null
}

interface RawGroupTreeResponse {
  data?: { nodes?: RawGroupTreeNode[] | null } | null
}

const GROUP_TREE_NODE_KINDS: readonly GroupTreeNodeKind[] = [
  'project',
  'module',
  'group',
  'subgroup',
  'orphan',
  'document',
]

function toGroupTreeNode(raw: RawGroupTreeNode): GroupTreeNode | null {
  const kind = GROUP_TREE_NODE_KINDS.find((k) => k === raw.node_type)
  // A node kind this client does not know is skipped rather than guessed into a level.
  if (!kind || !raw.id) return null
  return {
    id: raw.id,
    parentId: raw.parent_id ?? null,
    kind,
    ...('archived_at' in raw ? { archivedAt: raw.archived_at ?? null } : {}),
    ...(typeof raw.flow_total === 'number' ? { flowTotal: raw.flow_total } : {}),
    ...(raw.flow_label ? { flowLabel: raw.flow_label } : {}),
    label: raw.label || raw.id,
    title: raw.title || null,
    number: raw.number ?? null,
  }
}

/**
 * GET /api/v1/projects/{id}/groups/tree — the same flat tree the v0.1 Dashboard explorer
 * reads (server `tree_routes.get_groups_tree`). `include_terminal=false` is the pruned
 * variant (final-approved/discarded groups dropped); `force=true` asks the server for a read
 * that does not join an older in-flight one. `branch` is not sent: the server ignores it.
 */
export async function fetchProjectGroupTree(
  projectId: string,
  options: { includeTerminal: boolean; includeArchived?: boolean; force: boolean },
): Promise<GroupTreeNode[]> {
  try {
    const response = await getRequest<RawGroupTreeResponse>(
      `/api/v1/projects/${encodeURIComponent(projectId)}/groups/tree`,
      {
        include_terminal: options.includeTerminal ? 'true' : 'false',
        include_archived: options.includeArchived ? 'true' : 'false',
        force: options.force ? 'true' : 'false',
      },
    )
    const raw = response.data?.data?.nodes ?? []
    return raw.map(toGroupTreeNode).filter((n): n is GroupTreeNode => n !== null)
  } catch (error) {
    // the HTTP status and a network failure stay on the error (`status` / `network`, the
    // transport error as `cause`), so the Designer's F5 restore tells a refused Project (403 / 404) apart from a
    // passing failure. The message is unchanged.
    const { status, network } = normalizeApiError(error)
    throw Object.assign(new Error(serverDetailOf(error)), { status, network, cause: error })
  }
}

// ── Flow file context ─────────────────────────────────────────
// Same server contracts the v0.1 Dashboard explorer reads (git/status, group tree,
// group changes/diff, ai-invoke/active); only the transport shapes and normalization live
// here. In-flight GET coalescing comes from `@shared/api` getRequest itself.

interface RawGitSlot {
  group_id: string
  branch?: string | null
  status?: string | null
  writable?: boolean
}

interface RawGitPendingRow {
  group_id: string
  status?: string | null
  merge_id?: number | null
  ac_doc_id?: string | null
  review_state?: string | null
  final_approval_bound?: boolean | null
  // S1 working names; absent on a server without S1.
  planned_action?: string | null
  planned_target_branch?: string | null
}

interface RawGitStatus {
  enabled?: boolean
  // The server fills an unset Base with its legacy main branch; base_branch_configured says
  // whether base_branch is the stored Project Base or that fallback.
  base_branch?: string | null
  base_branch_configured?: boolean | null
  slots?: RawGitSlot[] | null
  pending?: RawGitPendingRow[] | null
  base_dirty?: {
    files?: string[] | null
    merge_in_progress?: unknown
    ai_run?: unknown
  } | null
  base_untracked?: {
    files?: string[] | null
    truncated?: boolean | null
    // S2 working name; absent on a server without S2.
    total?: number | null
  } | null
  // Base against its remote (local refs only).
  ahead_count?: number | null
  behind_count?: number | null
  unpushed?: RawGitUnpushed | null
}

interface RawGitUnpushed {
  count?: number | null
  commit_count?: number | null
  measured?: boolean | null
  remote_branch_missing?: boolean | null
  local_commit_count?: number | null
  merges?: Array<RawGitUnpushedMerge | null> | null
}

interface RawGitUnpushedMerge {
  merge_commit?: string | null
  group_id?: string | null
  subject?: string | null
  merged_at?: string | null
  can_unmerge?: boolean | null
  blocked_reason?: string | null
}

interface RawFileNode {
  id: string
  parent_id: string | null
  type: 'folder' | 'file'
  name: string
  label?: string | null
  path: string
  permissions?: string[] | null
}

interface RawFileTree {
  branch: string
  commit?: string | null
  nodes?: RawFileNode[] | null
}

interface RawChangeSet {
  group_id: string
  branch: string
  commit?: string | null
  base_branch?: string | null
  changes?: { path: string; status: string; insertions?: number | null; deletions?: number | null }[] | null
  // the scope floor and the tool artifacts left out of the list.
  work_base_ref?: string | null
  scope_base_sha?: string | null
  work_base_sha?: string | null
  work_base_sync_sha?: string | null
  work_base_state?: string | null
  tool_artifacts?: string[] | null
}

interface RawFileDiff {
  group_id: string
  branch: string
  commit?: string | null
  base_branch?: string | null
  merge_base?: string | null
  path: string
  status: 'M' | 'A' | 'D'
  old: FlowFileDiff['old']
  new: FlowFileDiff['new']
}

const projectGitPath = (projectId: string) => `/api/v1/projects/${encodeURIComponent(projectId)}/git`
const groupGitPath = (projectId: string, groupId: string) =>
  `${projectGitPath(projectId)}/groups/${encodeURIComponent(groupId)}`

const toSlashes = (path: string) => path.replace(/\\/g, '/')

// A branch name the server reported, trimmed; blank/missing is "unknown" (null). There is
// deliberately no default branch here — callers must treat null as unresolved.
function branchOrNull(value: string | null | undefined): string | null {
  const trimmed = typeof value === 'string' ? value.trim() : ''
  return trimmed || null
}

// S1 is detected by the field being there at all, not by its value (0033-D §3.4).
function toPendingPlan(raw: RawGitPendingRow): ProjectGitPendingPlan | null {
  if (!('planned_action' in raw) && !('planned_target_branch' in raw)) return null
  return {
    action: branchOrNull(raw.planned_action),
    targetBranch: branchOrNull(raw.planned_target_branch),
  }
}

function toPendingRow(raw: RawGitPendingRow): ProjectGitPendingRow {
  return {
    groupId: raw.group_id,
    status: raw.status ?? '',
    mergeId: typeof raw.merge_id === 'number' ? raw.merge_id : null,
    acDocId: raw.ac_doc_id || null,
    reviewState: raw.review_state || null,
    finalApprovalBound: raw.final_approval_bound === true,
    plan: toPendingPlan(raw),
  }
}

const pathList = (files: string[] | null | undefined) =>
  (files ?? []).filter((f) => typeof f === 'string' && f).map(toSlashes)

const countOrNull = (value: unknown): number | null =>
  typeof value === 'number' && Number.isFinite(value) ? value : null

// an unmeasured Base keeps its counts null, never 0.
function toUnpushed(raw: RawGitUnpushed | null | undefined): ProjectGitUnpushed | null {
  if (!raw || typeof raw !== 'object') return null
  const measured = raw.measured === true
  return {
    count: measured ? countOrNull(raw.count) : null,
    commitCount: measured ? countOrNull(raw.commit_count) : null,
    measured,
    remoteBranchMissing: typeof raw.remote_branch_missing === 'boolean' ? raw.remote_branch_missing : null,
    localCommitCount: countOrNull(raw.local_commit_count),
    merges: (raw.merges ?? [])
      .filter((m): m is RawGitUnpushedMerge => !!m && !!branchOrNull(m.merge_commit))
      .map(
        (m): ProjectGitUnpushedMerge => ({
          mergeCommit: branchOrNull(m.merge_commit) as string,
          groupId: branchOrNull(m.group_id),
          subject: typeof m.subject === 'string' ? m.subject : null,
          mergedAt: branchOrNull(m.merged_at),
          canUnmerge: m.can_unmerge === true,
          blockedReason: branchOrNull(m.blocked_reason),
        }),
      ),
  }
}

function toGitStatus(raw: RawGitStatus): ProjectGitStatus {
  const untracked = raw.base_untracked ?? {}
  return {
    enabled: raw.enabled === true,
    // Only a Base the server confirms as configured counts. Its main-branch fallback for an
    // unset Base — or a server too old to say — is unresolved, never a comparison base.
    baseBranch: raw.base_branch_configured === true ? branchOrNull(raw.base_branch) : null,
    slots: (raw.slots ?? []).map((slot) => ({
      groupId: slot.group_id,
      branch: slot.branch ?? null,
      status: slot.status ?? '',
      writable: slot.writable === true,
    })),
    pending: (raw.pending ?? []).filter((row) => row && row.group_id).map(toPendingRow),
    baseDirty: {
      files: pathList(raw.base_dirty?.files),
      mergeInProgress: !!raw.base_dirty?.merge_in_progress,
      aiRun: !!raw.base_dirty?.ai_run,
    },
    baseUntracked: {
      files: pathList(untracked.files),
      truncated: untracked.truncated === true,
      total: typeof untracked.total === 'number' && Number.isFinite(untracked.total) ? untracked.total : null,
    },
    // only what the server sends; an absent field stays out of the model.
    ...('ahead_count' in raw ? { aheadCount: countOrNull(raw.ahead_count) } : {}),
    ...('behind_count' in raw ? { behindCount: countOrNull(raw.behind_count) } : {}),
    ...('unpushed' in raw ? { unpushed: toUnpushed(raw.unpushed) } : {}),
  }
}

const FLOOR_FIELDS = ['work_base_ref', 'scope_base_sha', 'work_base_sha', 'work_base_sync_sha', 'work_base_state'] as const

// the group scope floor of a /changes answer; undefined when the server
// sends none of its fields (a server before the floor).
function toScopeFloor(raw: RawChangeSet): GroupScopeFloor | undefined {
  if (!FLOOR_FIELDS.some((key) => key in raw)) return undefined
  return {
    workBaseRef: branchOrNull(raw.work_base_ref),
    scopeBaseSha: branchOrNull(raw.scope_base_sha),
    workBaseSha: branchOrNull(raw.work_base_sha),
    workBaseSyncSha: branchOrNull(raw.work_base_sync_sha),
    workBaseState: branchOrNull(raw.work_base_state),
  }
}

// Keeps the transport error on the thrown one, so a consumer that has to tell a 403/404 or
// a network failure apart (the Designer Git part, 0033-D §4.5) can read the server code.
function loadError(error: unknown, fallback: string): Error {
  const wrapped = new Error(extractApiErrorMessage(error, fallback)) as Error & { cause?: unknown }
  wrapped.cause = error
  return wrapped
}

function toFileNode(raw: RawFileNode): FlowFileNode {
  return {
    id: raw.id,
    parentId: raw.parent_id ?? null,
    type: raw.type,
    name: raw.name,
    label: raw.label || raw.name,
    path: toSlashes(raw.path),
    permissions: raw.permissions ?? [],
  }
}

/** GET /api/v1/projects/{pid}/git/status — null when the server has no status for it. */
export async function fetchProjectGitStatus(projectId: string): Promise<ProjectGitStatus | null> {
  try {
    const response = await getRequest<{ status?: RawGitStatus | null }>(`${projectGitPath(projectId)}/status`)
    const raw = response.data?.status
    return raw ? toGitStatus(raw) : null
  } catch (error) {
    throw loadError(error, 'Failed to load the project Git status.')
  }
}

/**
 * GET /api/v1/projects/{pid}/git/groups/{gid}/tree — the Flow worktree tree, read from Git
 * objects plus untracked entries (no checkout switch). One retry, like the v0.1 explorer's
 * tree read, because a worktree mid-write can fail a single read. Only readable nodes are
 * returned.
 */
export async function fetchFlowFileTree(projectId: string, groupId: string): Promise<FlowFileTree> {
  const path = `${groupGitPath(projectId, groupId)}/tree`
  try {
    let response
    try {
      response = await getRequest<{ data: RawFileTree }>(path)
    } catch {
      response = await getRequest<{ data: RawFileTree }>(path)
    }
    const data = response.data.data
    return {
      branch: data.branch,
      commit: data.commit ?? null,
      nodes: (data.nodes ?? []).filter((n) => (n.permissions ?? []).includes('read')).map(toFileNode),
    }
  } catch (error) {
    throw new Error(extractApiErrorMessage(error, 'Failed to load the Flow file tree.'))
  }
}

/**
 * HEAD /api/v1/projects/{pid}/files/src-content?group_id= — the size in bytes of one file of the Flow
 * worktree, from the Content-Length the server sets without reading the file. Lets a caller refuse a
 * file too large to show before its body is requested. null when the answer carries no usable size.
 */
export async function fetchSourceFileSize(projectId: string, groupId: string, path: string): Promise<number | null> {
  try {
    const response = await api.head(`/api/v1/projects/${encodeURIComponent(projectId)}/files/src-content`, {
      params: { path, group_id: groupId },
    })
    const header = String(response.headers?.['content-length'] ?? '').trim()
    const size = header === '' ? Number.NaN : Number(header)
    return Number.isFinite(size) && size >= 0 ? size : null
  } catch (error) {
    throw loadError(error, 'Failed to read the file.')
  }
}

/** GET /api/v1/projects/{pid}/files/src-content?group_id= — one file of the Flow worktree as UTF-8 text. */
export async function fetchSourceFileText(projectId: string, groupId: string, path: string): Promise<string> {
  try {
    const response = await getRequest<string>(
      `/api/v1/projects/${encodeURIComponent(projectId)}/files/src-content`,
      { path, group_id: groupId },
      { responseType: 'text', transformResponse: (data: unknown) => data },
    )
    return typeof response.data === 'string' ? response.data : String(response.data ?? '')
  } catch (error) {
    throw loadError(error, 'Failed to read the file.')
  }
}

/**
 * GET /api/v1/projects/{pid}/git/groups/{gid}/changes — committed + worktree + untracked
 * ('?') changes of the Flow since its merge-base. `base` asks the server to compare against
 * that branch instead of the group's own work base (server `base` parameter, the earlier implementation
 * rev2); without it the server answers against the group work base. `baseBranch` in the
 * result is what the server says it actually compared against.
 */
export async function fetchFlowChangeSet(
  projectId: string,
  groupId: string,
  options: { base?: string } = {},
): Promise<FlowChangeSet> {
  try {
    const params = options.base ? { base: options.base } : {}
    const response = await getRequest<{ data: RawChangeSet }>(`${groupGitPath(projectId, groupId)}/changes`, params)
    const data = response.data.data
    const floor = toScopeFloor(data)
    return {
      groupId: data.group_id,
      branch: data.branch,
      commit: data.commit ?? null,
      baseBranch: branchOrNull(data.base_branch),
      changes: (data.changes ?? []).map((c) => ({
        path: toSlashes(c.path),
        status: c.status,
        ...('insertions' in c ? { insertions: countOrNull(c.insertions) } : {}),
        ...('deletions' in c ? { deletions: countOrNull(c.deletions) } : {}),
      })),
      ...(floor ? { floor } : {}),
      // Only the count: the artifact paths are not kept.
      ...(Array.isArray(data.tool_artifacts) ? { toolArtifactCount: data.tool_artifacts.length } : {}),
    }
  } catch (error) {
    // the transport error stays as `cause` (a floor 409, 403, 404 or a
    // network failure must be told apart); the message is unchanged.
    throw loadError(error, 'Failed to load the Flow changes.')
  }
}

/**
 * GET /api/v1/projects/{pid}/git/groups/{gid}/diff — old/new content of one Flow file.
 * Pass the same `base` the change list used so the diff and the list share one merge-base;
 * `ref` pins the read to a tree commit.
 */
export async function fetchFlowFileDiff(
  projectId: string,
  groupId: string,
  path: string,
  options: { base?: string; ref?: string } = {},
): Promise<FlowFileDiff> {
  try {
    const params: Record<string, string> = { path }
    if (options.base) params.base = options.base
    if (options.ref) params.ref = options.ref
    const response = await getRequest<{ data: RawFileDiff }>(`${groupGitPath(projectId, groupId)}/diff`, params)
    const data = response.data.data
    return {
      groupId: data.group_id,
      branch: data.branch,
      commit: data.commit ?? null,
      baseBranch: branchOrNull(data.base_branch),
      mergeBase: data.merge_base ?? null,
      path: toSlashes(data.path),
      status: data.status,
      old: data.old,
      new: data.new,
    }
  } catch (error) {
    // `cause` keeps the transport error (floor 409 / 404 / 403 / network).
    throw loadError(error, 'Failed to load the file diff.')
  }
}

/** GET /api/v1/ai-invoke/active?group_id= — whether an AI run currently owns the group. */
export async function fetchFlowAiActivity(groupId: string, options: { conflictProgress?: boolean } = {}): Promise<FlowAiActivity> {
  try {
    const response = await getRequest<{
      active?: boolean
      status?: string | null
      run_id?: string | null
      action_scope?: string | null
      conflict_progress?: { done?: unknown; total?: unknown } | null
    }>('/api/v1/ai-invoke/active', options.conflictProgress ? { group_id: groupId, conflict_progress: 1 } : { group_id: groupId })
    const data = response.data ?? {}
    const active = data.active === true && data.status !== 'finished'
    const activity: FlowAiActivity = {
      active,
      runId: active ? data.run_id || null : null,
      status: active ? data.status || null : null,
      actionScope: active ? data.action_scope || null : null,
    }
    // flowgate.v02test.0066 (#36-1): only when asked, so every other reader keeps the same answer shape.
    if (options.conflictProgress) {
      const p = data.conflict_progress
      activity.conflictProgress = active && p && typeof p.done === 'number' && typeof p.total === 'number'
        ? { done: p.done, total: p.total } : null
    }
    return activity
  } catch (error) {
    throw loadError(error, 'Failed to load the Flow AI activity.')
  }
}

const GIT_RUN_STEPS: readonly string[] = ['commit', 'update', 'merge', 'push']
const GIT_RUN_STATUSES: readonly string[] = ['running', 'stopped', 'remaining', 'complete']

/** GET /api/v1/groups/{gid}/git/execution — the Flow's latest durable Git run; null = none yet (or not one we read). */
export async function fetchFlowGitExecution(groupId: string): Promise<FlowGitExecution | null> {
  try {
    const response = await getRequest<{ result?: { execution?: Record<string, unknown> | null } }>(
      `/api/v1/groups/${encodeURIComponent(groupId)}/git/execution`,
    )
    const raw = response.data?.result?.execution
    if (!raw || typeof raw.jobId !== 'string' || typeof raw.cursor !== 'number'
      || !GIT_RUN_STATUSES.includes(String(raw.status))
      || !Array.isArray(raw.steps) || !raw.steps.every((step) => GIT_RUN_STEPS.includes(String(step)))) return null
    const skipped = raw.skipped && typeof raw.skipped === 'object' ? (raw.skipped as Record<string, unknown>).update : null
    return {
      jobId: raw.jobId,
      status: raw.status as FlowGitExecution['status'],
      steps: raw.steps as FlowGitExecution['steps'],
      cursor: raw.cursor,
      error: typeof raw.error === 'string' ? raw.error : null,
      skipped: typeof skipped === 'string' ? { update: skipped } : {},
    }
  } catch (error) {
    throw loadError(error, 'Failed to load the Flow Git run.')
  }
}

// ── Base / merge review file diff ─────────────────────────────────

interface RawBaseFileDiff {
  branch?: string | null
  commit?: string | null
  path: string
  status: 'M' | 'A' | 'D'
  old: BaseFileDiff['old']
  new: BaseFileDiff['new']
}

/**
 * GET /api/v1/projects/{pid}/git/diff?path= — HEAD blob vs working tree of one Base
 * checkout file. `status` (A: not in HEAD / D: not on disk / M) is the server's answer; a
 * hidden or vanished path is a 404.
 */
export async function fetchBaseFileDiff(projectId: string, path: string): Promise<BaseFileDiff> {
  try {
    const response = await getRequest<{ data: RawBaseFileDiff }>(`${projectGitPath(projectId)}/diff`, { path })
    const data = response.data.data
    return {
      branch: branchOrNull(data.branch),
      commit: data.commit ?? null,
      path: toSlashes(data.path),
      status: data.status,
      old: data.old,
      new: data.new,
    }
  } catch (error) {
    throw loadError(error, 'Failed to load the file diff.')
  }
}

interface RawReviewFileDiff {
  path: string
  status: 'M' | 'A' | 'D'
  old: MergeReviewFileDiff['old']
  new: MergeReviewFileDiff['new']
}

/**
 * GET /api/v1/groups/{gid}/git/merge/{merge_id}/review-diff?path= — old/new of one file of
 * the frozen review candidate (not the working tree).
 */
export async function fetchMergeReviewFileDiff(
  groupId: string,
  mergeId: number,
  path: string,
): Promise<MergeReviewFileDiff> {
  try {
    const response = await getRequest<{ data: RawReviewFileDiff }>(
      `/api/v1/groups/${encodeURIComponent(groupId)}/git/merge/${encodeURIComponent(String(mergeId))}/review-diff`,
      { path },
    )
    const data = response.data.data
    return { groupId, mergeId, path: toSlashes(data.path), status: data.status, old: data.old, new: data.new }
  } catch (error) {
    throw loadError(error, 'Failed to load the file diff.')
  }
}

// ── Group / Flow creation ──────────────────────────────────────────
// The same two server contracts the v0.1 explorer create modal calls
// (client/src/main/components/CreateEditGroupModal.vue): module create (T505) and group create
// (T191). Only the request shape and the id normalization live here.

interface RawCreatedModule {
  ok?: boolean
  module_id?: string
  name?: string | null
  title?: string | null
}

/**
 * POST /api/v1/projects/{pid}/modules — creates a Group (v0.1 module). The returned id is the
 * group tree node id (`module:<project>:<name>`), the one the Project Explorer shows.
 */
export async function createGroup(projectId: string, input: CreateGroupInput): Promise<CreatedGroup> {
  try {
    const response = await postRequest<RawCreatedModule>(
      `/api/v1/projects/${encodeURIComponent(projectId)}/modules`,
      { name: input.name, title: input.title },
    )
    const name = response.data?.name || input.name
    return { id: `module:${projectId}:${name}`, name, title: response.data?.title || input.title }
  } catch (error) {
    throw new Error(serverDetailOf(error))
  }
}

interface RawCreatedGroup {
  group_id: string
  created_at?: string | null
  work_base_ref?: string | null
  effective_work_base_ref?: string | null
}

/** Uses the shared authenticated transport; store owns deduplication by auth session.
 * Bypass getRequest's path-only dedupe so invalidation/user changes can start a fresh read. */
export async function importRemoteBranch(projectId: string, name: string): Promise<void> {
  try {
    await api.post(`/api/v1/projects/${encodeURIComponent(projectId)}/git/branches/import`, { name })
  } catch (error) { throw workBaseFailure(error) }
}

export async function fetchWorkBaseOptions(projectId: string): Promise<WorkBaseOptions> {
  try {
    const response = await api.get(`/api/v1/projects/${encodeURIComponent(projectId)}/git/work-base-options`)
    const raw = response.data
    if (typeof raw?.git_enabled !== 'boolean' || !Array.isArray(raw.branches)
      || raw.branches.some((branch: any) => typeof branch?.name !== 'string' || !branch.name)) {
      throw new Error('Invalid work-base options response')
    }
    return {
      gitEnabled: raw.git_enabled,
      baseBranch: typeof raw.base_branch === 'string' ? raw.base_branch : null,
      canImport: raw.can_import === true,
      branches: raw.branches.map((branch: any) => ({ name: branch.name, isProjectBase: branch.is_project_base === true, remoteOnly: branch.remote_only === true })),
    }
  } catch (error) {
    throw workBaseFailure(error)
  }
}

/** Keep HTTP status/code even for string 403 responses; each screen owns its localized message. */
function workBaseFailure(error: unknown): Error & { status: number | null; code: string | null } {
  const { status, code } = refusalParts(error)
  return Object.assign(new Error(serverDetailOf(error)), { status, code })
}

/** Always a new GET, independent of shared path-only request coalescing. */
export async function fetchFlowWorkBase(groupId: string): Promise<FlowWorkBase> {
  try {
    const { data: r } = await api.get(`/api/v1/groups/${encodeURIComponent(groupId)}/work-base`)
    if (r?.group_id !== groupId || typeof r.project_id !== 'string'
      || typeof r.git_enabled !== 'boolean' || typeof r.work_base_editable !== 'boolean'
      || typeof r.can_edit !== 'boolean' || !(r.work_base_ref === null || typeof r.work_base_ref === 'string')
      || !(r.effective_work_base_ref === null || typeof r.effective_work_base_ref === 'string')) {
      throw new Error('Invalid work-base response')
    }
    return {
      groupId: r.group_id, projectId: r.project_id, gitEnabled: r.git_enabled,
      workBaseRef: r.work_base_ref, effectiveWorkBaseRef: r.effective_work_base_ref,
      workBaseLocked: r.work_base_locked === true, lockEvidence: r.lock_evidence ?? [],
      workBaseEditable: r.work_base_editable, reason: r.reason ?? null, canEdit: r.can_edit,
    }
  } catch (error) { throw workBaseFailure(error) }
}

export async function updateFlowWorkBase(groupId: string, input: FlowWorkBaseUpdate): Promise<void> {
  try {
    await patchRequest(`/api/v1/groups/${encodeURIComponent(groupId)}/work-base`, {
      work_base_ref: input.workBaseRef, expected_work_base_ref: input.expectedWorkBaseRef,
    })
  } catch (error) { throw workBaseFailure(error) }
}

/** POST /api/v1/groups — creates a Flow (v0.1 group) under a Group; the server reserves the id. */
export async function createFlow(input: CreateFlowInput): Promise<CreatedFlow> {
  try {
    const response = await postRequest<RawCreatedGroup>('/api/v1/groups', {
      project_id: input.projectId,
      title: input.title,
      module: input.moduleName,
      parent_id: null,
      priority: null,
      ...(input.workBaseRef !== undefined ? { work_base_ref: input.workBaseRef } : {}),
    })
    return {
      id: response.data.group_id,
      title: input.title,
      workBaseRef: response.data.work_base_ref ?? null,
      effectiveWorkBaseRef: response.data.effective_work_base_ref ?? null,
    }
  } catch (error) {
    throw new Error(serverDetailOf(error))
  }
}

// ── Group / Flow / source file commands ──────────────────────────
// The same server contracts the v0.1 explorer calls (CreateFileFolderModal, FileTreeNode, useFileUpload,
// GroupTreeNode / DocHeader dispose, module / group edit). Each Flow worktree call sends the Flow's group_id, so
// the server resolves that worktree or refuses (no silent Base fallback). A refusal is thrown as an Error whose
// `refusal` says what the screen shows; `cause` keeps the transport error.

const projectPath = (projectId: string) => `/api/v1/projects/${encodeURIComponent(projectId)}`

/** The server code and message of a refused call, from the shapes these routes answer with. */
function refusalParts(error: unknown): { status: number | null; code: string | null; text: string; subject?: string; busy?: { group_id: string; reason: string; status?: string }[]; holderArchived?: boolean; documents?: number; limit?: number; titleChanged?: boolean } {
  const response = (error as { response?: { status?: number; data?: unknown } } | null)?.response
  const data = response?.data && typeof response.data === 'object' ? (response.data as Record<string, any>) : null
  const nested = data?.error && typeof data.error === 'object' ? data.error : data?.detail && typeof data.detail === 'object' ? data.detail : null
  const code = nested?.code ?? data?.code ?? null
  const text = [nested?.message, typeof data?.detail === 'string' ? data.detail : null, data?.message]
    .filter((part): part is string => typeof part === 'string')
    .join(' ')
  return { status: typeof response?.status === 'number' ? response.status : null, code: typeof code === 'string' ? code : null, text,
    subject: refusalSubject(data?.details), ...(Array.isArray(data?.details?.busy) ? { busy: data.details.busy } : {}), ...(typeof data?.details?.holder?.archived === "boolean" ? { holderArchived: data.details.holder.archived } : {}), ...(typeof data?.details?.documents === "number" ? { documents: data.details.documents } : {}), ...(typeof data?.details?.limit === "number" ? { limit: data.details.limit } : {}), ...(typeof data?.title_changed === "boolean" ? { titleChanged: data.title_changed } : {}) }
}

/** The name a Group rename refusal carries (module_routes.patch_module `details`), for the window's sentence. */
function refusalSubject(details: unknown): string | undefined {
  if (!details || typeof details !== 'object') return undefined
  const d = details as Record<string, any>
  if (d.holder && typeof d.holder === 'object') return String(d.holder.title || d.holder.module || '') || undefined
  const listed = (items: unknown, key: string) => Array.isArray(items)
    ? [...new Set(items.map((item) => (item && typeof item === 'object' ? String((item as Record<string, unknown>)[key] ?? '') : '')).filter(Boolean))]
    : []
  const names = [...listed(d.busy, 'group_id'), ...listed(d.branches, 'branch')]
  return names.length ? names.join(', ') : undefined
}

/**
 * The transport error under a thrown one: itself when it has the HTTP response, else the first `cause` that has it
 * (the loaders' `loadError` keeps the transport error there). The error itself when none has a response (network).
 */
function transportError(error: unknown): unknown {
  let current: unknown = error
  for (let depth = 0; depth < 5 && current && typeof current === 'object'; depth += 1) {
    if ((current as { response?: unknown }).response) return current
    current = (current as { cause?: unknown }).cause
  }
  return error
}

/**
 * What a refused Group / Flow / source command (or a failed read of the Review changes window) means on screen. The server's
 * text is only read, never shown.
 */
export function sourceMutationRefusal(error: unknown): SourceMutationRefusal {
  const own = (error as { refusal?: SourceMutationRefusal } | null)?.refusal
  if (own) return own
  const transport = transportError(error)
  const hasResponse = !!(transport as { response?: unknown } | null)?.response
  const { status, code, text, subject, busy, holderArchived, documents, limit, titleChanged } = refusalParts(transport)
  const lower = text.toLowerCase()
  const reason: SourceMutationRefusal['reason'] = !hasResponse
    ? 'network'
    : code === 'TR2_MANAGED_FILE'
      ? 'managed'
      : code === 'SOURCE_MUTATION_BUSY' || code === 'GROUP_AI_RUN_LOCKED' || status === 423
        ? 'locked'
        : code === 'SOURCE_WORKTREE_UNAVAILABLE' || code === 'WORKTREE_UNAVAILABLE' || lower.includes('worktree is unavailable') || lower.includes('worktree is not available')
          ? 'worktree'
          : lower.includes('group_disposed') || lower.includes('already disposed')
            ? 'disposed'
            : status === 403 || code === 'FORBIDDEN'
              ? 'forbidden'
              : status === 413 || code === 'PAYLOAD_TOO_LARGE'
                ? 'too_large'
                : lower.includes('already exists')
                  ? 'exists'
                  : status === 404 || /NOT_FOUND$/.test(code ?? '') || lower.includes('not found')
                    ? 'not_found'
                    : status === 400 || status === 409 || status === 422
                      ? 'invalid'
                      : 'failed'
  return { reason, status, code, ...(subject ? { subject } : {}), ...(busy ? { busy } : {}), ...(holderArchived !== undefined ? { holderArchived } : {}), ...(documents !== undefined ? { documents } : {}), ...(limit !== undefined ? { limit } : {}), ...(titleChanged !== undefined ? { titleChanged } : {}) }
}

function refused(error: unknown, fallback: string): Error {
  const wrapped = new Error(extractApiErrorMessage(error, fallback)) as Error & { cause?: unknown; refusal?: SourceMutationRefusal }
  wrapped.cause = error
  wrapped.refusal = sourceMutationRefusal(error)
  return wrapped
}

/**
 * PATCH /api/v1/projects/{pid}/modules/{name} — a Group's display name (v0.1 module title) and, when `identifier`
 * is given, its identifier (v02gui.0012). The identifier is the module key itself: changing it renames every Flow
 * id, document id/path and branch of the Group on the server, so the answer lists old -> new Flow ids for the screen
 * to follow. The old identifier is free afterwards.
 */
export async function renameGroup(projectId: string, moduleName: string, title: string, identifier?: string): Promise<GroupRenameResult> {
  try {
    const body: { title: string; name?: string } = { title }
    if (identifier !== undefined) body.name = identifier
    const response = await patchRequest<{ name?: string; previous_name?: string; renamed_groups?: Record<string, string> }>(
      `${projectPath(projectId)}/modules/${encodeURIComponent(moduleName)}`, body)
    const data: unknown = response?.data
    const answer = (data && typeof data === 'object' ? data : {}) as { name?: string; previous_name?: string; renamed_groups?: Record<string, string> }
    return {
      name: answer.name ?? identifier ?? moduleName,
      previousName: answer.previous_name ?? moduleName,
      renamedGroups: answer.renamed_groups && typeof answer.renamed_groups === 'object' ? answer.renamed_groups : {},
    }
  } catch (error) {
    throw refused(error, 'Failed to rename the group.')
  }
}

/**
 * POST /api/v1/projects/{pid}/modules/{name}/archive | /restore (v02gui.0027) — a Group's display-only archive: the
 * Group (with its Flows) leaves the default project tree, or comes back. Its Flows, documents, runs and Git are not
 * touched. Already archived / not archived is refused with 409 `already_archived` / `not_archived`.
 */
export async function setGroupArchived(projectId: string, moduleName: string, archived: boolean): Promise<GroupArchiveResult> {
  try {
    const response = await postRequest<{ archived?: boolean; archived_at?: string | null }>(
      `${projectPath(projectId)}/modules/${encodeURIComponent(moduleName)}/${archived ? 'archive' : 'restore'}`, {})
    const data: unknown = response?.data
    const answer = (data && typeof data === 'object' ? data : {}) as { archived?: boolean; archived_at?: string | null }
    return {
      archived: typeof answer.archived === 'boolean' ? answer.archived : archived,
      archivedAt: answer.archived_at ?? null,
    }
  } catch (error) {
    throw refused(error, archived ? 'Failed to archive the group.' : 'Failed to restore the group.')
  }
}

/**
 * DELETE /api/v1/projects/{pid}/modules/{name} (v02gui.0027 0008-T) — deletes an empty Group: only its module record
 * goes. A Group with any Flow (archived or discarded included) is refused with 409 `module_not_empty` and the
 * `flow_count`, carried as the refusal's `count`. No Flow, document, run or branch is deleted.
 */
export async function deleteGroup(projectId: string, moduleName: string): Promise<void> {
  try {
    await api.delete(`${projectPath(projectId)}/modules/${encodeURIComponent(moduleName)}`)
  } catch (error) {
    const wrapped = refused(error, 'Failed to delete the group.') as Error & { refusal?: SourceMutationRefusal }
    const data = (transportError(error) as { response?: { data?: unknown } } | null)?.response?.data
    const count = data && typeof data === 'object' ? (data as { flow_count?: unknown }).flow_count : undefined
    if (wrapped.refusal && typeof count === 'number') wrapped.refusal = { ...wrapped.refusal, count }
    throw wrapped
  }
}

/** PUT /api/v1/groups/{gid} with the title only — a Flow's display name (its id stays; a disposed Flow is 409). */
export async function renameFlow(flowId: string, title: string): Promise<void> {
  try {
    await putRequest(`/api/v1/groups/${encodeURIComponent(flowId)}`, { title })
  } catch (error) {
    throw refused(error, 'Failed to rename the flow.')
  }
}

/**
 * POST /api/v1/groups/{gid}/dispose — the existing Flow dispose (DC): a file-less DC document and the
 * group_disposed event, then the server cleans the Flow's worktree / work branch. The reason goes as
 * `reason_detail`, as the v0.1 dispose confirm sends it. The route answers 200 with `status: 'error'` for a Flow
 * that is gone or already disposed; that is a refusal too.
 */
export async function disposeFlow(flowId: string, reason: string): Promise<void> {
  let answer: { status?: string; message?: string } | null = null
  try {
    answer = (await postRequest<{ status?: string; message?: string }>(`/api/v1/groups/${encodeURIComponent(flowId)}/dispose`, {
      reason_detail: reason,
    })).data ?? null
  } catch (error) {
    throw refused(error, 'Failed to dispose the flow.')
  }
  if (answer?.status === 'error') {
    const message = (answer.message ?? '').toLowerCase()
    const reasonOf: SourceMutationRefusal['reason'] = message.includes('already disposed')
      ? 'disposed'
      : message.includes('not found') ? 'not_found' : 'failed'
    const wrapped = new Error('Failed to dispose the flow.') as Error & { refusal?: SourceMutationRefusal }
    wrapped.refusal = { reason: reasonOf, status: 200, code: null }
    throw wrapped
  }
}

/**
 * POST /api/v1/storage/folder | /storage/file — an empty folder / file named `name` under `parentPath` ('' = the
 * root) of the Flow's worktree. Refusals come back as HTTP 400 with `{status: 'error', message, code?}`.
 */
export async function createSourceEntry(
  projectId: string,
  flowId: string,
  kind: 'folder' | 'file',
  parentPath: string,
  name: string,
): Promise<void> {
  try {
    await postRequest(`/api/v1/storage/${kind}`, { project_id: projectId, parent_path: parentPath, name, group_id: flowId })
  } catch (error) {
    throw refused(error, kind === 'folder' ? 'Failed to create the folder.' : 'Failed to create the file.')
  }
}

function filenameOf(disposition: unknown, fallback: string): string {
  if (typeof disposition !== 'string') return fallback
  const encoded = /filename\*=UTF-8''([^;]+)/i.exec(disposition)
  if (encoded) {
    try {
      return decodeURIComponent(encoded[1])
    } catch {
      // A malformed encoded name falls through to the plain one.
    }
  }
  const plain = /filename="([^"]+)"/i.exec(disposition)
  return plain ? plain[1] : fallback
}

/** A refusal of a blob request arrives as a blob too: read it back into the JSON envelope before classifying. */
async function readBlobRefusal(error: unknown): Promise<void> {
  const response = (error as { response?: { data?: unknown } } | null)?.response
  const data = response?.data
  if (!response || typeof Blob === 'undefined' || !(data instanceof Blob)) return
  try {
    response.data = JSON.parse(await blobText(data))
  } catch {
    // Not JSON: the status alone is read.
  }
}

function blobText(blob: Blob): Promise<string> {
  if (typeof blob.text === 'function') return blob.text()
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(String(reader.result ?? ''))
    reader.onerror = () => reject(reader.error)
    reader.readAsText(blob)
  })
}

/**
 * GET /api/v1/projects/{pid}/files/download (file) | /files/download-zip (folder, empty folders not included) —
 * from the Flow's worktree (`group_id`). `path` '.' is the worktree root.
 */
export async function downloadSourceEntry(
  projectId: string,
  flowId: string,
  kind: 'folder' | 'file',
  path: string,
  fallbackName: string,
): Promise<SourceDownload> {
  try {
    const response = await downloadBlobRequest(`${projectPath(projectId)}/files/${kind === 'file' ? 'download' : 'download-zip'}`, {
      path,
      group_id: flowId,
    })
    return { filename: filenameOf(response.headers?.['content-disposition'], fallbackName), blob: response.data }
  } catch (error) {
    await readBlobRefusal(error)
    throw refused(error, 'Failed to download.')
  }
}

/**
 * POST /api/v1/projects/{pid}/files/upload — multipart `files[]` under `target_path` ('' = the root) of the Flow's
 * worktree. The server overwrites an existing file and checks every path before writing any (one batch).
 */
export async function uploadSourceFiles(
  projectId: string,
  flowId: string,
  targetPath: string,
  files: readonly File[],
): Promise<SourceUploadResult> {
  const form = new FormData()
  form.append('target_path', targetPath)
  form.append('group_id', flowId)
  for (const file of files) form.append('files[]', file, file.name)
  try {
    const response = await postFormRequest<Partial<SourceUploadResult>>(`${projectPath(projectId)}/files/upload`, form)
    const data = response.data ?? {}
    return {
      uploaded: Array.isArray(data.uploaded) ? data.uploaded.map((u) => ({ path: toSlashes(u.path), size: u.size })) : [],
      skipped: Array.isArray(data.skipped) ? data.skipped.map((u) => ({ path: toSlashes(u.path), reason: u.reason })) : [],
    }
  } catch (error) {
    throw refused(error, 'Failed to upload.')
  }
}

/**
 * DELETE /api/v1/projects/{pid}/files {path, type, group_id} — one file, or a folder with everything under it, in
 * the Flow's worktree. The server refuses the root, a type mismatch, a managed path under it and a busy group.
 */
export async function deleteSourceEntry(projectId: string, flowId: string, kind: 'folder' | 'file', path: string): Promise<void> {
  try {
    await api.delete(`${projectPath(projectId)}/files`, { data: { path, type: kind, group_id: flowId } })
  } catch (error) {
    throw refused(error, 'Failed to delete.')
  }
}
