// Server answers for the shell specs that open the Project Dialog: the active project list, a one-node group tree and an empty Git status.
import { apiFake, type RecordedRequest } from '@testkit/network/apiFake'

/** A project row as `GET /api/v1/projects` sends it; the name is the id and the description is `desc-<id>`. */
export function rawProject(id: string) {
  return {
    project_id: id,
    project_name: id,
    description: `desc-${id}`,
    color: null,
    is_active: 1,
    created_at: null,
    updated_at: null,
    modules: [],
  }
}

const TREE_PATH = /^\/api\/v1\/projects\/([^/]+)\/groups\/tree$/

/** Answer the project list with `ids` and give every project a tree of only its own project node. */
export function serveProjectEntry(ids: readonly string[] = ['alpha', 'beta']): void {
  apiFake.on('GET /api/v1/projects', apiFake.ok({ projects: ids.map(rawProject) }))
  apiFake.on('GET /api/v1/projects/:projectId/groups/tree', (request) => {
    const projectId = TREE_PATH.exec(request.path)?.[1] ?? ''
    return apiFake.ok({
      data: { nodes: [{ id: `project:${projectId}`, parent_id: null, node_type: 'project', label: projectId, title: null, number: null }] },
    })
  })
  // A project with no Git status: the answer has no `status` entry.
  apiFake.on('GET /api/v1/projects/:projectId/git/status', apiFake.ok({}))
}

/** Every group-tree read the app sent so far. */
export function groupTreeReads(): RecordedRequest[] {
  return apiFake.requests.filter((request) => request.method === 'GET' && TREE_PATH.test(request.path))
}
