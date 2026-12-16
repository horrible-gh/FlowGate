// A fake group tree read and the row helpers of the Project Explorer specs.
import type { VueWrapper } from '@vue/test-utils'
import { nextTick } from 'vue'
import ProjectExplorer from '@/features/project/explorer/ProjectExplorer.vue'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake } from '@testkit/network/apiFake'
import { settle } from '@testkit/time/settle'

export const TREE_ROUTE = 'GET /api/v1/projects/:project/groups/tree'

/** A group tree node as the server sends it. */
export function rawNode(partial: Record<string, unknown>) {
  return { type_code: null, number: null, filename: null, has_md: false, md_path: null, ...partial }
}

export const NODES = [
  rawNode({ id: 'project:p', parent_id: null, node_type: 'project', label: 'Alpha' }),
  rawNode({ id: 'module:p:ui', parent_id: 'project:p', node_type: 'module', label: 'ui', title: 'UI 개선' }),
  rawNode({ id: 'p.ui.0001', parent_id: 'module:p:ui', node_type: 'group', label: 'Designer v0.2', number: '0001' }),
  rawNode({ id: 'p.ui.0001.0001-R', parent_id: 'p.ui.0001', node_type: 'document', label: '[요건정의]: Explorer spec', type_code: 'R', has_md: true, md_path: 'x.md' }),
  rawNode({ id: 'p.ui.0002', parent_id: 'module:p:ui', node_type: 'group', label: 'Canvas', number: '0002' }),
  rawNode({ id: 'orphan:module:p:ui:__ungrouped__', parent_id: 'module:p:ui', node_type: 'orphan', label: 'Uncategorized' }),
  rawNode({ id: 'module:p:core', parent_id: 'project:p', node_type: 'module', label: 'core' }),
  rawNode({ id: 'p.core.0003', parent_id: 'module:p:core', node_type: 'group', label: 'Engine', number: '0003' }),
  rawNode({ id: 'module:p:empty', parent_id: 'project:p', node_type: 'module', label: 'empty', title: 'Empty group' }),
]

/** The body of a group tree read. */
export const treeBody = (nodes: unknown[]) => ({ data: { nodes } })

/** Answer the group tree read of every project with `nodes`. */
export function serveTree(nodes: unknown[] = NODES) {
  return apiFake.on(TREE_ROUTE, apiFake.ok(treeBody(nodes)))
}

/** The group tree reads sent for one project. */
export const treeReads = (projectId = 'p') =>
  apiFake.requests.filter((request) => request.method === 'GET' && request.path === `/api/v1/projects/${projectId}/groups/tree`)

/** Mount the explorer and wait for its first read. */
export async function mountExplorer(props: Record<string, unknown> = { projectId: 'p' }): Promise<VueWrapper> {
  const { wrapper } = await mountApp(ProjectExplorer, { props })
  await settle(3)
  return wrapper
}

export function rows(w: VueWrapper, kind?: 'project' | 'group' | 'flow') {
  const selector = kind ? `[data-test="project-explorer-${kind}"]` : '[data-explorer-row]'
  return w.findAll(selector)
}

export function labels(w: VueWrapper, kind?: 'project' | 'group' | 'flow') {
  return rows(w, kind).map((r) => r.find('[data-test="project-explorer-label"]').text())
}

export function row(w: VueWrapper, label: string) {
  const found = rows(w).find((r) => r.find('[data-test="project-explorer-label"]').text() === label)
  if (!found) throw new Error(`row not rendered: ${label}`)
  return found
}

/** The row's own clickable line (not its children). */
export const line = (w: VueWrapper, label: string) => row(w, label).find('.explorer-row')

/** Dispatches a native mouse event with the click count (`detail`) a browser would set. */
export async function mouse(w: VueWrapper, label: string, type: 'click' | 'dblclick', detail: number): Promise<void> {
  line(w, label).element.dispatchEvent(new MouseEvent(type, { bubbles: true, cancelable: true, detail }))
  await nextTick()
}

export async function clickRow(w: VueWrapper, label: string): Promise<void> {
  await mouse(w, label, 'click', 1)
  await settle(3)
}

/** A real browser double click: click(detail=1), click(detail=2), dblclick. */
export async function doubleClickRow(w: VueWrapper, label: string): Promise<void> {
  await mouse(w, label, 'click', 1)
  await mouse(w, label, 'click', 2)
  await mouse(w, label, 'dblclick', 2)
  await settle(3)
}

/** One click on a Group opens (or closes) it. */
export const expandGroup = clickRow

/** The names a connection of the event stream listens to besides its open and error signals. */
export function listenedNames(connection: object): string[] {
  const listeners = (connection as unknown as { listeners: Map<string, Set<unknown>> }).listeners
  return [...listeners.keys()].filter((name) => name !== 'open' && name !== 'error').sort()
}
