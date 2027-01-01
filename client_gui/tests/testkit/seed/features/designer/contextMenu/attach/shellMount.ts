// Mounts the real Designer Shell on fake server replies (project tree, Git, Flow canvas) and reads its explorer and tabs.
import { defineComponent, h } from 'vue'
import { onTestFinished } from 'vitest'
import type { VueWrapper } from '@vue/test-utils'
import { DesignerShell } from '@/features/designer'
import { useProjectStore } from '@/features/project'
import { elementSize } from '@testkit/browser/elementSize'
import { resizeObserverFake } from '@testkit/browser/resizeObserverFake'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake, type Reply } from '@testkit/network/apiFake'
import { notFound } from '@testkit/network/httpErrors'
import { signedIn } from '@testkit/network/signedIn'
import { flowCanvasBody } from '@testkit/seed/features/designer/flowCanvasReplies'
import { PROJECT_ACTIONS, WORKSPACE_ACTIONS, wireBlock } from '@testkit/seed/shared/permissions/capabilities'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'

function node(partial: Record<string, unknown>) {
  return { type_code: null, number: null, filename: null, has_md: false, md_path: null, ...partial }
}

/** The project tree of the Shell specs: Project Alpha with the Groups ui (UI improvements) and api (server), and two Flows of ui. */
export const SHELL_TREE = [
  node({ id: 'project:p', parent_id: null, node_type: 'project', label: 'Alpha' }),
  node({ id: 'module:p:ui', parent_id: 'project:p', node_type: 'module', label: 'ui', title: 'UI 개선' }),
  node({ id: 'module:p:api', parent_id: 'project:p', node_type: 'module', label: 'api', title: '서버' }),
  node({ id: 'p.ui.0001', parent_id: 'module:p:ui', node_type: 'group', label: 'Designer v0.2', number: '0001' }),
  node({ id: 'p.ui.0002', parent_id: 'module:p:ui', node_type: 'group', label: 'Canvas', number: '0002' }),
]

export const SHELL_FILE_NODES = [
  { id: 'n:src', parent_id: null, type: 'folder', name: 'src', label: 'src', path: 'src', permissions: ['read'] },
  { id: 'n:src/app.ts', parent_id: 'n:src', type: 'file', name: 'app.ts', label: 'app.ts', path: 'src/app.ts', permissions: ['read'] },
  { id: 'n:src/util.ts', parent_id: 'n:src', type: 'file', name: 'util.ts', label: 'util.ts', path: 'src/util.ts', permissions: ['read'] },
]

export const DIFF_OLD = 'const a = 1\nexport { a }\n'
export const DIFF_NEW = 'const a = 2\nexport { a }\n'

/** What the fake server answers now. A test changes these fields; every reply reads them when the request arrives. */
export interface ShellServer {
  tree: Array<Record<string, unknown>>
  /** Answers the tree read from its query instead of `tree`. */
  readTree: ((query: Record<string, string>) => unknown[]) | null
  /** `null`: the Git status lists no Flow slot. Otherwise the two Flows of the Group have a ready slot that is (not) writable. */
  slotsWritable: boolean | null
  fileNodes: Array<Record<string, unknown>>
  /** Answers the Flow file tree read with this reply instead of `fileNodes`. */
  fileTreeError: Reply | null
  changes: Array<{ path: string; status: string }>
  /** The open Flow is all merged into its parent branch. */
  merged: boolean
  diffBase: string | null
  diffError: Reply | null
  diffOld: string
  diffNew: string
  /** The Canvas read of a Flow; the default is two document cards joined by one reference edge. */
  canvas: (flowId: string) => unknown
}

const ALL_ALLOWED = (list: readonly string[], role: string) => wireBlock(list, role)

