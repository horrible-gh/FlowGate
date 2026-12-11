// A Designer Shell with one Flow of three movable cards whose saved positions the server hands back, and the readers of its Canvas grid and MiniMap.
import type { VueWrapper } from '@vue/test-utils'
import { useVueFlow } from '@vue-flow/core'
import { apiFake } from '@testkit/network/apiFake'
import { settle } from '@testkit/time/settle'
import { flowTree, openFlow, startShellScene, type Pos, type Positions } from '@testkit/seed/features/designer/shell/shellScene'

export const FLOW = 'p.ui.0002'
export const R = `doc:${FLOW}.0001-R`
export const N = `doc:${FLOW}.0002-N`
export const D = `doc:${FLOW}.0003-D`
export const ALL = [R, N, D]
export const LEFT: Positions = { [R]: [0, 0], [N]: [300, 120], [D]: [90, 400] }

/** Three movable document cards (R → N joined by an execution Edge), at their saved positions if any. */
function canvasResponse(flowId: string, saved: Positions) {
  const card = (key: string, type: string, kind: string) => {
    const [x, y] = saved[key] ?? LEFT[key]
    return {
      node_key: key, identity_source: 'document', origin: 'document', kind, doc_type: type,
      title: `${type} card`, state: 'done', position: { x, y, source: 'saved' }, editable: { move: true, structure: false },
      document: null, slot: null, graph_node: null, node_run: null,
    }
  }
  return {
    ok: true,
    flow_id: flowId,
    project_id: 'p',
    ownership: { state: 'unassigned', sequence_root_doc_id: null, graph_revision_no: null, assigned_at: null },
    projection: 'documents',
    view: null,
    graph: { draft: null, latest_revision_no: null, root_binding: null },
    nodes: [card(R, 'R', 'requirement'), card(N, 'N', 'research'), card(D, 'D', 'design')],
    edges: [{
      edge_id: `seq:${R}>${N}`, edge_class: 'execution', origin: 'sequence',
      source: R, target: N, relation: null, condition: null, editable: false,
    }],
    external_relations: [],
    viewport: null,
    run: null,
    identity: { sequence_tag: null, rematched: false, retired_node_keys: [] },
    collapsed: { applied: [], ignored_keys: [], hidden_counts: {} },
  }
}

/** The Shell scene of the Flow `Canvas`; what the layout saves store (`scene.saved`) is what the next Canvas read answers. */
export function startDensityScene() {
  const saved: Positions = {}
  return startShellScene({
    tree: flowTree([[FLOW, 'Canvas']]),
    saved,
    canvas: (flowId) => apiFake.ok(canvasResponse(flowId, saved)),
  })
}

export const openCanvasFlow = (w: VueWrapper) => openFlow(w, 'Canvas')

export const moved = (by: Pos, ids = ALL): Positions =>
  Object.fromEntries(ids.map((id) => [id, [LEFT[id][0] + by[0], LEFT[id][1] + by[1]] as Pos]))

/** The MiniMap's card boxes and Edge lines, as drawn. */
export function miniMap(w: VueWrapper) {
  const nodes = Object.fromEntries(
    w.findAll('[data-test="designer-minimap-node"]').map((el) => [el.attributes('data-node-id'), [Number(el.attributes('x')), Number(el.attributes('y'))]]),
  )
  const edges = w.findAll('[data-test="designer-minimap-edge"]').map((el) => ['x1', 'y1', 'x2', 'y2'].map((a) => Number(el.attributes(a))))
  return { nodes, edges }
}

export const shownZoom = (w: VueWrapper) => w.get('[data-test="designer-tool-zoom"]').attributes('data-zoom')

/** The Canvas dot grid as drawn (null = none): its numbers and the CSS background that places the dots. */
export function gridOf(w: VueWrapper) {
  const el = w.find('[data-test="designer-canvas-grid"]')
  if (!el.exists()) return null
  const style = (el.element as HTMLElement).style
  const [x, y] = el.attributes('data-grid-origin')!.split(' ').map(Number)
  return {
    gap: Number(el.attributes('data-grid-gap')),
    size: Number(el.attributes('data-grid-size')),
    x,
    y,
    backgroundSize: style.backgroundSize,
    backgroundPosition: style.backgroundPosition,
  }
}

/** Vue Flow's own transform of the Canvas: what the cards are drawn with. */
export const viewOf = () => ({ ...useVueFlow(`designer-canvas:${FLOW}`).viewport.value })

/**
 * Whether a Graph point (a card's top-left corner) is drawn on a dot: the screen point Vue Flow draws it at
 * (translation + point × zoom) against the dot centres the CSS background draws (its position + half a tile,
 * then every tile).
 */
export function onDot(w: VueWrapper, point: readonly [number, number]): boolean {
  const grid = gridOf(w)
  if (!grid) return false
  const view = viewOf()
  const [left, top] = grid.backgroundPosition.split(' ').map((v) => Number.parseFloat(v))
  const tile = Number.parseFloat(grid.backgroundSize.split(' ')[0])
  return [
    [view.x + point[0] * view.zoom, left],
    [view.y + point[1] * view.zoom, top],
  ].every(([screen, start]) => {
    const tiles = (screen - (start + tile / 2)) / tile
    return Math.abs(tiles - Math.round(tiles)) < 1e-6
  })
}

export async function zoomTo(w: VueWrapper, percent: string) {
  await w.get('[data-test="designer-tool-zoom"]').setValue(percent)
  await settle(3)
}

export async function viewMenuCommand(w: VueWrapper, command: string) {
  await w.get('[data-test="designer-menu"][data-menu="view"]').trigger('click')
  await w.get(`[data-test="designer-menu-item"][data-command="${command}"]`).trigger('click')
  await settle(3)
}
