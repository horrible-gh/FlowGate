// Starts the real /app entry (src/app/main.ts) the way a browser does, with a server whose /auth/me answer the test controls.
import type { Router } from 'vue-router'
import { expect, vi } from 'vitest'
import type { SystemUsersResponse } from '@/features/settings/types'
import { apiFake, type Hold } from '@testkit/network/apiFake'
import { serverError } from '@testkit/network/httpErrors'
import { SYSTEM_ACTIONS, wireBlock } from '@testkit/seed/shared/permissions/capabilities'
import type { FakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

/** The access token a returning visitor still has in the tab. */
export const STORED_TOKEN = 'token-bootstrap'

export function storeToken(): void {
  sessionStorage.setItem('fg_access_token', STORED_TOKEN)
}

/** What /auth/me sends for a system administrator: every system action allowed. */
export const ADMIN_ME = {
  username: 'admin',
  email: 'admin@flowgate.local',
  is_admin: true,
  capabilities: wireBlock(SYSTEM_ACTIONS, 'system_admin'),
}

/** What /auth/me sends for a person without any system action. */
export const MEMBER_ME = {
  username: 'p-admin',
  email: null,
  is_admin: false,
  capabilities: wireBlock(SYSTEM_ACTIONS, null, Object.fromEntries(SYSTEM_ACTIONS.map((action) => [action, { reason: 'system_admin_only' }]))),
}

/** The settings menu reads the lists whose rows carry the person's permissions: permission reads, not a screen's request. */
export const PERMISSION_LIST_READS = ['GET /api/v1/workspaces', 'GET /api/v1/projects?status=all']

const ALPHA = { project_id: 'p1', project_name: 'Alpha', description: null, is_active: 1, modules: [] }

function users(): SystemUsersResponse {
  return {
    summary: { total: 1, active: 1, invited: 0, disabled: 0, admins: 1, tfa_missing: 0, tfa_enabled: 1, no_workspace: 0 },
    workspaces: [],
    users: [
      { user_id: 'u1', username: 'admin', email: 'admin@flowgate.local', is_admin: true, state: 'active', tfa_enabled: true, workspaces: [], last_login_at: null, created_at: '2026-03-02T00:00:00+00:00' },
    ],
  }
}

/**
 * The server for a page start: `GET /auth/me` waits until the test releases it (`me`), the settings screens' reads are
 * answered, and any other request gets a 500 (and stays in `apiFake.requests`).
 */
export function serveStartup(): { me: Hold } {
  apiFake.on('* /*', serverError())
  const me = apiFake.hold()
  apiFake.on('GET /auth/me', me.reply)
  apiFake.on('GET /api/v1/projects', (request) => {
    if (request.query.status === 'active') return apiFake.ok({ projects: [] })
    if (request.query.status === 'all') return apiFake.ok({ projects: [ALPHA] })
    return serverError()
  })
  apiFake.on('GET /api/v1/system/users', apiFake.ok(users()))
  apiFake.on('GET /api/v1/system/agents', apiFake.ok({ agents: [] }))
  apiFake.on('GET /api/v1/projects/p1/storage-root', apiFake.ok({
    project_id: 'p1', configured_value: null, project_override: null, effective_value: '/srv/flowgate', effective_source: 'default', env_override: false,
  }))
  apiFake.on('GET /api/v1/projects/p1/git/config', apiFake.ok({ ok: true, configured: false, config: null }))
  apiFake.on('GET /api/v1/projects/p1/settings', apiFake.ok({ project_id: 'p1', commit_message_mode: 'default', commit_message_style: '' }))
  return { me }
}

/** Loads the modules a start needs, so the first case does not pay for compiling them. */
export async function warmApp(): Promise<void> {
  await Promise.all([import('@/app/App.vue'), import('@/app/router/index')])
}

/** The lazily loaded screens a start can end on, by the name a test asks for. */
const SCREEN_MODULES = {
  hub: () => import('@/features/settings/views/SettingsHubView.vue'),
  users: () => import('@/features/settings/views/SystemUsersView.vue'),
  agents: () => import('@/features/settings/views/SystemAgentSettingsView.vue'),
  projectLayout: () => import('@/features/settings/views/ProjectSettingsLayout.vue'),
  projectPaths: () => import('@/features/settings/views/ProjectPathsReadView.vue'),
  projectGit: () => import('@/features/settings/views/ProjectGitReadView.vue'),
}

export type StartScreen = keyof typeof SCREEN_MODULES

/**
 * Open `/app${url}` in a fresh page, as a direct entry or a browser refresh does. Resolves with the app's router.
 * `screens` are the lazily loaded screens the test expects to see: their modules are loaded into the page's fresh module
 * registry here, so the router's own load after the answer finds them ready and the test's wait counts only the render.
 */
export async function startApp(url: string, screens: readonly StartScreen[] = []): Promise<Router> {
  await openPage(`/app${url}`)
  await Promise.all(screens.map((screen) => SCREEN_MODULES[screen]()))
  return loadedRouter()
}

/** Open the page at the address the browser already has (a test that replaced `window.location`). */
export async function startAppHere(): Promise<void> {
  await openPage(null)
}

async function openPage(path: string | null): Promise<void> {
  vi.resetModules()
  const host = document.createElement('div')
  host.id = 'app'
  document.body.appendChild(host)
  if (path !== null) window.history.replaceState({}, '', path)
  await import('@/app/main')
  await settle()
}

async function loadedRouter(): Promise<Router> {
  return (await import('@/app/router/index')).default
}

/** Unmount whatever the start left on #app (the loading screen or the app). */
export function unmountStartedApp(): void {
  const host = document.querySelector('#app') as (Element & { __vue_app__?: { unmount: () => void } }) | null
  host?.__vue_app__?.unmount()
}

export const pageElement = (selector: string): Element | null => document.querySelector(selector)

export const locationPath = (): string => window.location.pathname + window.location.search + window.location.hash

/** The requests so far as "METHOD /path?query" lines. The project list the permission store reads is left out. */
export function requestLines(): string[] {
  return apiFake.requests
    .filter((request) => !(request.method === 'GET' && request.path === '/api/v1/projects' && request.query.status === 'active'))
    .map((request) => {
      const query = new URLSearchParams(request.query).toString()
      return `${request.method} ${request.path}${request.method === 'GET' && query ? `?${query}` : ''}`
    })
}

/** Requests an administrator settings screen or the project picker would make. */
export const managementRequests = (): string[] => requestLines().filter((line) => /\/(system|projects?|settings)(\/|\?|$)/.test(line.split(' ')[1] ?? ''))

const FORM_CONTROLS = ['form', 'input', 'select', 'textarea', 'table']
const controlsIn = (root: string) => document.querySelectorAll(FORM_CONTROLS.map((tag) => `${root} ${tag}`).join(', '))

/** The routed screen only: the App Shell's own Topbar has a search input of its own. */
export function expectNoManagementDom(): void {
  expect(pageElement('[data-panel="users"]')).toBeNull()
  expect(pageElement('[data-panel="system-agents"]')).toBeNull()
  expect(pageElement('[data-card="all-projects"], [data-testid="all-projects"]')).toBeNull()
  expect(pageElement('[data-panel^="project-"]')).toBeNull()
  expect(pageElement('.settings-shell-view')).toBeNull()
  expect(controlsIn('.gui-route-content')).toHaveLength(0)
}

/** While /auth/me is out: the neutral loading state only: no route, no shell, no view, no other request. */
export function expectStartupLoadingOnly(router: Router, url: string): void {
  const loading = pageElement('#app [data-testid="app-startup-loading"]')
  expect(loading).not.toBeNull()
  expect(loading!.querySelector('[role="status"]')).not.toBeNull()
  expect(loading!.textContent?.trim()).not.toBe('')
  expect(loading!.textContent).not.toContain('gui.common')
  expect(locationPath()).toBe(`/app${url}`)
  // The router has not resolved anything yet.
  expect(router.currentRoute.value.matched).toHaveLength(0)
  expect(pageElement('.gui-app-shell')).toBeNull()
  expect(pageElement('.settings-hub')).toBeNull()
  expectNoManagementDom()
  expect(controlsIn('#app')).toHaveLength(0)
  expect(requestLines()).toEqual(['GET /auth/me'])
}

/** Records whether an element matching `selector` was ever added to the page while it runs. */
export function watchFor(selector: string): { seen: () => boolean; stop: () => void } {
  let seen = document.querySelector(selector) !== null
  const observer = new MutationObserver(() => {
    if (!seen && document.querySelector(selector) !== null) seen = true
  })
  observer.observe(document.body, { childList: true, subtree: true })
  return { seen: () => seen, stop: () => observer.disconnect() }
}

/** Moves a fake clock forward in steps until `done()`, letting promise work run between steps. */
export async function advanceUntil(clock: FakeClock, done: () => boolean, stepMs = 500, limitMs = 60_000): Promise<void> {
  for (let waited = 0; !done() && waited < limitMs; waited += stepMs) {
    await clock.advance(stepMs)
    await settle()
  }
  expect(done()).toBe(true)
}
