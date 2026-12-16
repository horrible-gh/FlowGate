// Fixtures for the project store specs: Project models, the raw server bodies they are read from, and group tree rows.
import type { Project } from '@/features/project/types'

export const PROJECTS = 'GET /api/v1/projects'
export const TREE = 'GET /api/v1/projects/:pid/groups/tree'

export function project(id: string, name = id): Project {
  return { id, name, description: '', color: null, isActive: true, createdAt: null, updatedAt: null, modules: [] }
}

/** One project as the server sends it. */
export function rawProject(id: string, name = id) {
  return {
    project_id: id,
    project_name: name,
    description: '',
    color: null,
    is_active: true,
    created_at: null,
    updated_at: null,
    modules: [],
  }
}

/** The body of GET /api/v1/projects?status=active. */
export function projectList(...ids: string[]) {
  return { projects: ids.map((id) => rawProject(id)) }
}

/** The body of a group tree read. */
export function treeBody(nodes: readonly unknown[]) {
  return { data: { nodes } }
}

/** Flat tree rows as the server sends them: one row of each known kind, and one kind the client does not know. */
export const RAW_TREE: readonly Record<string, unknown>[] = [
  { id: 'project:p', parent_id: null, node_type: 'project', label: 'Alpha', type_code: null, has_md: false },
  { id: 'module:p:ui', parent_id: 'project:p', node_type: 'module', label: 'ui', title: 'UI 개선' },
  { id: 'p.ui.0001', parent_id: 'module:p:ui', node_type: 'group', label: 'Designer', number: '0001' },
  { id: 'p.ui.0001.0001-R', parent_id: 'p.ui.0001', node_type: 'document', label: 'Spec' },
  { id: 'x', parent_id: 'project:p', node_type: 'something-new', label: 'Unknown' },
]

/** The body of GET /api/v1/groups/{id}/work-base for group p.m.1 of project p. */
export function workBaseBody(overrides: Record<string, unknown> = {}) {
  return {
    group_id: 'p.m.1',
    project_id: 'p',
    git_enabled: true,
    work_base_ref: 'feature/v0.2.0',
    effective_work_base_ref: 'feature/v0.2.0',
    work_base_locked: false,
    lock_evidence: [],
    work_base_editable: true,
    reason: null,
    can_edit: true,
    ...overrides,
  }
}

/** The body of GET /api/v1/projects/{id}/git/work-base-options. */
export function workBaseOptionsBody(gitEnabled: boolean) {
  return { git_enabled: gitEnabled, base_branch: 'main', branches: [{ name: 'main', is_project_base: true }] }
}
