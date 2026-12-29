// Settings access fixtures: the real app router with the real settings screens, the people of the access rules, and the answers of the reads the screens make.
import { mount, type VueWrapper } from '@vue/test-utils'
import { expect } from 'vitest'
import { defineComponent, h } from 'vue'
import { RouterView } from 'vue-router'
import i18n from '@shared/i18n'
import { registerAppMessages } from '@/app/i18n'
import router from '@/app/router/index'
import type { SystemUsersResponse } from '@/features/settings/types'
import { apiFake, type RecordedRequest } from '@testkit/network/apiFake'
import { serverError } from '@testkit/network/httpErrors'
import { signedIn } from '@testkit/network/signedIn'
import { SYSTEM_ACTIONS, wireBlock } from '@testkit/seed/shared/permissions/capabilities'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'
import { STARTUP_ROUTE, STARTUP_VIEW } from '@testkit/seed/features/settings/components/startupFixtures'

export { router }

export const ADMIN = { username: 'admin', email: 'admin@flowgate.local', isAdmin: true }
// What the server sends in /auth/me for each kind of person (the system block of the capabilities).
export const ME_ADMIN = { username: 'admin', email: 'admin@flowgate.local', is_admin: true, capabilities: wireBlock(SYSTEM_ACTIONS, 'system_admin') }
export const ME_P = {
  username: 'p-admin', email: null, is_admin: false,
  capabilities: wireBlock(SYSTEM_ACTIONS, null, Object.fromEntries(SYSTEM_ACTIONS.map((a) => [a, { reason: 'system_admin_only' }]))),
}
// P / M / N / D: project admin, member, non-member and an account with delegated system permissions. For all four the
// server's answer holds no system action and no project the person may open the settings of.
export const NON_ADMINS = [
  ['P', { username: 'p-admin', email: null, isAdmin: false }],
  ['M', { username: 'member', email: null, isAdmin: false }],
  ['N', { username: 'outsider', email: null, isAdmin: false }],
  ['D', { username: 'delegated', email: null, isAdmin: false }],
] as const

// Manage > Users, at its address and at the former one (redirected first). On the way to the refusal the settings menu
// reads the two lists whose rows carry the person's capabilities; those are permission reads, not a request of the screen.
export const USERS_URLS = ['/settings/manage/users', '/settings/system/users']
export const PERMISSION_LIST_READS = ['GET /api/v1/workspaces', 'GET /api/v1/projects?status=all']
export const USERS_READ = 'GET /api/v1/system/users'
// An administrator's overview reads the agent list once for the needs-attention part.
export const HUB_ADMIN_READ = ['GET /api/v1/system/agents']

function users(): SystemUsersResponse {
  return {
    summary: { total: 1, active: 1, invited: 0, disabled: 0, admins: 1, tfa_missing: 0, tfa_enabled: 1, no_workspace: 0 },
    workspaces: [],
    users: [
      { user_id: 'u1', username: 'admin', email: 'admin@flowgate.local', is_admin: true, state: 'active', tfa_enabled: true, workspaces: [], last_login_at: null, created_at: '2026-03-02T00:00:00+00:00' },
    ],
  } as SystemUsersResponse
}

let messagesRegistered = false

