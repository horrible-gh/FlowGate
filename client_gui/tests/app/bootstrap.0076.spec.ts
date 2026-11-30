import { flushPromises } from '@vue/test-utils'
import { SYSTEM_ACTIONS, wireBlock } from '../helpers/capabilities'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { Router } from 'vue-router'
import type { SystemUsersResponse } from '@/features/settings/types'

// (D, V03): the real start of /app. src/app/main.ts runs as the
// browser runs it (token recovery, /auth/me, router install, router.isReady, mount on #app).
// Only the transport (@shared/api) is replaced; it records every request and holds /auth/me
// until the test answers it, so "응답 전" is the state a direct entry or a refresh really shows.

type Deferred = { resolve: (value: unknown) => void; reject: (error: unknown) => void }

const net = vi.hoisted(() => ({
  requests: [] as string[],
  me: null as null | Deferred,
  users: null as unknown,
}))

vi.mock('@shared/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@shared/api')>()
  const record = (method: string) =>
    vi.fn(async (path: string, params?: Record<string, string>) => {
      const query = method === 'GET' && params && Object.keys(params).length ? `?${new URLSearchParams(params).toString()}` : ''
      // The settings menu asks which projects the person can see (capabilities) — not a settings request.
      if (method === 'GET' && path === '/api/v1/projects' && query === '?status=active') return { data: { projects: [] } }
      net.requests.push(`${method} ${path}${query}`)
      if (method === 'GET' && path === '/auth/me') {
        return new Promise((resolve, reject) => {
          net.me = { resolve, reject }
        })
      }
      if (method === 'GET' && path === '/api/v1/system/users') return { data: net.users }
      if (method === 'GET' && path === '/api/v1/system/agents') return { data: { agents: [] } }
      if (method === 'GET' && path === '/api/v1/projects' && query === '?status=all') {
        return { data: { projects: [{ project_id: 'p1', project_name: 'Alpha', description: null, is_active: 1, modules: [] }] } }
      }
      if (method === 'GET' && path === '/api/v1/projects/p1/storage-root') {
        return { data: { project_id: 'p1', configured_value: null, project_override: null, effective_value: '/srv/flowgate', effective_source: 'default', env_override: false } }
      }
      if (method === 'GET' && path === '/api/v1/projects/p1/git/config') return { data: { ok: true, configured: false, config: null } }
      throw Object.assign(new Error(`unexpected request in test: ${method} ${path}`), { response: { status: 500 } })
    })
  return {
    ...actual,
    ensureValidAccessToken: vi.fn(async () => true),
    startTokenAutoRefresh: vi.fn(),
    getRequest: record('GET'),
    postRequest: record('POST'),
    patchRequest: record('PATCH'),
    putRequest: record('PUT'),
    deleteRequest: record('DELETE'),
  }
})

// What the server sends in /auth/me (rbac/capabilities.py system block): an administrator can do every system action, P none.
const ADMIN_ME = { username: 'admin', email: 'admin@flowgate.local', is_admin: true, capabilities: wireBlock(SYSTEM_ACTIONS, 'system_admin') }
const P_ME = {
  username: 'p-admin', email: null, is_admin: false,
  capabilities: wireBlock(SYSTEM_ACTIONS, null, Object.fromEntries(SYSTEM_ACTIONS.map((a) => [a, { reason: 'system_admin_only' }]))),
}

// The former /settings/system/projects stays here: redirected, then judged like the new address.
const LOADING_URLS = ['/settings/system/agents', '/settings/project', '/settings/system/projects', '/settings/project/p1/paths', '/settings/project/p1/git']
// Manage › Users at its address and at the former one (redirected first) are checked on their own (see below).
const USERS_URLS = ['/settings/manage/users', '/settings/system/users']
// The settings menu reads the lists whose rows carry the person's capabilities: permission reads, not a screen's request.
const PERMISSION_LIST_READS = ['GET /api/v1/workspaces', 'GET /api/v1/projects?status=all']

function users(): SystemUsersResponse {
  return {
    summary: { total: 1, active: 1, invited: 0, disabled: 0, admins: 1, tfa_missing: 0, tfa_enabled: 1, no_workspace: 0 },
    workspaces: [],
    users: [
      { user_id: 'u1', username: 'admin', email: 'admin@flowgate.local', is_admin: true, state: 'active', tfa_enabled: true, workspaces: [], last_login_at: null, created_at: '2026-03-02T00:00:00+00:00' },
    ],
  }
}

