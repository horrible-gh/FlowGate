// A Designer Shell on fake server replies (project tree, Git, Flow canvas, layout saves) with helpers that read and drive its Canvas.
import { defineComponent, h } from 'vue'
import { onTestFinished } from 'vitest'
import type { VueWrapper } from '@vue/test-utils'
import { useVueFlow, type GraphNode } from '@vue-flow/core'
import { DesignerShell } from '@/features/designer'
import { useProjectStore } from '@/features/project'
import { elementSize } from '@testkit/browser/elementSize'
import { resizeObserverFake } from '@testkit/browser/resizeObserverFake'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake, type RecordedRequest, type Reply } from '@testkit/network/apiFake'
import { notFound } from '@testkit/network/httpErrors'
import { signedIn } from '@testkit/network/signedIn'
import { PROJECT_ACTIONS, WORKSPACE_ACTIONS, wireBlock } from '@testkit/seed/shared/permissions/capabilities'
import { settle } from '@testkit/time/settle'

export type Pos = [number, number]
export type Positions = Record<string, Pos>

const treeNode = (partial: Record<string, unknown>) => ({ type_code: null, number: null, filename: null, has_md: false, md_path: null, ...partial })

/** The tree of Project Alpha: the Group `ui` (UI improvements) holding one Flow row for each given `[id, label]`. */
export function flowTree(flows: ReadonlyArray<readonly [string, string]>) {
  return [
    treeNode({ id: 'project:p', parent_id: null, node_type: 'project', label: 'Alpha' }),
    treeNode({ id: 'module:p:ui', parent_id: 'project:p', node_type: 'module', label: 'ui', title: 'UI 개선' }),
    ...flows.map(([id, label]) => treeNode({ id, parent_id: 'module:p:ui', node_type: 'group', label, number: id.slice(-4) })),
  ]
}

export interface SceneOptions {
  tree: ReadonlyArray<Record<string, unknown>>
  /** The answer to the Canvas read of one Flow. */
  canvas: (flowId: string, request: RecordedRequest) => Reply
  /** Answers a layout save; the default stores the positions and says all were saved. */
  saveAnswer?: (flowId: string, positions: Array<{ node_key: string; x: number; y: number }>) => Reply
  /** Where the layout saves store their positions; give it to a canvas answer that reads them back. */
  saved?: Positions
  /** Answers the read of one v0.1 document (`GET /api/v1/documents/:doc`). */
  document?: (docId: string, request: RecordedRequest) => Reply
}

export interface ShellScene {
  /** What the layout saves stored, last position of each card. */
  saved: Positions
  mount: () => Promise<VueWrapper>
}

type Put = { flowId: string; positions: Array<{ node_key: string; x: number; y: number }> }

const flowOf = (request: RecordedRequest) => decodeURIComponent(request.path.split('/')[4] ?? '')

/** Every layout save the app sent, oldest first. */
export const layoutPuts = (): Put[] => apiFake.requests
  .filter((request) => request.method === 'PUT' && /\/canvas\/layout$/.test(request.path))
  .map((request) => ({ flowId: flowOf(request), positions: (request.body as { positions?: Put['positions'] }).positions ?? [] }))

/** The positions the layout saves stored, last one per card. */
export function storedPositions(): Positions {
  const out: Positions = {}
  for (const put of layoutPuts()) for (const p of put.positions) out[p.node_key] = [p.x, p.y]
  return out
}

export const canvasReads = (): RecordedRequest[] => apiFake.requests.filter((request) => request.method === 'GET' && /\/canvas$/.test(request.path))

const ShellHost = defineComponent({
  setup() {
    useProjectStore().setCurrentProject({
      id: 'p', name: 'Alpha', description: '', color: null, isActive: true, createdAt: null, updatedAt: null, modules: [],
    })
    return () => h(DesignerShell)
  },
})