/** A signed-in browser at the app root whose /auth/me answer is held until the test releases it; the other reads are answered. */
export async function startSession() {
  if (!messagesRegistered) {
    registerAppMessages(i18n)
    messagesRegistered = true
  }
  i18n.global.locale.value = 'ko'
  signedIn()
  const me = apiFake.hold()
  apiFake.on('GET /auth/me', me.reply)
  // The workspace list read is refused, so the menu reads only the project list.
  apiFake.on('GET /api/v1/workspaces', serverError())
  apiFake.on('GET /api/v1/projects', (request: RecordedRequest) => apiFake.ok(
    request.query.status === 'all'
      ? { projects: [{ project_id: 'p1', project_name: 'Alpha', description: null, is_active: 1, modules: [] }] }
      : { projects: [] },
  ))
  apiFake.on('GET /api/v1/system/users', apiFake.ok(users()))
  apiFake.on('GET /api/v1/system/storage-root', apiFake.ok({ project_id: null, configured_value: null, project_override: null, effective_value: '/srv/flowgate', effective_source: 'default', env_override: false }))
  apiFake.on('GET /api/v1/system/settings', apiFake.ok({ settings: [
    { setting_key: 'ai_repeat_count_max', setting_value: '3', value_type: 'integer' },
    { setting_key: 'scratch_ttl_unit', setting_value: 'day', value_type: 'string' },
    { setting_key: 'scratch_ttl_value', setting_value: '7', value_type: 'integer' },
  ] }))
  apiFake.on(STARTUP_ROUTE, apiFake.ok(STARTUP_VIEW))
  apiFake.on('GET /api/v1/system/agents', apiFake.ok({ agents: [] }))
  apiFake.on('GET /api/v1/projects/p1/storage-root', apiFake.ok({ project_id: 'p1', configured_value: null, project_override: null, effective_value: '/srv/flowgate', effective_source: 'default', env_override: false }))
  apiFake.on('GET /api/v1/projects/p1/git/config', apiFake.ok({ ok: true, configured: false, config: null }))
  apiFake.on('GET /api/v1/projects/p1/settings', apiFake.ok({ project_id: 'p1', commit_message_mode: 'default', commit_message_style: '' }))
  window.history.replaceState({}, '', '/app/')
  await router.replace('/')
  return { me }
}

const Host = defineComponent({ render: () => h(RouterView) })

export function mountHost(realTeleport = false): VueWrapper {
  return mount(Host, {
    ...(realTeleport ? { attachTo: document.body } : {}),
    global: { plugins: [i18n, router], stubs: realTeleport ? undefined : { teleport: true } },
  }) as unknown as VueWrapper
}

/** Direct entry or refresh: the browser already shows the URL and the router resolves it. */
export async function enterDirectly(url: string): Promise<VueWrapper> {
  window.history.replaceState({}, '', `/app${url}`)
  await router.replace(url)
  const w = mountHost()
  await settle()
  return w
}

export const shownUrl = () => window.location.pathname + window.location.search + window.location.hash
export const hrefs = (w: VueWrapper) => w.findAll('a[href]').map((a) => a.attributes('href') ?? '')

/** Every request sent so far as "METHOD path?query", without the menu's probe of the active projects. */
export function requestLines(): string[] {
  return apiFake.requests
    .filter((r) => !(r.method === 'GET' && r.path === '/api/v1/projects' && r.query.status === 'active'))
    .map((r) => `${r.method} ${r.path}${Object.keys(r.query).length ? `?${new URLSearchParams(r.query).toString()}` : ''}`)
}
export const settingsRequests = () => requestLines().filter((r) => r !== 'GET /auth/me' && !r.startsWith('GET /api/v1/me/capabilities'))

export async function waitForRoute(fullPath: string): Promise<void> {
  await waitUntil(() => router.currentRoute.value.fullPath === fullPath)
  await settle()
}

export function expectNoManagementDom(w: VueWrapper): void {
  expect(w.find('[data-panel="users"]').exists()).toBe(false)
  expect(w.find('[data-panel="system-general"]').exists()).toBe(false)
  expect(w.find('[data-panel="system-agents"]').exists()).toBe(false)
  expect(w.find('[data-card="all-projects"], [data-testid="all-projects"]').exists()).toBe(false)
  expect(w.find('[data-panel^="project-"]').exists()).toBe(false)
  expect(w.find('.settings-shell-view').exists()).toBe(false)
  expect(w.findAll('form, input, select, textarea, table').length).toBe(0)
}

export function expectNoRetiredOrInertEntries(w: VueWrapper): void {
  for (const href of hrefs(w)) {
    expect(href).not.toMatch(/\/settings\/(workspaces|system\/security)/)
  }
  expect(w.find('[data-scope-card="workspace"], [data-scope="workspace"]').exists()).toBe(false)
  for (const key of ['storage', 'environment', 'logs', 'security', 'info', 'workspace']) {
    expect(w.find(`[data-subnav="${key}"]`).exists()).toBe(false)
  }
  expect(w.find('.disabled, [aria-disabled="true"], button[disabled]').exists()).toBe(false)
  expect(w.text()).not.toContain('준비 중')
}

/** A refused Users screen: nothing but the permission list reads went out, and never GET /system/users. */
export function expectOnlyPermissionListReads(requests: readonly string[]): void {
  expect(requests.filter((r) => !PERMISSION_LIST_READS.includes(r))).toEqual([])
  expect(requests).not.toContain(USERS_READ)
}
