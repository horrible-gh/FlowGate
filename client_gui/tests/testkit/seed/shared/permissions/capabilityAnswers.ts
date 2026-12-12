import { PROJECT_ACTIONS, SYSTEM_ACTIONS, wireBlock } from '@testkit/seed/shared/permissions/capabilities'

// Server answers of the capability reads (GET /auth/me, GET /api/v1/projects, GET /api/v1/projects/:id/capabilities)
// for the people the permission specs talk about. Builds on wireBlock; the shapes are the server's.

const VIEWER_REFUSED = Object.fromEntries(
  ['project.run', 'project.document.update', 'project.git.write'].map((action) => [action, { reason: 'role_limit', minimum_role: 'role_developer' }]),
)

/** A project block for a view-only person: run, edit and git write are refused. */
export const viewerProject = () => wireBlock(PROJECT_ACTIONS, 'role_viewer', VIEWER_REFUSED)

/** A project block for a developer: every project action is allowed. */
export const developerProject = () => wireBlock(PROJECT_ACTIONS, 'role_developer')

/** A system block for an administrator: every system action is allowed. */
export const adminSystem = () => wireBlock(SYSTEM_ACTIONS, 'system_admin')

/** A system block for an ordinary person: every system action is refused. */
export const nobodySystem = () => wireBlock(SYSTEM_ACTIONS, null, Object.fromEntries(SYSTEM_ACTIONS.map((action) => [action, { reason: 'system_admin_only' }])))

/** The body of GET /auth/me for `username` carrying the given system block. */
export const authMeBody = (username: string, capabilities: unknown) => ({ username, email: null, is_admin: false, capabilities })

/** One row of GET /api/v1/projects carrying the project's block. */
export const projectRow = (projectId: string, capabilities: unknown) => ({ project_id: projectId, project_name: projectId.toUpperCase(), capabilities })
