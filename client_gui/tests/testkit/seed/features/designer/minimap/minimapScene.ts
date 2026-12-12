// Flow graphs, a graph source and a mounted Center column for the MiniMap specs.
import { serveIdleCanvasCompanions } from '@testkit/seed/features/designer/center/canvasCompanionReads'
import type { VueWrapper } from '@vue/test-utils'
import { elementSize } from '@testkit/browser/elementSize'
import { resizeObserverFake } from '@testkit/browser/resizeObserverFake'
import { mountApp } from '@testkit/mount/mountApp'
import { settle } from '@testkit/time/settle'
import { createDesignerCenterSession, type DesignerCenterSession } from '@/features/designer/center/designerCenterSession'
import type { FlowGraph } from '@/features/designer/center/graph/flowGraph'
import type { FlowGraphSource, FlowLayoutChange } from '@/features/designer/center/graph/flowGraphSource'
import DesignerCenterColumn from '@/features/designer/shell/DesignerCenterColumn.vue'

export const BOX = { left: 10, top: 20, width: 200, height: 200 }

export const graphOf = (flowId: string, extra: Partial<FlowGraph> = {}): FlowGraph => ({
  flowId,
  nodes: [
    { id: `${flowId}:n1`, kind: 'requirement', title: '요구', x: 0, y: 0, movable: true },
    { id: `${flowId}:n2`, kind: 'task', title: '작업', x: 400, y: 100, movable: true },
  ],
  edges: [
    { id: `${flowId}:e1`, source: `${flowId}:n1`, target: `${flowId}:n2`, edgeClass: 'execution' },
    { id: `${flowId}:r1`, source: `${flowId}:n2`, target: `${flowId}:n1`, edgeClass: 'reference' },
  ],
  ...extra,
})

/** A v0.1 Flow as the server Canvas read gives it: v0.1 ownership, no draft, nothing movable. */
export const legacyGraph = (flowId: string): FlowGraph => ({
  flowId,
  ownership: 'v01',
  draft: null,
  viewMode: null,
  nodes: [
    { id: `${flowId}:doc1`, kind: 'requirement', title: 'R0001', x: 0, y: 0, movable: false },
    { id: `${flowId}:doc2`, kind: 'task', title: 'T0002', x: 300, y: 0, movable: false },
    { id: `${flowId}:doc3`, kind: 'test', title: 'TR0003', x: 600, y: 0, movable: false },
  ],
  edges: [
    { id: `${flowId}:x1`, source: `${flowId}:doc1`, target: `${flowId}:doc2`, edgeClass: 'execution' },
    { id: `${flowId}:x2`, source: `${flowId}:doc2`, target: `${flowId}:doc3`, edgeClass: 'execution' },
  ],
})

/** Give the MiniMap's svg the box a browser would measure for it. */
export function sizeBox(wrapper: VueWrapper): void {
  elementSize(wrapper.get('[data-test="designer-minimap-svg"]').element, BOX)
}

export const nodeIds = (w: VueWrapper) => w.findAll('[data-test="designer-minimap-node"]').map((n) => n.attributes('data-node-id'))
export const edgeIds = (w: VueWrapper) => w.findAll('[data-test="designer-minimap-edge"]').map((n) => n.attributes('data-edge-id'))
export const viewRect = (w: VueWrapper) => {
  const rect = w.get('[data-test="designer-minimap-viewport"]')
  return ['x', 'y', 'width', 'height'].map((a) => Number(rect.attributes(a)))
}
export const canvasNodeIds = (w: VueWrapper) => w.findAll('[data-test="designer-canvas-node"]').map((n) => n.attributes('data-node-id'))

export interface ColumnScene {
  wrapper: VueWrapper
  center: DesignerCenterSession
  graphs: Record<string, FlowGraph>
  saves: Array<{ flowId: string; change: FlowLayoutChange }>
  open: (flowId: string) => Promise<void>
}

/** The Center column over a real Center session, with the Canvas measured as `width` x `height`. */
export async function mountColumn(width = 800, height = 600): Promise<ColumnScene> {
  serveIdleCanvasCompanions()
  resizeObserverFake()
  elementSize(HTMLElement.prototype, { width, height })
  const paneStyle = document.createElement('style')
  paneStyle.textContent = '.vue-flow__pane { z-index: 1; }'
  document.head.appendChild(paneStyle)
  const graphs: Record<string, FlowGraph> = { a: graphOf('a'), b: graphOf('b'), legacy: legacyGraph('legacy') }
  const saves: ColumnScene['saves'] = []
  const source: FlowGraphSource = {
    isSample: false,
    loadGraph: (_projectId, flowId) => Promise.resolve(graphs[flowId]),
    saveLayout: (_projectId, flowId, change) => {
      saves.push({ flowId, change })
      return Promise.resolve({ ignoredNodeIds: [] })
    },
  }
  const center = createDesignerCenterSession({ source, layoutSaveDelayMs: 0 })
  center.setProject('p')
  const { wrapper } = await mountApp(DesignerCenterColumn, { props: { center, bottomHeight: 240 } })
  const open = async (flowId: string) => {
    center.openFlow({ projectId: 'p', flowId, flowName: flowId })
    await settle(4)
  }
  return { wrapper, center, graphs, saves, open }
}
