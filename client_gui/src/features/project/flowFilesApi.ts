import api, { extractApiErrorMessage, getRequest } from '@shared/api'
import { branchOrNull, countOrNull, groupGitPath, loadError, toSlashes } from './gitApiShared'
import type { FlowChangeSet, FlowFileDiff, FlowFileNode, FlowFileTree, GroupScopeFloor } from './types'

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
  merged?: boolean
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
  merged?: boolean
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
 * rev2); without it the server answers against the group work base. `against: 'work_base'` compares
 * with the Flow's parent branch where the two parted and answers `merged` (never sent with `base`).
 * `baseBranch` in the result is what the server says it actually compared against.
 */
export async function fetchFlowChangeSet(
  projectId: string,
  groupId: string,
  options: { base?: string; against?: 'work_base' } = {},
): Promise<FlowChangeSet> {
  try {
    const params: Record<string, string> = {}
    if (options.base) params.base = options.base
    if (options.against) params.against = options.against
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
      ...('merged' in data ? { merged: data.merged === true } : {}),
    }
  } catch (error) {
    // the transport error stays as `cause` (a floor 409, 403, 404 or a
    // network failure must be told apart); the message is unchanged.
    throw loadError(error, 'Failed to load the Flow changes.')
  }
}

/**
 * GET /api/v1/projects/{pid}/git/groups/{gid}/diff — old/new content of one Flow file.
 * Pass the same `base` (or `against`, with the list's `merged`) the change list used so the diff
 * and the list share one comparison; `ref` pins the read to a tree commit.
 */
export async function fetchFlowFileDiff(
  projectId: string,
  groupId: string,
  path: string,
  options: { base?: string; ref?: string; against?: 'work_base'; merged?: boolean } = {},
): Promise<FlowFileDiff> {
  try {
    const params: Record<string, string> = { path }
    if (options.base) params.base = options.base
    if (options.ref) params.ref = options.ref
    if (options.against) params.against = options.against
    if (options.merged) params.merged = 'true'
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
      ...('merged' in data ? { merged: data.merged === true } : {}),
    }
  } catch (error) {
    // `cause` keeps the transport error (floor 409 / 404 / 403 / network).
    throw loadError(error, 'Failed to load the file diff.')
  }
}