/** Register what the Shell reads, give Vue Flow the browser pieces jsdom lacks and return a way to mount the Shell. */
export function startShellScene(options: SceneOptions): ShellScene {
  resizeObserverFake()
  elementSize(HTMLElement.prototype, { width: 800, height: 600 })
  const style = document.createElement('style')
  style.textContent = '.vue-flow__pane { z-index: 1; }'
  document.head.appendChild(style)
  onTestFinished(() => { style.remove() })

  const saved: Positions = options.saved ?? {}
  const everything = (list: readonly string[], role: string) => wireBlock(list, role)
  apiFake.on('* /*', notFound())
  signedIn()
  apiFake.on('GET /api/v1/workspaces', apiFake.ok({
    workspaces: [{ workspace_id: 'ws_default', is_default: true, capabilities: everything(WORKSPACE_ACTIONS, 'admin') }],
  }))
  apiFake.on('GET /api/v1/me/ui-settings', apiFake.ok({ settings: { designer_taskbar_style: 'modern' } }))
  apiFake.on('GET /api/v1/projects/:project/capabilities', apiFake.ok({ capabilities: everything(PROJECT_ACTIONS, 'role_admin') }))
  apiFake.on('GET /api/v1/projects/:project/groups/tree', apiFake.ok({ data: { nodes: options.tree } }))
  apiFake.on('GET /api/v1/projects/:project/git/status', apiFake.ok({
    ok: true, status: { enabled: true, base_branch: 'v0.2', base_branch_configured: true, slots: [] },
  }))
  apiFake.on('GET /api/v1/projects/:project/git/groups/:group/tree', apiFake.ok({ data: { branch: 'flow', commit: 'c0ffee', nodes: [] } }))
  apiFake.on('GET /api/v1/projects/:project/git/groups/:group/changes', (request) => apiFake.ok({
    data: { group_id: decodeURIComponent(request.path.split('/')[7] ?? ''), branch: 'flow', commit: 'c0ffee', base_branch: 'v0.2', changes: [] },
  }))
  apiFake.on('GET /api/v1/ai-invoke/active', (request) => apiFake.ok({ ok: true, active: false, group_id: request.query.group_id }))
  apiFake.on('GET /api/v1/ai-invoke/project-activity', apiFake.ok({ ok: true, flows: [] }))
  // The real Designer keeps the Flow read-only until its archive read confirms it is active.
  apiFake.on('GET /api/v1/flows/:flow/archive', apiFake.ok({ ok: true, archived: false, eligible: false, reason: 'run_not_completed' }))
  apiFake.on('GET /api/v1/flows/:flow/canvas', (request) => options.canvas(flowOf(request), request))
  if (options.document) {
    apiFake.on('GET /api/v1/documents/:doc', (request) => options.document!(decodeURIComponent(request.path.split('/')[4] ?? ''), request))
  }
  apiFake.on('PUT /api/v1/flows/:flow/canvas/layout', (request) => {
    const positions = (request.body as { positions?: Put['positions'] }).positions ?? []
    for (const p of positions) saved[p.node_key] = [p.x, p.y]
    return options.saveAnswer?.(flowOf(request), positions)
      ?? apiFake.ok({ ok: true, saved_positions: positions.length, viewport_saved: false, ignored: [] })
  })

  return {
    saved,
    mount: async () => {
      const { wrapper } = await mountApp(ShellHost)
      await settle(3)
      return wrapper
    },
  }
}

const labelOf = (r: { find: (selector: string) => { text: () => string } }) => r.find('[data-test="project-explorer-label"]').text()

function explorerRow(w: VueWrapper, label: string) {
  const found = w.findAll('[data-explorer-row]').find((r) => labelOf(r) === label)
  if (!found) throw new Error(`row not rendered: ${label}`)
  return found.find('.explorer-row')
}

export async function doubleClick(w: VueWrapper, label: string) {
  for (const [type, detail] of [['click', 1], ['click', 2], ['dblclick', 2]] as const) {
    explorerRow(w, label).element.dispatchEvent(new MouseEvent(type, { bubbles: true, cancelable: true, detail }))
    await settle()
  }
  await settle(3)
}

/** Open a Flow by its row, unfolding the Group `UI improvements` first when the row is not shown yet. */
export async function openFlow(w: VueWrapper, label: string) {
  if (!w.findAll('[data-explorer-row]').some((r) => labelOf(r) === label)) await doubleClick(w, 'UI 개선')
  await doubleClick(w, label)
}

