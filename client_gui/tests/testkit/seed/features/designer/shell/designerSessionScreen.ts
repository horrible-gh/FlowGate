// Entering the Designer for the F5 restore specs: the signed-in person and the stored screen of the browser tab, the tree and canvas
// reads a spec can change, the archive replies of one Flow, and the Explorer, menu and tab helpers the restore specs share.
import type { VueWrapper } from '@vue/test-utils'
import { defineComponent, h } from 'vue'
import type { RouteRecordRaw, Router } from 'vue-router'
import { onTestFinished } from 'vitest'
import { setCurrentUser } from '@/core/auth/currentUser'
import { DesignerShell } from '@/features/designer'
import { useProjectStore } from '@/features/project'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake, type RecordedRequest, type Reply } from '@testkit/network/apiFake'
import { flowCanvasBody } from '@testkit/seed/features/designer/flowCanvasReplies'
import { byTest, groupNode, shellProject } from '@testkit/seed/features/designer/shell/designerShellScreen'
import { prepareShell } from '@testkit/seed/features/designer/shell/shellScreenSetup'
import { settle } from '@testkit/time/settle'

/** The browser storage key of the stored Designer screen of the person `test`. */
export const SESSION_KEY = 'flowgate.user.test.designer.session'

/** The group tree of Alpha (module ui: Designer v0.2, Canvas; module core: Engine) and Beta (module m: Beta Flow). */
export const SESSION_TREES: Record<string, unknown[]> = {
  p: [
    groupNode({ id: 'project:p', parent_id: null, node_type: 'project', label: 'Alpha' }),
    groupNode({ id: 'module:p:ui', parent_id: 'project:p', node_type: 'module', label: 'ui', title: 'UI 개선' }),
    groupNode({ id: 'p.ui.0001', parent_id: 'module:p:ui', node_type: 'group', label: 'Designer v0.2', number: '0001' }),
    groupNode({ id: 'p.ui.0002', parent_id: 'module:p:ui', node_type: 'group', label: 'Canvas', number: '0002' }),
    groupNode({ id: 'module:p:core', parent_id: 'project:p', node_type: 'module', label: 'core' }),
    groupNode({ id: 'p.core.0001', parent_id: 'module:p:core', node_type: 'group', label: 'Engine', number: '0001' }),
  ],
  q: [
    groupNode({ id: 'project:q', parent_id: null, node_type: 'project', label: 'Beta' }),
    groupNode({ id: 'module:q:m', parent_id: 'project:q', node_type: 'module', label: 'm' }),
    groupNode({ id: 'q.m.0001', parent_id: 'module:q:m', node_type: 'group', label: 'Beta Flow', number: '0001' }),
  ],
}

/** The Flow of a final-approved Group: only the complete tree (`include_terminal=true`) lists it. */
const TERMINAL_NODES: Record<string, unknown[]> = {
  p: [groupNode({ id: 'p.ui.0003', parent_id: 'module:p:ui', node_type: 'group', label: 'Archived', number: '0003' })],
}

/** Let a spec answer a tree read (project id, query) or a canvas read (Flow id) itself; `undefined` keeps the default answer. */
export interface SessionServer {
  onTree: ((projectId: string, query: Record<string, string>) => Reply | undefined) | null
  onCanvas: ((flowId: string) => Reply | undefined) | null
}

/** The default answer of a tree read: the project's tree, with the terminal Flows when the complete tree is asked for. */
export function sessionTreeReply(projectId: string, complete: boolean): Reply {
  return apiFake.ok({ data: { nodes: [...(SESSION_TREES[projectId] ?? []), ...(complete ? TERMINAL_NODES[projectId] ?? [] : [])] } })
}

/**
 * Sign the person `test` in, prepare every read the Designer shell makes (see `prepareShell`) and make the tree and canvas
 * reads answerable through the returned hooks. Call it first in a test: it must run before the Designer is entered.
 */
export function prepareDesignerSession(): SessionServer {
  setCurrentUser({ username: 'test', email: null, isAdmin: true })
  onTestFinished(() => { setCurrentUser(null) })
  prepareShell({ trees: SESSION_TREES })
  apiFake.on('GET /api/v1/projects', apiFake.ok({ projects: [] }))
  const server: SessionServer = { onTree: null, onCanvas: null }
  apiFake.on('GET /api/v1/projects/:project/groups/tree', (request) => {
    const projectId = decodeURIComponent(request.path.split('/')[4] ?? '')
    return server.onTree?.(projectId, request.query) ?? sessionTreeReply(projectId, request.query.include_terminal === 'true')
  })
  apiFake.on('GET /api/v1/flows/:flow/canvas', (request) => {
    const flowId = decodeURIComponent(request.path.split('/')[4] ?? '')
    return server.onCanvas?.(flowId) ?? apiFake.ok(flowCanvasBody(flowId))
  })
  return server
}

/** The reads of the group tree of a project, the complete tree (`include_terminal=true`) or the pruned one. */
export const treeReads = (complete: boolean): RecordedRequest[] =>
  apiFake.requests.filter((request) => request.method === 'GET' && request.path.endsWith('/groups/tree')
    && (request.query.include_terminal === 'true') === complete)

/** The canvas reads of one Flow. */
export const canvasReads = (flowId: string): RecordedRequest[] =>
  apiFake.requests.filter((request) => request.method === 'GET' && request.path === `/api/v1/flows/${flowId}/canvas`)

/** The requests that change something on the server (anything but a read), after the first `since` requests. */
export const writesSince = (since = 0): RecordedRequest[] => apiFake.requests.slice(since).filter((request) => request.method !== 'GET')

