import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { SYSTEM_ACTIONS, WORKSPACE_ACTIONS, wireBlock } from '../helpers/capabilities'

// flowgate.v02test.0090 F90-28 (0054-T): entering /app/designer as a system administrator sent /auth/me, ui-settings and
// workspaces over and over (211 requests in 10 s). This is the whole entry as the browser runs it: src/app/main.ts
// (token, /auth/me, router, mount on #app) with nothing mocked, the real router on /app/designer, the real App.vue, the real shared/api.ts
// (axios instance and interceptors, so every request reports itself leaving exactly as in the app).
// Only the network under axios is replaced: XMLHttpRequest answers like the server 5 ms later. /auth/me, workspaces and
// ui-settings get the server's shapes (auth_api.me, rbac/capabilities.py); every other path answers 404.
// Each role is watched for 10 real seconds after the Designer is on screen; every request since the entry is counted per path.

type Role = 'system_admin' | 'project_manager' | 'viewer'

const net = vi.hoisted(() => ({
  role: 'system_admin' as 'system_admin' | 'project_manager' | 'viewer',
  calls: [] as string[],
}))

// No vi.mock here on purpose: vi.resetModules() keeps mocked modules, so a mocked @shared/api would hand every new
// app instance the first instance's api.ts and request signal, and the permission refresh would never reach the store
// the screen reads. With no refresh token stored, main.ts's token timer schedules nothing.

const refusedAll = (actions: readonly string[], reason: string) => Object.fromEntries(actions.map((a) => [a, { reason }]))

function meFor(role: Role) {
  const admin = role === 'system_admin'
  const projectRole = role === 'project_manager' ? 'role_project_manager' : 'role_viewer'
  return {
    username: admin ? 'admin' : role === 'project_manager' ? 'pm1128' : 'viewer1128',
    email: null,
    is_admin: admin,
    capabilities: admin
      ? wireBlock(SYSTEM_ACTIONS, 'system_admin')
      : wireBlock(SYSTEM_ACTIONS, null, refusedAll(SYSTEM_ACTIONS, 'system_admin_only')),
    teams: [],
    projects: admin
      ? [{ project_id: 'opa1128', role: 'role_project_manager', sources: ['system_admin'], grants: {} }]
      : [{ project_id: 'opa1128', role: projectRole, sources: ['direct'], grants: { direct: projectRole } }],
  }
}

function workspacesFor(role: Role) {
  const admin = role === 'system_admin'
  const refused = admin ? {} : { 'workspace.project.create': { reason: 'role_limit' } }
  return {
    workspaces: [{ workspace_id: 'ws_default', is_default: true, capabilities: wireBlock(WORKSPACE_ACTIONS, admin ? 'admin' : 'member', refused) }],
  }
}

function answer(method: string, path: string): { status: number; body: unknown } {
  if (method === 'GET' && path === '/auth/me') return { status: 200, body: meFor(net.role) }
  if (method === 'GET' && path === '/api/v1/workspaces') return { status: 200, body: workspacesFor(net.role) }
  if (method === 'GET' && path === '/api/v1/me/ui-settings') return { status: 200, body: { settings: { designer_taskbar_style: 'modern' } } }
  return { status: 404, body: { detail: 'not_found' } }
}

const realSetTimeout = globalThis.setTimeout

/** The server under axios: records `METHOD /path` and answers 5 ms later. */
class ServerXHR {
  readyState = 0
  status = 0
  statusText = ''
  responseText = ''
  response: unknown = ''
  responseType = ''
  responseURL = ''
  timeout = 0
  withCredentials = false
  upload = { addEventListener() {}, removeEventListener() {} }
  onloadend: null | (() => void) = null
  onreadystatechange: null | (() => void) = null
  onerror: null | ((e: unknown) => void) = null
  onabort: null | (() => void) = null
  ontimeout: null | (() => void) = null
  private method = 'GET'
  private url = ''
  private aborted = false

