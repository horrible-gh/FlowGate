// Project API adapter. Reuses the existing `@shared/api` transport
// (same helper client/src's v0.1 screens already call) instead of a new client — this file
// only adds the request shape + snake_case-to-frontend-model normalization boundary that
// assigns to features/project. the plan the earlier implementation scoped it to three endpoints:
// active project list, create, and identifier suggestion. the earlier change adds the
// read-only project group tree (fetchProjectGroupTree) so the Designer and later v0.2 screens
// share one tree request path instead of each growing one. This module adds the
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

import {
  extractApiErrorMessage,
  getRequest,
  postRequest,
} from '@shared/api'
import { normalizeApiError } from '@shared/apiErrors'
import { setProjectCapabilityRows, startCapabilityRead } from '@shared/permissions/capabilities'
import { serverDetailOf } from '../../core/i18n/serverDetail'
import { toSubflowProgress } from './flowCanvasApi'
import { projectCreateConflictOf } from './createConflict'
import type {
  CreateProjectInput,
  FlowSubflowSummary,
  GroupTreeNode,
  GroupTreeNodeKind,
  Project,
  ProjectMember,
  ProjectModule,
} from './types'

export {
  fetchBaseFileDiff,
  fetchFlowAiActivity,
  fetchFlowGitExecution,
  fetchMergeReviewFileDiff,
  fetchProjectGitStatus,
} from './projectGitApi'
export { fetchFlowChangeSet, fetchFlowFileDiff, fetchFlowFileTree, fetchSourceFileSize, fetchSourceFileText } from './flowFilesApi'
export {
  createFlow,
  createGroup,
  fetchFlowWorkBase,
  fetchWorkBaseOptions,
  importRemoteBranch,
  updateFlowWorkBase,
  updateGroupWorkBase,
} from './flowCreateApi'
export {
  createSourceEntry,
  deleteGroup,
  deleteSourceEntry,
  disposeFlow,
  downloadSourceEntry,
  renameFlow,
  renameGroup,
  setGroupArchived,
  sourceMutationRefusal,
  uploadSourceFiles,
} from './sourceMutationApi'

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
  /** The server's answer to "what may this person do here" (rbac/capabilities.py), kept in the shared store. */
  capabilities?: unknown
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
  // The session this list was asked for: an answer that comes after sign-out / an account switch, or after a newer
  // read of the same projects, does not touch the permission store (it still gives the caller its list).
  const read = startCapabilityRead()
  try {
    const response = await getRequest<RawProjectListResponse | RawProject[]>(
      '/api/v1/projects',
      { status: 'active' },
    )
    const raw = Array.isArray(response.data) ? response.data : response.data?.projects ?? []
    const listed = raw.filter((p) => p.project_id !== SYSTEM_PROJECT_ID)
    // The server already cut the list to the person's projects; each row's capabilities go to the shared store.
    setProjectCapabilityRows(listed, read)
    return listed.map(toProject)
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
  /** a group (Flow) node's display number (`"F77"`), made by the server from the group id. */
  flow_label?: string | null
  id: string
  is_discarded?: boolean | null
  parent_id: string | null
  node_type: string
  label?: string | null
  title?: string | null
  number?: string | null
  /** a group (Flow) node's subflows. */
  subflows?: unknown
  /** a module node's stored base branch; null = not set. */
  work_base_ref?: string | null
}

/** The `subflows` list of a Flow node; a malformed row is skipped. */
function toSubflowSummaries(raw: unknown): FlowSubflowSummary[] {
  if (!Array.isArray(raw)) return []
  return raw.flatMap((row) => {
    const nodeKey = row && typeof row === 'object' && typeof row.node_key === 'string' ? row.node_key : null
    if (!nodeKey) return []
    const name = [row.name, row.title].find((value) => typeof value === 'string' && value) ?? ''
    const ref = typeof row.card_ref?.local === 'string' ? row.card_ref.local : null
    return [{ nodeKey, name, ref, ...(toSubflowProgress(row) ?? { cards: 0, done: 0, state: 'waiting' }) }]
  })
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
  const subflows = toSubflowSummaries(raw.subflows)
  return {
    id: raw.id,
    parentId: raw.parent_id ?? null,
    kind,
    ...('archived_at' in raw ? { archivedAt: raw.archived_at ?? null } : {}),
    ...(typeof raw.flow_total === 'number' ? { flowTotal: raw.flow_total } : {}),
    ...(kind === 'module' && raw.work_base_ref ? { workBaseRef: raw.work_base_ref } : {}),
    ...(raw.flow_label ? { flowLabel: raw.flow_label } : {}),
    ...(raw.is_discarded ? { discarded: true } : {}),
    ...(subflows.length ? { subflows } : {}),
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

export async function fetchProjectMembers(projectId: string): Promise<ProjectMember[]> {
  const response = await getRequest<Array<{ user_id: string; username: string | null }>>(
    `/rbac/projects/${encodeURIComponent(projectId)}/members`,
  )
  return response.data.map((raw) => ({ userId: raw.user_id, username: raw.username ?? '' }))
}