const $ = (selector: string) => document.querySelector(selector)
const location = () => window.location.pathname + window.location.search + window.location.hash
// Requests an administrator settings screen or the project picker would make.
const managementRequests = () => net.requests.filter((r) => /\/(system|projects?|settings)(\/|\?|$)/.test(r.split(' ')[1] ?? ''))

const FORM_CONTROLS = ['form', 'input', 'select', 'textarea', 'table']
const controlsIn = (root: string) => document.querySelectorAll(FORM_CONTROLS.map((tag) => `${root} ${tag}`).join(', '))

// The routed screen only: the App Shell's own Topbar has a search input of its own.
function expectNoManagementDom(): void {
  expect($('[data-panel="users"]')).toBeNull()
  expect($('[data-panel="system-agents"]')).toBeNull()
  expect($('[data-card="all-projects"], [data-testid="all-projects"]')).toBeNull()
  expect($('[data-panel^="project-"]')).toBeNull()
  expect($('.settings-shell-view')).toBeNull()
  expect(controlsIn('.gui-route-content')).toHaveLength(0)
}

/** Records whether an element matching `selector` was ever added to the page while it runs. */
function watchFor(selector: string): { seen: () => boolean; stop: () => void } {
  let seen = document.querySelector(selector) !== null
  const observer = new MutationObserver(() => {
    if (!seen && document.querySelector(selector) !== null) seen = true
  })
  observer.observe(document.body, { childList: true, subtree: true })
  return { seen: () => seen, stop: () => observer.disconnect() }
}

async function waitUntil(done: () => boolean): Promise<void> {
  for (let i = 0; i < 400 && !done(); i += 1) {
    await new Promise((resolve) => setTimeout(resolve, 10))
    await flushPromises()
  }
  await flushPromises()
}

/** Open `/app${url}` in a fresh page: a direct entry or a browser refresh. */
async function startApp(url: string): Promise<Router> {
  vi.resetModules()
  document.body.innerHTML = '<div id="app"></div>'
  window.history.replaceState({}, '', `/app${url}`)
  await import('@/app/main')
  const router = (await import('@/app/router/index')).default
  await flushPromises()
  return router
}

/** While /auth/me is out: the neutral loading state only — no route, no shell, no view, no other request. */
function expectStartupLoadingOnly(router: Router, url: string): void {
  const loading = $('#app [data-testid="app-startup-loading"]')
  expect(loading).not.toBeNull()
  expect(loading!.querySelector('[role="status"]')).not.toBeNull()
  expect(loading!.textContent?.trim()).not.toBe('')
  expect(loading!.textContent).not.toContain('gui.common')
  expect(location()).toBe(`/app${url}`)
  expect(router.currentRoute.value.matched).toHaveLength(0) // the router has not resolved anything yet
  expect($('.gui-app-shell')).toBeNull()
  expect($('.settings-hub')).toBeNull()
  expectNoManagementDom()
  expect(controlsIn('#app')).toHaveLength(0)
  expect(net.requests).toEqual(['GET /auth/me'])
}

beforeEach(() => {
  sessionStorage.clear()
  delete window.__accessToken__
  sessionStorage.setItem('fg_access_token', 'token-bootstrap-0076')
  net.requests.length = 0
  net.me = null
  net.users = users()
})

afterEach(() => {
  const host = $('#app') as (Element & { __vue_app__?: { unmount: () => void } }) | null
  host?.__vue_app__?.unmount()
  document.body.innerHTML = ''
  sessionStorage.clear()
  delete window.__accessToken__
})