/** Register every read the Shell makes and return the state that drives the answers. */
export function serveShell(): ShellServer {
  const server: ShellServer = {
    tree: SHELL_TREE,
    readTree: null,
    slotsWritable: null,
    fileNodes: SHELL_FILE_NODES,
    fileTreeError: null,
    changes: [],
    merged: false,
    diffBase: null,
    diffError: null,
    diffOld: DIFF_OLD,
    diffNew: DIFF_NEW,
    canvas: (flowId) => flowCanvasBody(flowId),
  }
  apiFake.on('* /*', notFound())
  signedIn()
  apiFake.on('GET /api/v1/workspaces', apiFake.ok({
    workspaces: [{ workspace_id: 'ws_default', is_default: true, capabilities: ALL_ALLOWED(WORKSPACE_ACTIONS, 'admin') }],
  }))
  apiFake.on('GET /api/v1/me/ui-settings', apiFake.ok({ settings: { designer_taskbar_style: 'modern', designer_right_tab_floating: '' } }))
  apiFake.on('GET /api/v1/projects/:project/capabilities', apiFake.ok({ capabilities: ALL_ALLOWED(PROJECT_ACTIONS, 'role_admin') }))
  apiFake.on('GET /api/v1/projects/:project/groups/tree', (request) => apiFake.ok({
    data: { nodes: server.readTree ? server.readTree(request.query) : server.tree },
  }))
  apiFake.on('GET /api/v1/projects/:project/git/status', () => apiFake.ok({
    ok: true,
    status: {
      enabled: true,
      base_branch: 'v0.2',
      base_branch_configured: true,
      slots: server.slotsWritable === null ? [] : ['p.ui.0001', 'p.ui.0002'].map((id) => ({
        group_id: id, branch: `flow/${id}`, status: 'ready', writable: server.slotsWritable,
      })),
    },
  }))
  // The same answer as the status above: the Project uses Git.
  apiFake.on('GET /api/v1/projects/:project/git/work-base-options', apiFake.ok({
    git_enabled: true, base_branch: 'v0.2', branches: [{ name: 'v0.2', is_project_base: true }],
  }))
  apiFake.on('GET /api/v1/projects/:project/git/groups/:group/tree', () => server.fileTreeError
    ?? apiFake.ok({ data: { branch: 'flow', commit: 'c0ffee', nodes: server.fileNodes } }))
  apiFake.on('GET /api/v1/projects/:project/git/groups/:group/changes', (request) => apiFake.ok({
    data: {
      group_id: decodeURIComponent(request.path.split('/')[7] ?? ''), branch: 'flow', commit: 'c0ffee',
      base_branch: request.query.base ?? 'v0.2', changes: server.changes, merged: server.merged,
    },
  }))
  apiFake.on('GET /api/v1/projects/:project/git/groups/:group/diff', (request) => server.diffError ?? apiFake.ok({
    data: {
      group_id: decodeURIComponent(request.path.split('/')[7] ?? ''), branch: 'flow', commit: 'c0ffee',
      base_branch: server.diffBase ?? request.query.base ?? 'v0.2', merge_base: 'b45e', path: request.query.path, status: 'M',
      merged: request.query.merged === 'true',
      old: { exists: true, binary: false, truncated: false, size: server.diffOld.length, content: server.diffOld },
      new: { exists: true, binary: false, truncated: false, size: server.diffNew.length, content: server.diffNew },
    },
  }))
  apiFake.on('GET /api/v1/ai-invoke/active', (request) => apiFake.ok({ ok: true, active: false, group_id: request.query.group_id }))
  apiFake.on('GET /api/v1/ai-invoke/project-activity', apiFake.ok({ ok: true, flows: [] }))
  apiFake.on('GET /api/v1/flows/:flow/canvas', (request) => apiFake.ok(server.canvas(decodeURIComponent(request.path.split('/')[4] ?? ''))))
  apiFake.on('GET /api/v1/flows/:flow/archive', apiFake.ok({ ok: true, archived: false, eligible: false, reason: 'run_not_completed' }))
  apiFake.on('PUT /api/v1/flows/:flow/canvas/layout', apiFake.ok({ ok: true, saved_positions: 1, viewport_saved: false, ignored: [] }))
  return server
}

