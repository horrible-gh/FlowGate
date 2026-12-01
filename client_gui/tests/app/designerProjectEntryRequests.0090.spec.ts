import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { PROJECT_ACTIONS, SYSTEM_ACTIONS, WORKSPACE_ACTIONS, wireBlock } from '../helpers/capabilities'

// flowgate.v02test.0090 F90-28 (0054-T), the state of the first report: the person is in the workspace
// "OPUS RBAC 1128" and has opened the project opa1128 in the Designer (F90 chat seq 181). The whole app runs as in the
// browser: src/app/main.ts with nothing mocked, the real router on /app/designer, the real App.vue, Designer, taskbar,
// project window and shared/api.ts. Only what lies under the app is replaced: XMLHttpRequest answers like the server 5 ms
// later (auth_api.me, rbac/capabilities.py, deploy SQL 214 role rows); EventSource and fetch stay open and silent.
// Per role: enter /app/designer, open the project window from the taskbar, read [New project], open opa1128 with the
// row's [Open], then watch 10 real seconds. Afterwards the screen is read: the permission note over the Designer, the
// user in the header, and the settings overview (the System card is the system administrator's menu).
// rev.6: the bell's 5 s poll no longer starts permission rounds, so the open project meets 1~2 each (asserted below).

type Role = 'system_admin' | 'project_manager' | 'viewer'

const net = vi.hoisted(() => ({
  role: 'system_admin' as 'system_admin' | 'project_manager' | 'viewer',
  calls: [] as { at: number; call: string }[],
  streams: [] as string[],
  fetches: [] as string[],
}))

// No vi.mock on purpose (see designerEntryRequests.0090.spec.ts): vi.resetModules() keeps mocked modules.

const PROJECT = 'opa1128'
const WORKSPACE = { workspace_id: 'ws_opus_rbac_1128', name: 'OPUS RBAC 1128' }
const refusedAll = (actions: readonly string[], reason: string) => Object.fromEntries(actions.map((a) => [a, { reason }]))
// deploy SQL 214: role_viewer holds exactly these six project actions.
const VIEWER_HOLDS = ['project.view', 'project.document.read', 'project.group.read', 'project.git.read', 'project.settings.read', 'project.member.read']

function projectBlock(role: Role) {
  if (role === 'viewer') {
    return wireBlock(PROJECT_ACTIONS, 'role_viewer', refusedAll(PROJECT_ACTIONS.filter((a) => !VIEWER_HOLDS.includes(a)), 'role_limit'))
  }
  // 프로젝트 관리자 = role_admin on the project; a system administrator holds every action.
  return wireBlock(PROJECT_ACTIONS, 'role_admin')
}

function meFor(role: Role) {
  const admin = role === 'system_admin'
  const projectRole = role === 'project_manager' ? 'role_admin' : 'role_viewer'
  return {
    username: admin ? 'admin' : role === 'project_manager' ? 'pm1128' : 'viewer1128',
    email: null,
    is_admin: admin,
    capabilities: admin
      ? wireBlock(SYSTEM_ACTIONS, 'system_admin')
      : wireBlock(SYSTEM_ACTIONS, null, refusedAll(SYSTEM_ACTIONS, 'system_admin_only')),
    teams: [],
    projects: admin
      ? [{ project_id: PROJECT, role: 'role_admin', sources: ['system_admin'], grants: {} }]
      : [{ project_id: PROJECT, role: projectRole, sources: ['direct'], grants: { direct: projectRole } }],
  }
}

function workspacesFor(role: Role) {
  const admin = role === 'system_admin'
  const refused = admin ? {} : { 'workspace.project.create': { reason: 'role_limit' }, 'workspace.admin': { reason: 'role_limit' }, 'workspace.member.manage': { reason: 'role_limit' }, 'workspace.team.manage': { reason: 'role_limit' } }
  return { workspaces: [{ ...WORKSPACE, is_default: true, capabilities: wireBlock(WORKSPACE_ACTIONS, admin ? 'admin' : 'member', refused) }] }
}

