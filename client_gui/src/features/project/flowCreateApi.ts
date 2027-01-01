import api, { patchRequest, postRequest } from '@shared/api'
import { serverDetailOf } from '../../core/i18n/serverDetail'
import { refusalParts } from './sourceMutationApi'
import type {
  CreateFlowInput,
  CreateGroupInput,
  CreatedFlow,
  CreatedGroup,
  FlowWorkBase,
  FlowWorkBaseUpdate,
  WorkBaseOptions,
} from './types'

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
      { name: input.name, title: input.title, ...(input.workBaseRef ? { work_base_ref: input.workBaseRef } : {}) },
    )
    const name = response.data?.name || input.name
    return { id: `module:${projectId}:${name}`, name, title: response.data?.title || input.title }
  } catch (error) {
    throw new Error(moduleDetailOf(error))
  }
}

/** The module routes word their refusals in `error_message`, which the shared reader does not look at. */
function moduleDetailOf(error: unknown): string {
  const sent = (error as { response?: { data?: { error_message?: unknown } | null } } | null)?.response?.data?.error_message
  return typeof sent === 'string' && sent.trim() ? sent.trim() : serverDetailOf(error)
}

/** PATCH /api/v1/projects/{pid}/modules/{name} — a Group's base branch; null clears it. Existing Flows keep theirs. */
export async function updateGroupWorkBase(projectId: string, moduleName: string, workBaseRef: string | null): Promise<void> {
  try {
    await patchRequest(
      `/api/v1/projects/${encodeURIComponent(projectId)}/modules/${encodeURIComponent(moduleName)}`,
      { work_base_ref: workBaseRef },
    )
  } catch (error) {
    throw new Error(moduleDetailOf(error))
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

/** A refused branch read still names the project's base branch when the server knows it. */
function refusedBaseBranch(error: unknown): string | null {
  const response = (error as { response?: { data?: { error?: { details?: { base_branch?: unknown } | null } } } } | null)?.response
  const name = response?.data?.error?.details?.base_branch
  return typeof name === 'string' && name ? name : null
}

/** Keep HTTP status/code even for string 403 responses; each screen owns its localized message. */
function workBaseFailure(error: unknown): Error & { status: number | null; code: string | null; baseBranch: string | null } {
  const { status, code } = refusalParts(error)
  return Object.assign(new Error(serverDetailOf(error)), { status, code, baseBranch: refusedBaseBranch(error) })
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
      // the server places the requirement start card before it answers (desktop New Flow only).
      ...(input.withRequirement === true ? { with_requirement: true } : {}),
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