const ShellHost = defineComponent({
  setup() {
    useProjectStore().setCurrentProject({
      id: 'p', name: 'Alpha', description: '', color: null, isActive: true, createdAt: null, updatedAt: null, modules: [],
    })
    return () => h(DesignerShell)
  },
})

/** Wait for the Shell and its server reads to settle. */
export const flush = () => settle(3)

/** Give Vue Flow the browser pieces jsdom lacks: a resize observer, a pane size and the pane's stacking style. */
export function prepareCanvasEnvironment(): void {
  resizeObserverFake()
  elementSize(HTMLElement.prototype, { width: 800, height: 600 })
  const style = document.createElement('style')
  style.textContent = '.vue-flow__pane { z-index: 1; }'
  document.head.appendChild(style)
  onTestFinished(() => { style.remove() })
}

/** Mount the Designer Shell with Project Alpha as the current project and wait for its first reads. */
export async function mountShell(readyLabel = 'UI 개선'): Promise<VueWrapper> {
  prepareCanvasEnvironment()
  const { wrapper } = await mountApp(ShellHost)
  await waitUntil(() => labels(wrapper).includes(readyLabel))
  await flush()
  return wrapper
}

export function explorerRow(w: VueWrapper, label: string) {
  const found = w.findAll('[data-explorer-row]').find((r) => r.find('[data-test="project-explorer-label"]').text() === label)
  if (!found) throw new Error(`row not rendered: ${label}`)
  return found
}
export const rowLine = (w: VueWrapper, label: string) => explorerRow(w, label).find('.explorer-row')
export const labels = (w: VueWrapper) => w.findAll('[data-test="project-explorer-label"]').map((label) => label.text())
export const selectedRows = (w: VueWrapper) =>
  w.findAll('[data-explorer-row][aria-selected="true"]').map((r) => r.find('[data-test="project-explorer-label"]').text())
export const expandedRows = (w: VueWrapper) =>
  w.findAll('[data-explorer-row][aria-expanded="true"]').map((r) => r.find('[data-test="project-explorer-label"]').text())
export const tabNames = (w: VueWrapper) => w.findAll('[data-test="designer-flow-tab-button"]').map((tab) => tab.text())
export const activeTab = (w: VueWrapper) => w.get('[data-test="designer-flow-tab"] [role="tab"][aria-selected="true"]').text()

export async function click(w: VueWrapper, label: string, detail = 1) {
  rowLine(w, label).element.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true, detail }))
  await flush()
}
export async function doubleClick(w: VueWrapper, label: string) {
  for (const [type, detail] of [['click', 1], ['click', 2], ['dblclick', 2]] as const) {
    rowLine(w, label).element.dispatchEvent(new MouseEvent(type, { bubbles: true, cancelable: true, detail }))
    await settle()
  }
  await flush()
}
/** Open a Flow by its row, unfolding its Group first when the row is not shown yet. */
export async function openFlow(w: VueWrapper, label: string) {
  if (!labels(w).includes(label)) await doubleClick(w, 'UI 개선')
  await waitUntil(() => labels(w).includes(label))
  await doubleClick(w, label)
}
/** Open the File Explorer of the open Flow. */
export async function showFileExplorer(w: VueWrapper) {
  await w.get('[data-test="flow-files-open"]').trigger('click')
  await waitUntil(() => w.find('[data-test="designer-right-tool-file"]').exists())
  await flush()
}

/** Every request but a read that the app sent, as [method, path, body]. */
export const mutations = () => apiFake.requests.filter((request) => request.method !== 'GET').map((request) => [request.method, request.path, request.body])
export const treeReads = () => apiFake.requests.filter((request) => request.method === 'GET' && /\/groups\/tree$/.test(request.path)).length
export const fileTreeReads = () => apiFake.requests.filter((request) => request.method === 'GET' && /\/git\/groups\/[^/]+\/tree$/.test(request.path)).length
