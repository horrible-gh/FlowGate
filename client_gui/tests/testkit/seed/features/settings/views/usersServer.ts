// Users server: the system users list, the create route and the per-user change routes with the server's own refusals (last administrator, self disable).
import type { SystemUsersResponse } from '@/features/settings/types'
import { apiFake, type RecordedRequest, type Reply } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'

export type User = SystemUsersResponse['users'][number]

export interface UsersServer {
  users: User[]
  /** Answer the list read with this status (a re-read after a change that fails). */
  failUsersGet: number
}

export function person(id: string, name: string, extra: Partial<User> = {}): User {
  return {
    user_id: id, username: name, email: `${id}@flowgate.local`, is_admin: false, state: 'active', tfa_enabled: false, workspaces: [],
    last_login_at: null, created_at: '2026-03-02T00:00:00+00:00', ...extra,
  } as User
}

/** The administrator (u1, the signed-in actor), an active member and an invited user. */
export function defaultUsers(): User[] {
  return [
    person('u1', 'admin', { is_admin: true, tfa_enabled: true, workspaces: [{ workspace_id: 'ws_default', name: 'FlowGate Workspace', role: 'owner' }] }),
    person('u2', 'Kim Minseo', { workspaces: [{ workspace_id: 'ws_default', name: 'FlowGate Workspace', role: 'member' }] }),
    person('u3', 'Park Jiwon', { state: 'invited' }),
  ]
}

export function serveUsers(): UsersServer {
  const server: UsersServer = { users: defaultUsers(), failUsersGet: 0 }
  const actor = 'u1'
  const live = () => server.users.filter((u) => u.state !== 'disabled')
  const summary = () => ({
    total: server.users.length,
    active: server.users.filter((u) => u.state === 'active').length,
    invited: server.users.filter((u) => u.state === 'invited').length,
    disabled: server.users.filter((u) => u.state === 'disabled').length,
    admins: live().filter((u) => u.is_admin).length,
    tfa_missing: live().filter((u) => !u.tfa_enabled).length,
    tfa_enabled: live().filter((u) => u.tfa_enabled).length,
    no_workspace: live().filter((u) => !u.workspaces.length).length,
  })
  const activeAdmins = () => server.users.filter((u) => u.is_admin && u.state === 'active').length

  apiFake.on('GET /api/v1/system/users', () =>
    server.failUsersGet
      ? httpError(server.failUsersGet, { detail: server.failUsersGet === 403 ? 'Forbidden' : 'boom' })
      : apiFake.ok({ users: server.users.map((u) => ({ ...u })), summary: summary(), workspaces: [{ workspace_id: 'ws_default', name: 'FlowGate Workspace' }] }))

  apiFake.on('GET /api/v1/system/users/:id', (request) => {
    const id = decodeURIComponent(request.path.split('/').at(-1) ?? '')
    const user = server.users.find((u) => u.user_id === id)
    return user ? apiFake.ok({ ...user, teams: [], projects: [] })
      : httpError(404, { detail: { code: 'user_not_found' } })
  })

  apiFake.on('POST /api/v1/system/users', (request) => {
    const b = request.body as Record<string, unknown>
    const created = person(`u${server.users.length + 1}`, String(b.name), {
      email: String(b.email), is_admin: Boolean(b.is_admin), state: b.start === 'invite' ? 'invited' : 'active', created_at: '2026-10-20T00:00:00+00:00',
    })
    server.users.push(created)
    return apiFake.ok(b.start === 'invite' ? { user: created, invite_path: '/login?invite=tok0076' } : { user: created, temp_password: 'Tmp-0076' })
  })

  const change = (request: RecordedRequest): Reply => {
    const [, , , , , id, action] = request.path.split('/')
    const u = server.users.find((x) => x.user_id === decodeURIComponent(id))
    if (!u) return httpError(404, { detail: { code: 'user_not_found' } })
    const lastAdmin = u.is_admin && u.state === 'active' && activeAdmins() <= 1
    switch (action) {
      case 'admin':
        if (!(request.body as { is_admin: boolean }).is_admin && lastAdmin) return httpError(409, { detail: { code: 'last_admin' } })
        u.is_admin = (request.body as { is_admin: boolean }).is_admin
        return apiFake.ok({ ...u })
      case 'disable':
        if (lastAdmin) return httpError(409, { detail: { code: 'last_admin' } })
        if (u.user_id === actor) return httpError(409, { detail: { code: 'cannot_disable_self' } })
        u.state = 'disabled'
        return apiFake.ok({ ...u })
      case 'enable':
        u.state = 'active'
        return apiFake.ok({ ...u })
      default:
        return apiFake.ok({ user: { ...u }, temp_password: 'Tmp-0076' })
    }
  }
  apiFake.on('POST /api/v1/system/users/:id/:action', change)
  apiFake.on('PUT /api/v1/system/users/:id/:action', change)
  return server
}