/** Where the Canvas draws a card (its Vue Flow transform). */
export function cardAt(w: VueWrapper, id: string): Pos {
  const style = w.get(`.vue-flow__node[data-id="${id}"]`).attributes('style') ?? ''
  const match = /translate\((-?[\d.]+)px,\s*(-?[\d.]+)px\)/.exec(style)
  if (!match) throw new Error(`no position for ${id}: ${style}`)
  return [Number(match[1]), Number(match[2])]
}
export const cardsAt = (w: VueWrapper, ids: readonly string[]): Pos[] => ids.map((id) => cardAt(w, id))
export const cardMap = (w: VueWrapper, ids: readonly string[]): Positions => Object.fromEntries(ids.map((id) => [id, cardAt(w, id)]))

export const tool = (w: VueWrapper, command: string) => w.get(`[data-test="designer-tool"][data-command="${command}"]`)
export const disabled = (el: { attributes: (name: string) => string | undefined }) => el.attributes('disabled') !== undefined
export const canvasEl = (w: VueWrapper) => w.get('[data-test="designer-canvas"]')

export async function openArrange(w: VueWrapper) {
  if (!w.find('[data-test="designer-arrange-menu"]').exists()) await w.get('[data-tool="arrange"]').trigger('click')
  return w.get('[data-test="designer-arrange-menu"]')
}

export async function editMenu(w: VueWrapper) {
  await w.get('[data-test="designer-menu"][data-menu="edit"]').trigger('click')
  return w.get('[data-test="designer-menu-pop"][data-menu="edit"]')
}

export async function editCommand(w: VueWrapper, command: string) {
  const menu = await editMenu(w)
  if (command.startsWith('edit.auto-layout-')) await menu.get('[data-sub="arrange"]').trigger('click')
  await menu.get(`[data-test="designer-menu-item"][data-command="${command}"]`).trigger('click')
  await settle(3)
}

export async function chooseDensity(w: VueWrapper, level: string, from: 'toolbar' | 'menu') {
  if (from === 'toolbar') {
    await w.get(`[data-test="designer-tool-density"] [data-density="${level}"]`).trigger('click')
  } else {
    await w.get('[data-test="designer-menu"][data-menu="view"]').trigger('click')
    await w.get('[data-test="designer-menu-sub"][data-sub="density"]').trigger('click')
    await w.get(`[data-test="designer-menu-density"][data-density="${level}"]`).trigger('click')
  }
  await settle(3)
}

/** The density the Toolbar radios and the View menu each show. */
export async function shownDensity(w: VueWrapper) {
  const radio = w.get('[data-test="designer-tool-density"] [aria-checked="true"]').attributes('data-density')
  await w.get('[data-test="designer-menu"][data-menu="view"]').trigger('click')
  await w.get('[data-test="designer-menu-sub"][data-sub="density"]').trigger('click')
  const menu = w.get('[data-test="designer-menu-density"][aria-checked="true"]').attributes('data-density')
  await w.get('[data-test="designer-menu"][data-menu="view"]').trigger('click')
  return [radio, menu]
}

/** Let the layout saves that are due go out. */
export const waitSaves = () => settle(3)

export type DragResult = { halfway: Positions; end: Positions }

/**
 * Drag `ids` (the first under the pointer) by a pointer offset the way Vue Flow does: drag start, then each
 * move puts every dragged card at its start + the pointer offset so far and reports the drag; the drop follows.
 * Returns the cards as shown halfway and at the end of the drag (before the drop).
 */
export async function dragCards(w: VueWrapper, flowId: string, ids: readonly string[], by: Pos): Promise<DragResult> {
  const flow = useVueFlow(`designer-canvas:${flowId}`)
  const nodes = ids.map((id) => flow.findNode(id)!) as GraphNode[]
  const starts = nodes.map((node) => ({ ...node.position }))
  const params = (event: MouseEvent) => ({ event, node: nodes[0], nodes, intersections: undefined }) as never
  flow.emits.nodeDragStart(params(new MouseEvent('mousedown')))
  const shown: Positions[] = []
  for (const part of [0.5, 1]) {
    nodes.forEach((node, index) => {
      node.position = { x: starts[index].x + by[0] * part, y: starts[index].y + by[1] * part }
    })
    flow.emits.nodeDrag(params(new MouseEvent('mousemove')))
    await settle(3)
    shown.push(cardMap(w, ids))
  }
  flow.emits.nodeDragStop(params(new MouseEvent('mouseup')))
  await settle(3)
  return { halfway: shown[0], end: shown[1] }
}
