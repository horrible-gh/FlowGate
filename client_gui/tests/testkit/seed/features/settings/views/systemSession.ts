// System settings session: an administrator on the real app router, the reads every System screen makes, and helpers over the request list.
import type { DOMWrapper, VueWrapper } from '@vue/test-utils'
import { expect } from 'vitest'
import i18n from '@shared/i18n'
import { registerAppMessages } from '@/app/i18n'
import { apiFake } from '@testkit/network/apiFake'
import { signedIn } from '@testkit/network/signedIn'
import { ADMIN, mountHost, router } from '@testkit/seed/features/settings/settingsAccessFixtures'
import { useCurrentUser } from '@/core/auth/currentUser'
import { adminSystem, nobodySystem } from '@testkit/seed/shared/permissions/capabilityAnswers'
import { setCurrentUserWithCaps } from '@testkit/seed/shared/permissions/capabilities'
import { settle } from '@testkit/time/settle'

export { ADMIN, router }

// The settings menus read the workspace and project lists, and every System screen reads the start-time values once for
// its restart strip; permission invalidation also refreshes the signed-in user. These are frame reads, not screen calls.
const FRAME_PATHS = ['/auth/me', '/api/v1/me/capabilities', '/auth/connection-check', '/api/v1/system/startup-settings', '/api/v1/workspaces', '/api/v1/projects']
const NO_STARTUP = { items: [], keys: [], pending_count: 0, restart_supported: false, interrupted: { ai_runs: null, self_checks: null }, agent_count: null }

let wrapper: VueWrapper | null = null
let baseline = 0
let registered = false

/** Sign the administrator in at the app root and answer the frame reads. */
export async function beginSession(): Promise<void> {
  if (!registered) {
    registerAppMessages(i18n)
    registered = true
  }
  i18n.global.locale.value = 'ko'
  signedIn()
  setCurrentUserWithCaps(ADMIN)
  apiFake.on('GET /auth/me', () => {
    const user = useCurrentUser().user.value
    if (!user) return apiFake.ok({})
    return apiFake.ok({ username: user.username, email: user.email, is_admin: user.isAdmin,
      capabilities: user.isAdmin ? adminSystem() : nobodySystem() })
  })
  apiFake.on('GET /api/v1/system/startup-settings', apiFake.ok(NO_STARTUP))
  apiFake.on('GET /api/v1/workspaces', apiFake.ok({ can_create: false, workspaces: [] }))
  apiFake.on('GET /api/v1/projects', apiFake.ok({ projects: [] }))
  window.history.replaceState({}, '', '/app/')
  await router.replace('/')
  baseline = apiFake.requests.length
}

/** Unmount whatever is mounted first, so a failed check cannot leave a view (and its leave guards) for the next test. */
export function endSession(): void {
  wrapper?.unmount()
  wrapper = null
  setCurrentUserWithCaps(null)
  delete window.__accessToken__
}

/** The view was unmounted by the test itself. */
export function forgetWrapper(): void {
  wrapper = null
}

export const mounted = (): VueWrapper => wrapper!

export async function open(url: string, realTeleport = false): Promise<VueWrapper> {
  window.history.replaceState({}, '', `/app${url}`)
  await router.replace(url)
  wrapper = mountHost(realTeleport)
  await settle(5)
  return wrapper
}

export async function go(url: string): Promise<void> {
  await router.push(url)
  await settle(5)
}

/** Start a move without awaiting it: a held move (the leave question) only settles on an answer. */
export async function start(url: string): Promise<{ done: Promise<unknown> }> {
  const done = router.push(url)
  await settle(3)
  return { done }
}

export const path = () => router.currentRoute.value.path

/** Fire a cancelable beforeunload (refresh / tab close) and tell whether the view asked to stay. */
export function unloadHeld(): boolean {
  const event = new Event('beforeunload', { cancelable: true })
  window.dispatchEvent(event)
  return event.defaultPrevented
}

/** Every request of the screen since the session began, "METHOD path", without the frame reads. */
export const calls = (): string[] =>
  apiFake.requests.slice(baseline).filter((r) => !(r.method === 'GET' && FRAME_PATHS.includes(r.path))).map((r) => `${r.method} ${r.path}`)
export const writes = (): string[] => calls().filter((c) => !c.startsWith('GET '))
export const bodyOf = (call: string): unknown =>
  apiFake.requests.slice(baseline).find((r) => `${r.method} ${r.path}` === call)?.body
export const patches = (): unknown[] =>
  apiFake.requests.slice(baseline).filter((r) => r.method === 'PATCH' && r.path === '/api/v1/system/settings').map((r) => r.body)

export async function type(w: VueWrapper | DOMWrapper<Element>, selector: string, value: string): Promise<void> {
  await w.get(selector).setValue(value)
  await settle(3)
}

export async function click(w: VueWrapper | DOMWrapper<Element>, selector: string): Promise<void> {
  await w.get(selector).trigger('click')
  await settle(5)
}

/** Nothing here writes the Root, project paths / migrate, Git, Workspace or the legacy user routes, and no PATCH carries storage_root or a third key. */
export function expectNoForeignWrites(): void {
  const forbidden = calls().filter((r) =>
    /storage\/migrate|\/paths|\/git\/|\/workspaces|^(PATCH|PUT|DELETE|POST) \/api\/v1\/users\/|^PATCH \/api\/v1\/projects/.test(r)
    || (/storage-root/.test(r) && !r.startsWith('GET ')))
  expect(forbidden).toEqual([])
  for (const body of patches()) {
    const keys = Object.keys((body as { updates: Record<string, string> }).updates).sort()
    expect(keys).not.toContain('storage_root')
    expect([['scratch_ttl_unit', 'scratch_ttl_value'], ['attach_upload_max_mb'], ['test_image_format'], ['flow_work_dir']]).toContainEqual(keys)
  }
}
