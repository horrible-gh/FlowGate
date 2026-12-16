// The server of the Designer taskbar's entry: what /auth/me, the workspace list and the saved display settings answer for
// one kind of person, each after a short wait on the (fake) clock.
import { apiFake, type Reply } from '@testkit/network/apiFake'
import { SYSTEM_ACTIONS, WORKSPACE_ACTIONS, wireBlock } from '@testkit/seed/shared/permissions/capabilities'
import { deferred } from '@testkit/time/deferred'

export type TaskbarRole = 'system_admin' | 'project_manager' | 'viewer'

/** System actions refused to a person, by action id. */
export type SystemRefusals = Record<string, { reason: string }>

/** The time every answer takes, as on a network: a loop of requests then spends time and cannot starve the clock. */
export const ANSWER_MS = 5

/** `reply` after `ANSWER_MS` of the fake clock. */
export function afterAnswerTime(reply: Reply): Reply {
  const gate = deferred<Reply>()
  setTimeout(() => gate.resolve(reply), ANSWER_MS)
  return { kind: 'hold', gate }
}

const refusedAll = (actions: readonly string[], reason: string) => Object.fromEntries(actions.map((action) => [action, { reason }]))

/** The answer of /auth/me for the kind of person (the server sends the system block to every role). */
export function meFor(role: TaskbarRole, systemRefused: SystemRefusals = {}) {
  const admin = role === 'system_admin'
  const projectRole = role === 'project_manager' ? 'role_project_manager' : 'role_viewer'
  return {
    username: admin ? 'admin' : role === 'project_manager' ? 'pm1128' : 'viewer1128',
    email: null,
    is_admin: admin,
    capabilities: admin
      ? wireBlock(SYSTEM_ACTIONS, 'system_admin', systemRefused)
      : wireBlock(SYSTEM_ACTIONS, null, refusedAll(SYSTEM_ACTIONS, 'system_admin_only')),
    teams: [],
    projects: admin
      ? [{ project_id: 'opa1128', role: 'role_project_manager', sources: ['system_admin'], grants: {} }]
      : [{ project_id: 'opa1128', role: projectRole, sources: ['direct'], grants: { direct: projectRole } }],
  }
}

/** The answer of the workspace list: only an administrator may start a new Project. */
export function workspacesFor(role: TaskbarRole) {
  const refused = role === 'system_admin' ? {} : { 'workspace.project.create': { reason: 'role_limit' } }
  return {
    workspaces: [{
      workspace_id: 'ws_default',
      is_default: true,
      capabilities: wireBlock(WORKSPACE_ACTIONS, role === 'system_admin' ? 'admin' : 'member', refused),
    }],
  }
}

/** Answer /auth/me, the workspace list and the display settings (style `modern`) for that kind of person, each after `ANSWER_MS`. */
export function serveTaskbarAs(role: TaskbarRole, systemRefused: SystemRefusals = {}): void {
  apiFake.on('GET /auth/me', () => afterAnswerTime(apiFake.ok(meFor(role, systemRefused))))
  apiFake.on('GET /api/v1/workspaces', () => afterAnswerTime(apiFake.ok(workspacesFor(role))))
  serveTaskbarStyle('modern')
}

/** Answer the saved display settings with this taskbar style. */
export function serveTaskbarStyle(style: string): void {
  apiFake.on('GET /api/v1/me/ui-settings', () => afterAnswerTime(apiFake.ok({ settings: { designer_taskbar_style: style } })))
}
