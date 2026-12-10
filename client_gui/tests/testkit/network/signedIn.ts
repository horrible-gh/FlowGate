import { apiFake } from '@testkit/network/apiFake'
import { SYSTEM_ACTIONS, wireBlock } from '@testkit/seed/shared/permissions/capabilities'

export interface SignedInOptions {
  username?: string
  admin?: boolean
  accessToken?: string
  /** Stored as the refresh token; without it the session cannot be refreshed. */
  refreshToken?: string
  /** `local` is a remember-me login (shared between tabs), `session` is the default. */
  refreshStorage?: 'session' | 'local'
}

export interface SignedInSession {
  accessToken: string
  me: Record<string, unknown>
}

/** Sign a person in: tokens in the browser, and `GET /auth/me` with their permissions answered by `apiFake`. */
export function signedIn(options: SignedInOptions = {}): SignedInSession {
  const admin = options.admin ?? true
  const accessToken = options.accessToken ?? 'access-token-1'
  window.__accessToken__ = accessToken
  sessionStorage.setItem('fg_access_token', accessToken)
  if (options.refreshToken) {
    const storage = options.refreshStorage === 'local' ? localStorage : sessionStorage
    storage.setItem('fg_refresh_token', options.refreshToken)
  }
  const refused = admin ? {} : Object.fromEntries(SYSTEM_ACTIONS.map((action) => [action, { reason: 'system_admin_only' }]))
  const me = {
    username: options.username ?? 'tester',
    email: null,
    is_admin: admin,
    capabilities: wireBlock(SYSTEM_ACTIONS, admin ? 'system_admin' : null, refused),
    teams: [],
    projects: [],
  }
  apiFake.on('GET /auth/me', apiFake.ok(me))
  return { accessToken, me }
}
