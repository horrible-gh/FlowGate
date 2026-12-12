// Fake project server and helpers for the Designer File menu specs: the real Shell, its menu bar and the File menu dialogs.
import { expect } from 'vitest'
import type { DOMWrapper, VueWrapper } from '@vue/test-utils'
import { apiFake } from '@testkit/network/apiFake'
import { flush, serveShell } from '@testkit/seed/features/designer/contextMenu/attach/shellMount'
import { projectOf } from '@testkit/seed/features/designer/fileMenu/flowCreateDialog'

export { click, doubleClick, explorerRow, flush, mountShell, treeReads } from '@testkit/seed/features/designer/contextMenu/attach/shellMount'

type TreeNode = Record<string, unknown>

export function node(partial: TreeNode): TreeNode {
  return { type_code: null, number: null, filename: null, has_md: false, md_path: null, ...partial }
}

export function baseTrees(): Record<string, TreeNode[]> {
  return {
    p: [
      node({ id: 'project:p', parent_id: null, node_type: 'project', label: 'Alpha' }),
      node({ id: 'module:p:ui', parent_id: 'project:p', node_type: 'module', label: 'ui', title: 'UI 개선' }),
      node({ id: 'p.ui.0001', parent_id: 'module:p:ui', node_type: 'group', label: 'Designer v0.2', number: '0001' }),
      node({ id: 'p.ui.0002', parent_id: 'module:p:ui', node_type: 'group', label: 'Canvas', number: '0002' }),
      node({ id: 'module:p:core', parent_id: 'project:p', node_type: 'module', label: 'core' }),
      node({ id: 'p.core.0001', parent_id: 'module:p:core', node_type: 'group', label: 'Engine', number: '0001' }),
    ],
    q: [
      node({ id: 'project:q', parent_id: null, node_type: 'project', label: 'Beta' }),
      node({ id: 'module:q:m', parent_id: 'project:q', node_type: 'module', label: 'm' }),
      node({ id: 'q.m.0001', parent_id: 'module:q:m', node_type: 'group', label: 'Beta Flow', number: '0001' }),
    ],
  }
}

export interface FileMenuServer {
  /** The group tree each Project answers now; a test pushes nodes the way a server create would. */
  trees: Record<string, TreeNode[]>
}

/** The Shell's server replies, with the two-Project tree of these specs and the reads the File menu dialogs make. */
export function serveFileMenu(): FileMenuServer {
  serveShell()
  const server: FileMenuServer = { trees: baseTrees() }
  apiFake.on('GET /api/v1/projects/:project/groups/tree', (request) => apiFake.ok({ data: { nodes: server.trees[projectOf(request)] ?? [] } }))
  apiFake.on('GET /api/v1/projects/:project/git/work-base-options', apiFake.ok({
    git_enabled: true, base_branch: 'v0.2', branches: [{ name: 'v0.2', is_project_base: true }],
  }))
  apiFake.on('GET /api/v1/projects', apiFake.ok({ projects: [] }))
  return server
}

/** Answer the Flow create (POST /groups) as the server does: the new Group joins the tree of the Project. */
export function serveFlowCreate(server: FileMenuServer): void {
  apiFake.on('POST /api/v1/groups', (request) => {
    const body = request.body as { module: string; title: string }
    server.trees.p.push(node({ id: 'p.core.0002', parent_id: `module:p:${body.module}`, node_type: 'group', label: body.title, number: '0002' }))
    return apiFake.ok({ group_id: 'p.core.0002', created_at: '2026-10-08T00:00:00+09:00' })
  })
}

/** The bodies of the POST requests the app sent to a path. */
export const posted = (path: string) => apiFake.requests.filter((request) => request.method === 'POST' && request.path === path).map((request) => request.body)

export const get = (w: VueWrapper, test: string) => w.get(`[data-test="${test}"]`)
export const leftDock = (w: VueWrapper) => get(w, 'designer-left-dock')
export const rowLabels = (w: VueWrapper) =>
  w.findAll('[data-test="project-explorer-tree"] [data-test="project-explorer-label"]').map((label) => label.text())
export const flowTabIds = (w: VueWrapper) => w.findAll('[data-test="designer-flow-tab"]').map((tab) => tab.attributes('data-flow-id'))

export async function openMenu(w: VueWrapper, key: string) {
  const open = w.find('[data-test="designer-menu-pop"]')
  if (!open.exists() || open.attributes('data-menu') !== key) await w.get(`[data-test="designer-menu"][data-menu="${key}"]`).trigger('click')
  return w.get(`[data-test="designer-menu-pop"][data-menu="${key}"]`)
}

export async function chooseCommand(w: VueWrapper, command: string) {
  const pop = await openMenu(w, 'file')
  await pop.get(`[data-command="${command}"]`).trigger('click')
  await flush()
}

export async function openRecent(w: VueWrapper, kind: string) {
  const pop = await openMenu(w, 'file')
  await pop.get(`[data-test="designer-menu-sub"][data-sub="recent-${kind}"]`).trigger('click')
  await flush()
  return w.get(`[data-test="designer-menu-subpop"][data-sub="recent-${kind}"]`)
}

export const recentEntries = (sub: DOMWrapper<Element>) =>
  sub.findAll('[data-test="designer-menu-recent"]').map((entry) => [entry.attributes('data-id'), entry.text()])

export async function chooseRecent(w: VueWrapper, kind: string, id: string) {
  const sub = await openRecent(w, kind)
  await sub.get(`[data-test="designer-menu-recent"][data-id="${id}"]`).trigger('click')
  await flush()
}

export const disabledCommands = async (w: VueWrapper) =>
  (await openMenu(w, 'file')).findAll('[data-test="designer-menu-item"][data-command]')
    .filter((item) => item.attributes('disabled') !== undefined)
    .map((item) => item.attributes('data-command'))

// Dialog content is teleported to the body.
export function dialog(selector: string): HTMLElement {
  const found = document.querySelector<HTMLElement>(selector)
  if (!found) throw new Error(`dialog element missing: ${selector}`)
  return found
}
export const dialogIds = (selector: string) => [...document.querySelectorAll(selector)].map((item) => item.getAttribute('data-id'))

export async function clickIn(selector: string) {
  dialog(selector).dispatchEvent(new MouseEvent('click', { bubbles: true }))
  await flush()
}

export async function typeIn(selector: string, value: string) {
  const field = dialog(selector) as HTMLInputElement
  field.value = value
  field.dispatchEvent(new Event('input', { bubbles: true }))
  await flush()
}

/** The Designer's initial (unselected) state: nothing is a work target. */
export function expectUnselected(w: VueWrapper) {
  expect(leftDock(w).attributes('data-unselected')).toBe('true')
  expect(w.find('[data-test="designer-center-unselected"]').exists()).toBe(true)
  expect(w.find('[data-test="designer-flow-tab"]').exists()).toBe(false)
  expect(get(w, 'designer-toolbar').attributes('aria-disabled')).toBe('true')
}