// --- the stored screen of the browser tab ---------------------------------------------------

/** One Flow tab of the stored screen. */
export const sessionTab = (flowId: string, name = flowId, groupId: string | null = null, projectId = 'p') => ({ projectId, flowId, name, groupId })

/** Store a screen of the current schema in this browser tab; `partial` overrides the empty Alpha screen. */
export function seedSession(partial: Record<string, unknown>): void {
  sessionStorage.setItem(SESSION_KEY, JSON.stringify({
    v: 2,
    projectId: 'p',
    projects: [{ projectId: 'p', expandedGroupIds: [] }],
    explorer: { selection: null, expandedGroupIds: [] },
    tabs: [],
    activeFlowId: null,
    leftMode: 'project',
    rightTool: 'palette',
    ...partial,
  }))
}

/** The screen stored in this browser tab now, or `null`. */
export function storedSession() {
  const raw = sessionStorage.getItem(SESSION_KEY)
  return raw ? JSON.parse(raw) : null
}

/** The Flow ids of stored tabs. */
export const flowIdsOf = (tabs: { flowId: string }[]): string[] => tabs.map((tab) => tab.flowId)

// --- entering the Designer --------------------------------------------------------------------

export interface EnterDesignerOptions {
  /** The Project that is already current when the Designer is entered (an opening from the Project Dialog); none by default (an F5). */
  projectId?: string | null
  /** Give the Designer an in-memory router with these routes, starting at `route`. */
  routes?: RouteRecordRaw[]
  route?: string
  /** Called when the Designer asks its host to close it (the close command of the File menu). */
  onClose?: () => void
}

let shown: VueWrapper | null = null

/** Take the shown Designer away (leaving the page). */
export function leaveDesigner(): void {
  shown?.unmount()
  shown = null
}

/**
 * Enter the Designer as the app does: a new app state (a new store), a new Shell in the same browser tab, and the previous
 * Shell of this test taken away. Waits until the restore and the first reads are done.
 */
export async function enterDesignerWithRouter(options: EnterDesignerOptions = {}): Promise<{ wrapper: VueWrapper; router: Router | null }> {
  leaveDesigner()
  const projectId = options.projectId ?? null
  const Host = defineComponent({
    setup() {
      if (projectId) useProjectStore().setCurrentProject(shellProject(projectId, projectId === 'p' ? 'Alpha' : 'Beta'))
      return () => h(DesignerShell, { onCloseDesigner: options.onClose })
    },
  })
  const { wrapper, router } = await mountApp(Host, { routes: options.routes, route: options.route })
  shown = wrapper
  onTestFinished(() => { shown = null })
  await settle(8)
  return { wrapper, router }
}

/** `enterDesignerWithRouter` for a spec that needs no router. */
export async function enterDesigner(options: EnterDesignerOptions = {}): Promise<VueWrapper> {
  return (await enterDesignerWithRouter(options)).wrapper
}

// --- reading and driving the screen -------------------------------------------------------------

/** The open Flow tabs' ids, in order. */
export const tabIds = (w: VueWrapper): (string | undefined)[] => w.findAll('[data-test="designer-flow-tab"]').map((tab) => tab.attributes('data-flow-id'))

/** The id of the selected Flow tab, or `null`. */
export const activeTabId = (w: VueWrapper): string | null =>
  w.findAll('[data-test="designer-flow-tab"]').find((tab) => tab.find('[role="tab"]').attributes('aria-selected') === 'true')?.attributes('data-flow-id') ?? null

/** The mode of the left Dock. */
export const leftMode = (w: VueWrapper) => byTest(w, 'designer-left-dock').attributes('data-mode')

/** The tool the right Dock shows. */
export const rightTool = (w: VueWrapper) => byTest(w, 'designer-right-dock').attributes('data-tool')

/** The labels of the selected Explorer rows. */
export const selectedRows = (w: VueWrapper): string[] =>
  w.findAll('[data-test="project-explorer-tree"] [data-explorer-row][aria-selected="true"]').map((row) => row.find('[data-test="project-explorer-label"]').text())

/** The Explorer row (the tree item) with this label. */
export function rowOf(w: VueWrapper, label: string) {
  const found = byTest(w, 'project-explorer-tree')
    .findAll('[data-explorer-row]')
    .find((row) => row.find('[data-test="project-explorer-label"]').text() === label)
  if (!found) throw new Error(`row not rendered: ${label}`)
  return found
}

/** One single click on an Explorer row: a selection only. */
export async function clickRow(w: VueWrapper, label: string): Promise<void> {
  rowOf(w, label).find('.explorer-row').element.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true, detail: 1 }))
  await settle(8)
}

/** Choose a command of the File menu. */
export async function chooseFileCommand(w: VueWrapper, command: string): Promise<void> {
  const open = w.find('[data-test="designer-menu-pop"]')
  if (!open.exists() || open.attributes('data-menu') !== 'file') await w.get('[data-test="designer-menu"][data-menu="file"]').trigger('click')
  await w.get('[data-test="designer-menu-pop"][data-menu="file"]').get(`[data-command="${command}"]`).trigger('click')
  await settle(8)
}

/** Select a tool of the right Dock by its key (`conversation`, `palette`, `git`). */
export async function pickRightTool(w: VueWrapper, key: string): Promise<void> {
  await w.get(`[data-test="designer-right-tool-tabs"] [data-tab="${key}"]`).trigger('click')
  await settle(8)
}

/** Select the Flow tab at this position. */
export async function pickFlowTab(w: VueWrapper, index: number): Promise<void> {
  await w.findAll('[data-test="designer-flow-tab"] [role="tab"]')[index]!.trigger('click')
  await settle(8)
}