describe('V03 실제 초기 진입 — main.ts shows a neutral loading state until /auth/me answers', () => {
  it.each(LOADING_URLS)('%s, answer P → overview with the 접근 불가 notice; no system/project request', async (url) => {
    const router = await startApp(url)
    expectStartupLoadingOnly(router, url)

    net.me!.resolve({ data: P_ME })
    await waitUntil(() => $('.settings-hub') !== null)
    expect(router.currentRoute.value.fullPath).toBe('/settings')
    expect(location()).toBe('/app/settings')
    expect($('[data-testid="app-startup-loading"]')).toBeNull()
    expect($('.gui-app-shell .settings-hub')).not.toBeNull()
    expect($('[data-testid="settings-access-notice"]')).not.toBeNull()
    expectNoManagementDom()
    expect(managementRequests()).toEqual([])
  // The first dynamic import compiles the full app on the Self-check host. Give that
  // setup time to finish so an abandoned bootstrap cannot leak into the next case.
  }, 60000)

  // Two separate checks. Before the answer: the startup loading state and GET /auth/me only. After the refusal:
  // the overview with the notice, the Users view was never mounted, and GET /system/users was never sent; the
  // permission list reads of the settings menu are allowed.
  it.each(USERS_URLS)('%s, answer P → overview with the 접근 불가 notice; the Users view never mounts, no /system/users', async (url) => {
    const router = await startApp(url)
    expectStartupLoadingOnly(router, url)

    const usersView = watchFor('[data-panel="users"]')
    net.me!.resolve({ data: P_ME })
    await waitUntil(() => $('.settings-hub') !== null)
    usersView.stop()
    expect(router.currentRoute.value.fullPath).toBe('/settings')
    expect(location()).toBe('/app/settings')
    expect($('[data-testid="app-startup-loading"]')).toBeNull()
    expect($('.gui-app-shell .settings-hub')).not.toBeNull()
    expect($('[data-testid="settings-access-notice"]')).not.toBeNull()
    expect(usersView.seen()).toBe(false)
    expectNoManagementDom()
    expect(managementRequests().filter((r) => !PERMISSION_LIST_READS.includes(r))).toEqual([])
    expect(net.requests).not.toContain('GET /api/v1/system/users')
  }, 60000)

  it('/settings/manage/users, answer A → the view mounts and starts its GET only after the answer', async () => {
    const router = await startApp('/settings/manage/users')
    expectStartupLoadingOnly(router, '/settings/manage/users')

    net.me!.resolve({ data: ADMIN_ME })
    await waitUntil(() => $('[data-panel="users"]') !== null)
    expect(router.currentRoute.value.fullPath).toBe('/settings/manage/users')
    expect(location()).toBe('/app/settings/manage/users')
    expect($('[data-testid="app-startup-loading"]')).toBeNull()
    expect($('.gui-app-shell [data-panel="users"]')).not.toBeNull()
    expect(net.requests[0]).toBe('GET /auth/me')
    // Besides the permission list reads of the settings menu: the view's one GET.
    expect(managementRequests().filter((r) => !PERMISSION_LIST_READS.includes(r))).toEqual(['GET /api/v1/system/users'])
  }, 15000)

  // flowgate.v02.0076 T#4 registered System Agent: like 사용자, its view and its one GET start only now.
  it('/settings/system/agents, answer A → the view mounts and starts its GET only after the answer', async () => {
    const router = await startApp('/settings/system/agents')
    expectStartupLoadingOnly(router, '/settings/system/agents')

    net.me!.resolve({ data: ADMIN_ME })
    await waitUntil(() => $('[data-panel="system-agents"]') !== null)
    expect(router.currentRoute.value.fullPath).toBe('/settings/system/agents')
    expect(location()).toBe('/app/settings/system/agents')
    expect($('[data-testid="app-startup-loading"]')).toBeNull()
    expect($('.gui-app-shell [data-panel="system-agents"]')).not.toBeNull()
    expect(net.requests[0]).toBe('GET /auth/me')
    expect(managementRequests()).toEqual(['GET /api/v1/system/agents'])
  }, 15000)

  // flowgate.v02.0076 T#5 registered 전체 프로젝트 and the 프로젝트 sections: the same rule — the view,
  // the project list GET and then that project's one GET start only after the answer.
  it.each([
    // the former address opens the project selection, where an administrator sees the all-projects table
    // the all-projects table now lives on the project selection (former System > All projects screen)
    ['/settings/project', '[data-card="all-projects"]', ['GET /api/v1/projects?status=all'], '/settings/project'],
    ['/settings/system/projects', '[data-card="all-projects"]', ['GET /api/v1/projects?status=all'], '/settings/project'],
    ['/settings/project/p1/paths', '[data-panel="project-paths"]', ['GET /api/v1/projects?status=all', 'GET /api/v1/projects/p1/storage-root'], '/settings/project/p1/paths'],
    ['/settings/project/p1/git', '[data-panel="project-git"]', ['GET /api/v1/projects?status=all', 'GET /api/v1/projects/p1/git/config'], '/settings/project/p1/git'],
  ])('%s, answer A → the view mounts and starts its GETs only after the answer', async (url, panel, calls, shown) => {
    const router = await startApp(url)
    expectStartupLoadingOnly(router, url)

    net.me!.resolve({ data: ADMIN_ME })
    await waitUntil(() => $(panel) !== null)
    expect(router.currentRoute.value.fullPath).toBe(shown)
    expect(location()).toBe(`/app${shown}`)
    expect($('[data-testid="app-startup-loading"]')).toBeNull()
    expect($(`.gui-app-shell ${panel}`)).not.toBeNull()
    expect(net.requests[0]).toBe('GET /auth/me')
    expect(managementRequests()).toEqual(calls)
  }, 15000)

  it('outside /settings the requested URL is kept as before (/projects?tab=x)', async () => {
    const router = await startApp('/projects?tab=x')
    expectStartupLoadingOnly(router, '/projects?tab=x')

    net.me!.resolve({ data: ADMIN_ME })
    await waitUntil(() => $('.gui-app-shell') !== null)
    expect(router.currentRoute.value.fullPath).toBe('/projects?tab=x')
    expect(location()).toBe('/app/projects?tab=x')
    expect($('[data-testid="app-startup-loading"]')).toBeNull()
  }, 15000)
})