function answer(method: string, path: string): { status: number; body: unknown } {
  const role = net.role
  if (method !== 'GET') return { status: 404, body: { detail: 'not_found' } }
  if (path === '/auth/me') return { status: 200, body: meFor(role) }
  if (path === '/api/v1/workspaces') return { status: 200, body: workspacesFor(role) }
  if (path === '/api/v1/me/ui-settings') return { status: 200, body: { settings: { designer_taskbar_style: 'modern' } } }
  if (path === '/api/v1/projects') {
    return { status: 200, body: { projects: [{ project_id: PROJECT, project_name: PROJECT, description: WORKSPACE.name, is_active: 1, workspace_id: WORKSPACE.workspace_id, modules: [], capabilities: projectBlock(role) }] } }
  }
  if (path === `/api/v1/projects/${PROJECT}/capabilities`) return { status: 200, body: { capabilities: projectBlock(role) } }
  if (path === `/api/v1/projects/${PROJECT}/groups/tree`) {
    return { status: 200, body: { data: { nodes: [{ id: `project:${PROJECT}`, parent_id: null, node_type: 'project', label: PROJECT, type_code: null, number: null, filename: null, has_md: false, md_path: null }] } } }
  }
  if (path === `/api/v1/projects/${PROJECT}/git/status`) {
    return { status: 200, body: { ok: true, status: { enabled: true, base_branch: 'v0.2', base_branch_configured: true, slots: [] } } }
  }
  if (path === '/api/v1/ai-invoke/active') return { status: 200, body: { ok: true, active: false } }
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
    net.calls.push({ at: Date.now(), call: `${this.method} ${path}` })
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

/** The project event stream: connected, never opens, never sends (the server holds it open). */
class SilentEventSource {
  readyState = 0
  onopen: null | (() => void) = null
  onmessage: null | (() => void) = null
  onerror: null | (() => void) = null
  constructor(url: string | URL) { net.streams.push(new URL(String(url), 'http://127.0.0.1:8088').pathname) }
  addEventListener() {}
  removeEventListener() {}
  close() { this.readyState = 2 }
}

const count = (path: string, since = 0) => net.calls.filter((c) => c.at >= since && c.call === `GET ${path}`).length
const counts = (since = 0) => ({ me: count('/auth/me', since), uiSettings: count('/api/v1/me/ui-settings', since), workspaces: count('/api/v1/workspaces', since) })
const wait = (ms: number) => new Promise<void>((resolve) => realSetTimeout(resolve, ms))
const $ = (selector: string) => document.querySelector(selector)
async function until(test: () => boolean, ms: number) {
  const start = Date.now()
  while (!test() && Date.now() - start < ms) await wait(20)
  return test()
}
function byPath(since = 0): Record<string, number> {
  const out: Record<string, number> = {}
  for (const c of net.calls) if (c.at >= since) out[c.call] = (out[c.call] ?? 0) + 1
  return out
}
/** When each of the three paths left, in ms after `zero` (shows whether they keep coming or stop). */
function timeline(zero: number) {
  return net.calls.filter((c) => c.at >= zero && /\/auth\/me$|\/ui-settings$|\/api\/v1\/workspaces$/.test(c.call))
    .map((c) => `${c.at - zero}:${c.call.replace('GET ', '').replace('/api/v1/', '')}`)
}

beforeEach(() => {
  globalThis.XMLHttpRequest = ServerXHR as unknown as typeof XMLHttpRequest
  globalThis.EventSource = SilentEventSource as unknown as typeof EventSource
  globalThis.fetch = ((input: RequestInfo | URL) => {
    net.fetches.push(String(input instanceof Request ? input.url : input))
    return new Promise<Response>(() => {})
  }) as typeof fetch
  net.calls.length = 0
  net.streams.length = 0
  net.fetches.length = 0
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
  localStorage.clear()
  delete window.__accessToken__
})

describe('/app/designer with workspace OPUS RBAC 1128 and project opa1128 open: 10 s of requests and the screen per role (0054-T)', () => {
  it.each<Role>(['system_admin', 'project_manager', 'viewer'])('role=%s', async (role) => {
    net.role = role
    vi.resetModules()
    document.body.innerHTML = '<div id="app"></div>'
    window.history.replaceState({}, '', '/app/designer')
    const started = Date.now()
    await import('@/app/main')
    const router = (await import('@/app/router/index')).default
    const { useProjectStore } = await import('@/features/project')
    const { useCurrentUser } = await import('@/core/auth/currentUser')
    const { modelessStyle } = await import('@/core/overlay/modelessRegistry')

    expect(await until(() => $('[data-test="designer-shell"]') !== null, 25_000)).toBe(true)
    const shown = Date.now()

    // Taskbar [Open project] → the project window lists the person's projects.
    expect(await until(() => $('[data-test="taskbar-pin"][data-pin="project"]') !== null, 3_000)).toBe(true)
    ;($('[data-test="taskbar-pin"][data-pin="project"]') as HTMLButtonElement).click()
    expect(await until(() => $(`[data-project-id="${PROJECT}"]`) !== null, 5_000)).toBe(true)
    // [New project]: drawn once the workspace answer is in; usable for the system administrator only.
    await until(() => $('[data-test="project-new"]') !== null, 3_000)
    const newButton = $('[data-test="project-new"]') as HTMLButtonElement | null
    const newProject = newButton ? (newButton.disabled ? `disabled(${newButton.getAttribute('title') ?? ''})` : 'enabled') : 'absent'

    // The row's [Open] opens opa1128 in the Designer.
    ;($(`[data-project-id="${PROJECT}"] button.project-row-open`) as HTMLButtonElement).click()
    const store = useProjectStore()
    expect(await until(() => store.currentProjectId === PROJECT, 5_000)).toBe(true)
    const opened = Date.now()
    const beforeOpen = counts()

    while (Date.now() - opened < 10_000) await wait(100)
    const watchedMs = Date.now() - opened
    const inWindow = counts(opened)
    const lastHalf = counts(opened + 5_000)
    const total = counts()

    // The screen after 10 s in the project.
    const note = $('[data-test="permission-note"]')
    const noteLines = [...document.querySelectorAll('[data-test="permission-note-line"]')].map((n) => n.textContent?.trim() ?? '')
    const headerUser = $('[data-test="designer-header-user"]')?.textContent?.trim() ?? ''
    const screen: Record<string, unknown> = {
      route: router.currentRoute.value.name,
      path: window.location.pathname,
      shell: $('.gui-app-shell [data-test="designer-shell"]') !== null,
      taskbar: $('[data-test="designer-taskbar"]') !== null,
      taskbarStyle: modelessStyle.value,
      project: store.currentProjectId,
      newProject,
      permissionNote: note ? noteLines.length : 0,
      headerUser,
    }
    console.log(`[0090-project] role=${role} shell_after_ms=${shown - started} opened_after_shell_ms=${opened - shown} watched_ms=${watchedMs} before_open=${JSON.stringify(beforeOpen)} in_10s_after_open=${JSON.stringify(inWindow)} last_5s=${JSON.stringify(lastHalf)} total=${JSON.stringify(total)}`)
    console.log(`[0090-project] role=${role} timeline_after_open=${JSON.stringify(timeline(opened))}`)
    console.log(`[0090-project] role=${role} by_path_after_open=${JSON.stringify(byPath(opened))} streams=${JSON.stringify(net.streams)} fetches=${net.fetches.length}`)

    // The settings overview (where the system administrator's menu lives): the System card and its pages.
    const menuStart = Date.now()
    await router.push('/settings')
    await until(() => $('.settings-hub [data-scope-card]') !== null, 5_000)
    // A card whose answer is still out (the settings lists: GET /workspaces, GET /projects?status=all) is not drawn yet.
    await until(() => $('.settings-hub [data-scope-card="project"]') !== null, 3_000)
    await wait(300)
    const cards = [...document.querySelectorAll('.settings-hub [data-scope-card]')].map((c) => c.getAttribute('data-scope-card'))
    const systemTags = [...document.querySelectorAll('.settings-hub [data-scope-card="system"] .tag')].map((t) => t.textContent?.trim() ?? '')
    screen.settingsRoute = router.currentRoute.value.name
    screen.settingsCards = cards
    screen.systemMenu = systemTags
    console.log(`[0090-project] role=${role} screen=${JSON.stringify(screen)} menu_ms=${Date.now() - menuStart}`)

    // The Designer with the project, for every role.
    expect(screen.route).toBe('designer')
    expect(screen.path).toBe('/app/designer')
    expect(screen.shell).toBe(true)
    expect(screen.taskbar).toBe(true)
    expect(screen.taskbarStyle).toBe('modern')
    expect(useCurrentUser().user.value?.username).toBe(meFor(role).username)
    expect(headerUser).toContain(meFor(role).username)
    // Opening a project without a Flow must not show work-action refusals, regardless of role.
    if (role === 'system_admin') expect(newProject).toBe('enabled')
    else expect(newProject.startsWith('disabled')).toBe(true)
    expect(screen.permissionNote).toBe(0)
    // The system administrator's menu: the System card with its six pages (Users moved to Manage, the
    // all-projects table to the project selection; F113 added AI run, Connection · logs and Server start
    // settings); nobody else gets the card.
    expect(screen.settingsRoute).toBe('settings')
    if (role === 'system_admin') {
      expect(cards).toContain('system')
      expect(cards).toContain('manage')
      expect(systemTags).toHaveLength(6)
    } else {
      expect(cards).not.toContain('system')
    }
    expect(cards).toContain('me')
    expect(cards).toContain('project')

    // 0054-T completion 1 in this state: after opening the project, /auth/me and workspaces 1~2 each, ui-settings 0
    // (read once on entry, never again). The bell keeps its 5 s read (the interval is untouched: ticks >= 2), but its reads
    // are background reads (shared/api BackgroundReadOption) and start no permission round, so the last 5 s carry none of
    // the three paths: nothing comes back on its own while the project stays open.
    const ticks = count(`/api/v1/projects/${PROJECT}/notifications`, opened)
    expect(ticks).toBeGreaterThanOrEqual(2)
    expect(inWindow.uiSettings).toBe(0)
    expect(total.uiSettings).toBe(1)
    expect(inWindow.me).toBeGreaterThanOrEqual(1)
    expect(inWindow.me).toBeLessThanOrEqual(2)
    expect(inWindow.workspaces).toBeGreaterThanOrEqual(1)
    expect(inWindow.workspaces).toBeLessThanOrEqual(2)
    expect(lastHalf).toEqual({ me: 0, uiSettings: 0, workspaces: 0 })
  }, 50_000)
})
