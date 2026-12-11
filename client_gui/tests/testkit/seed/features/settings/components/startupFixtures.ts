// Start-time settings fixtures: the server's startup view and the delegated account that may manage system settings.
import { apiFake } from '@testkit/network/apiFake'
import { setCurrentUser } from '@/core/auth/currentUser'
import { resetSystemStartup } from '@/features/settings/components/systemStartup'
import type { StartupView } from '@/features/settings/systemRuntimeApi'
import { parseCapabilities, setSystemCapabilities } from '@shared/permissions/capabilities'
import { SYSTEM_ACTIONS, resetCapabilities, wireBlock } from '@testkit/seed/shared/permissions/capabilities'

export const STARTUP_ROUTE = 'GET /api/v1/system/startup-settings'

export const STARTUP_VIEW = {
  items: [{ key: 'port', kind: 'int', value: '8000', default: '8000', pending: false }],
  keys: [],
  pending_count: 0,
  restart_supported: false,
  interrupted: { ai_runs: null, self_checks: null },
  agent_count: null,
} as unknown as StartupView

/** Give the shared store exactly these system actions; every other system action is refused. */
export function grantSystem(allowed: readonly string[]): void {
  const refused = Object.fromEntries(SYSTEM_ACTIONS.filter((action) => !allowed.includes(action)).map((action) => [action, { reason: 'system_admin_only' }]))
  const capabilities = wireBlock(SYSTEM_ACTIONS, null, refused)
  setSystemCapabilities(parseCapabilities(capabilities))
  // Refusals refresh the authenticated identity, including the delegated system actions.
  apiFake.on('GET /auth/me', apiFake.ok({ username: 'delegated', email: null, is_admin: false, capabilities, teams: [], projects: [] }))
}

/** A fresh start: nothing read yet, and a delegated account that may read and manage the system settings. */
export function signInDelegated(): void {
  resetSystemStartup()
  resetCapabilities()
  setCurrentUser({ username: 'delegated', email: null, isAdmin: false })
  grantSystem(['system.settings.read', 'system.settings.manage'])
}

/** Forget the account and the shared start-time view (all in one step, so no screen reads in between). */
export function signOutDelegated(): void {
  resetSystemStartup()
  resetCapabilities()
  setCurrentUser(null)
}