// B2: F5 while the server restarts — /auth/me fails without a verdict (network
// error, 5xx). The session may be valid, so the access token stays, the app opens on the requested
// URL instead of /login, and /auth/me is asked again in the background.
describe('bootstrap without a verdict keeps the session (v02gui.0017 B2)', () => {
  it('a network error on /auth/me keeps the token, opens the app and asks again', async () => {
    const router = await startApp('/projects?tab=x')
    expectStartupLoadingOnly(router, '/projects?tab=x')

    net.me!.reject(Object.assign(new Error('Network Error'), { code: 'ERR_NETWORK' }))
    await waitUntil(() => $('.gui-app-shell') !== null)
    expect(location()).toBe('/app/projects?tab=x')
    expect(router.currentRoute.value.fullPath).toBe('/projects?tab=x')
    expect(sessionStorage.getItem('fg_access_token')).toBe('token-bootstrap-0076')
    expect(window.__accessToken__).toBe('token-bootstrap-0076')

    // The background re-ask (first one after ~2s) — answered, it stops.
    const firstMe = net.me
    await waitUntil(() => net.me !== firstMe)
    expect(net.requests.filter((r) => r === 'GET /auth/me')).toHaveLength(2)
    net.me!.resolve({ data: ADMIN_ME })
    await flushPromises()
  }, 15000)
})

describe('login redirect contract is unchanged', () => {
  const realLocation = window.location
  let redirectedTo = ''

  // jsdom cannot leave the page, so window.location becomes a plain object that records the
  // guard's `location.href = '/login?...'` (same technique as tests/core/router.guard.spec.ts).
  // It keeps protocol/host so createWebHistory still writes same-origin history entries.
  function fakeLocation(url: string): void {
    redirectedTo = ''
    const fake = {
      protocol: realLocation.protocol,
      host: realLocation.host,
      pathname: `/app${url}`,
      search: '',
      hash: '',
      get href() {
        return redirectedTo
      },
      set href(value: string) {
        redirectedTo = value
      },
    }
    delete (window as unknown as { location?: unknown }).location
    ;(window as unknown as { location: unknown }).location = fake
  }

  async function startWithFakeLocation(url: string): Promise<void> {
    fakeLocation(url)
    vi.resetModules()
    document.body.innerHTML = '<div id="app"></div>'
    await import('@/app/main')
    await flushPromises()
  }

  afterEach(() => {
    delete (window as unknown as { location?: unknown }).location
    ;(window as unknown as { location: Location }).location = realLocation
  })

  it('an invalid stored token: loading while /auth/me is out, then /login?next=… and nothing mounts', async () => {
    await startWithFakeLocation('/settings/manage/users')
    expect($('#app [data-testid="app-startup-loading"]')).not.toBeNull()
    expect(net.requests).toEqual(['GET /auth/me'])

    net.me!.reject(Object.assign(new Error('401'), { response: { status: 401 } }))
    await waitUntil(() => redirectedTo !== '')
    expect(redirectedTo).toBe(`/login?next=${encodeURIComponent('/app/settings/manage/users')}`)
    expect(sessionStorage.getItem('fg_access_token')).toBeNull()
    expect(window.__accessToken__).toBeUndefined()
    expect($('.gui-app-shell')).toBeNull()
    expectNoManagementDom()
    expect(net.requests).toEqual(['GET /auth/me'])
  }, 15000)

  it('no stored token: no /auth/me, no loading state, straight to /login?next=…', async () => {
    sessionStorage.clear()
    await startWithFakeLocation('/settings/manage/users')
    await waitUntil(() => redirectedTo !== '')
    expect(redirectedTo).toBe(`/login?next=${encodeURIComponent('/app/settings/manage/users')}`)
    expect($('[data-testid="app-startup-loading"]')).toBeNull()
    expect($('.gui-app-shell')).toBeNull()
    expect(net.requests).toEqual([])
  }, 15000)
})