  open(method: string, url: string | URL) {
    this.method = String(method).toUpperCase()
    this.url = String(url)
    this.readyState = 1
  }
  setRequestHeader() {}
  addEventListener() {}
  removeEventListener() {}
  getAllResponseHeaders() { return 'content-type: application/json\r\n' }
  abort() { this.aborted = true }
  send() {
    const path = new URL(this.url, 'http://127.0.0.1:8088').pathname.replace(/^\/flowgate/, '')
    net.calls.push(`${this.method} ${path}`)
    realSetTimeout(() => {
      if (this.aborted) return
      const { status, body } = answer(this.method, path)
      this.status = status
      this.statusText = status === 200 ? 'OK' : 'Not Found'
      this.responseText = JSON.stringify(body)
      this.response = this.responseText
      this.responseURL = this.url
      this.readyState = 4
      this.onreadystatechange?.()
      this.onloadend?.()
    }, 5)
  }
}

const count = (path: string) => net.calls.filter((c) => c === `GET ${path}`).length
const counts = () => ({ me: count('/auth/me'), uiSettings: count('/api/v1/me/ui-settings'), workspaces: count('/api/v1/workspaces') })
const wait = (ms: number) => new Promise<void>((resolve) => realSetTimeout(resolve, ms))
const $ = (selector: string) => document.querySelector(selector)

function byPath(): Record<string, number> {
  const out: Record<string, number> = {}
  for (const c of net.calls) out[c] = (out[c] ?? 0) + 1
  return out
}

beforeEach(() => {
  // After tests/setup/blockNetwork.ts has put its blocker in place: this test's server takes its spot.
  globalThis.XMLHttpRequest = ServerXHR as unknown as typeof XMLHttpRequest
  net.calls.length = 0
  sessionStorage.clear()
  localStorage.clear()
  delete window.__accessToken__
  sessionStorage.setItem('fg_access_token', 'token-designer-0090')
})

afterEach(() => {
  const host = $('#app') as (Element & { __vue_app__?: { unmount: () => void } }) | null
  host?.__vue_app__?.unmount()
  document.body.innerHTML = ''
  sessionStorage.clear()
  delete window.__accessToken__
})

describe('/app/designer entry: 10 s of requests per role (0054-T)', () => {
  it.each<Role>(['system_admin', 'project_manager', 'viewer'])('role=%s: /auth/me, ui-settings and workspaces end at 1~2 each in 10 s', async (role) => {
    net.role = role
    vi.resetModules()
    document.body.innerHTML = '<div id="app"></div>'
    window.history.replaceState({}, '', '/app/designer')
    const started = Date.now()
    await import('@/app/main')
    const router = (await import('@/app/router/index')).default
    const { useCurrentUser } = await import('@/core/auth/currentUser')
    const { systemCan, newProjectDecision } = await import('@shared/permissions/capabilities')
    const { modelessStyle } = await import('@/core/overlay/modelessRegistry')

    // The first import compiles the whole app on the test host, which a browser does not do. So the 10 s window
    // starts when the Designer is on screen; every request since the entry (bootstrap /auth/me included) counts.
    while ($('[data-test="designer-shell"]') === null && Date.now() - started < 25_000) await wait(20)
    const shown = Date.now()
    while (Date.now() - shown < 10_000) await wait(100)
    const atTen = counts()
    const paths = byPath()
    console.log(`[0090-entry] role=${role} shell_after_ms=${shown - started} watched_ms=${Date.now() - shown} counts=${JSON.stringify(atTen)} total=${net.calls.length} by_path=${JSON.stringify(paths)}`)

    // The screen is the Designer for every role.
    expect(router.currentRoute.value.name).toBe('designer')
    expect(window.location.pathname).toBe('/app/designer')
    expect($('.gui-app-shell [data-test="designer-shell"]')).not.toBeNull()
    expect($('[data-test="designer-taskbar"]')).not.toBeNull()
    expect(modelessStyle.value).toBe('modern')

    // Who is signed in and what they may do, unchanged per role.
    expect(useCurrentUser().user.value?.username).toBe(meFor(role).username)
    expect(useCurrentUser().user.value?.isAdmin).toBe(role === 'system_admin')
    expect(systemCan('system.settings.manage')).toBe(role === 'system_admin')
    expect(systemCan('system.user.read')).toBe(role === 'system_admin')
    expect(newProjectDecision().allowed).toBe(role === 'system_admin')

    for (const value of Object.values(atTen)) {
      expect(value).toBeGreaterThanOrEqual(1)
      expect(value).toBeLessThanOrEqual(2)
    }
  }, 45_000)
})
