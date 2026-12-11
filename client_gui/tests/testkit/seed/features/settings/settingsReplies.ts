// Answers and request logs for the settings screens' specs, built on apiFake (the shapes the settings api reads).
import type { CapabilityBlock } from '@/core/auth/currentUser'
import { SETTINGS_PAGES } from '@/features/settings/settingsMenu'
import { apiFake, type RecordedRequest } from '@testkit/network/apiFake'
import { unprocessable } from '@testkit/network/httpErrors'
import type { RouteRecordRaw } from 'vue-router'

/** A capabilities block: every action in `all` is refused for `reason` except those listed in `allowed`. */
export function block(all: readonly string[], allowed: readonly string[], reason = 'role_limit'): CapabilityBlock {
  return {
    role: null,
    actions: Object.fromEntries(all.map((id) => [id, allowed.includes(id) ? { allowed: true } : { allowed: false, reason }])),
  } as CapabilityBlock
}

/** A request as "METHOD /path?query". */
export function callOf(request: RecordedRequest): string {
  const query = new URLSearchParams(request.query).toString()
  return `${request.method} ${request.path}${query ? `?${query}` : ''}`
}

/** Every request so far, in order. */
export const callLog = (): string[] => apiFake.requests.map(callOf)

/** Every request that changes something on the server. */
export const writeLog = (): string[] => callLog().filter((call) => !call.startsWith('GET '))

/** The body sent with the last request of `method` to `path`. */
export function lastBody(method: string, path: string): unknown {
  return apiFake.requests.filter((request) => request.method === method && request.path === path).at(-1)?.body
}

/** The workspace list and the project list the menus read; `'refused'` makes the workspace read fail. */
export function serveAccessLists(workspaces: readonly object[] | 'refused', projects: readonly object[]): void {
  if (workspaces === 'refused') apiFake.on('GET /api/v1/workspaces', unprocessable('workspaces unavailable'))
  else apiFake.on('GET /api/v1/workspaces', apiFake.ok({ can_create: false, workspaces }))
  apiFake.on('GET /api/v1/projects', apiFake.ok({ projects }))
  // Capability refreshes name the actual project and carry the same permission answer as the list.
  for (const project of projects) {
    if ('project_id' in project && typeof project.project_id === 'string' && 'capabilities' in project) {
      apiFake.on(`GET /api/v1/projects/${encodeURIComponent(project.project_id)}/capabilities`, apiFake.ok({ capabilities: project.capabilities }))
    }
  }
}

/** A route record for every settings page, each rendering nothing, for a memory router. */
export function settingsPageRoutes(): RouteRecordRaw[] {
  return SETTINGS_PAGES.map((page) => ({ path: page.path, name: page.routeName, component: { template: '<div />' } }))
}

/** Signs the browser in for the settings screens (storage seeding only). */
export function signIn(token = 'token'): void {
  sessionStorage.setItem('fg_access_token', token)
}
