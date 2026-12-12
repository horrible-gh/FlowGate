import { beforeEach, describe, expect, it } from 'vitest'
import { useVueFlow } from '@testkit/seed/features/designer/vueFlowAccess'
import { elementSize } from '@testkit/browser/elementSize'
import { resizeObserverFake } from '@testkit/browser/resizeObserverFake'
import { fakeClock, type FakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { mountCanvasScreen, runDueSaves, selectionSession } from '@testkit/seed/features/designer/center/canvasSelectionFixtures'
import { CANVAS_MAX_ZOOM, CANVAS_MIN_ZOOM } from '@/features/designer/center/canvasView'
import type { DesignerCenterSession } from '@/features/designer/center/designerCenterSession'
import type { FlowGraph } from '@/features/designer/center/graph/flowGraph'
import type { FlowLayoutChange } from '@/features/designer/center/graph/flowGraphSource'

function graphOf(empty: boolean): FlowGraph {
  return {
    flowId: 'f1',
    ownership: 'v01',
    viewport: null,
    nodes: empty
      ? []
      : [
          { id: 'doc:r', kind: 'requirement', title: 'R', state: 'done', x: 0, y: 0, positionSource: 'auto', movable: true },
          { id: 'slot_d', kind: 'design', title: 'D', state: 'draft', x: 260, y: 0, positionSource: 'auto', movable: true },
        ],
    edges: empty ? [] : [{ id: 'seq:doc:r>slot_d', source: 'doc:r', target: 'slot_d', edgeClass: 'execution' }],
  } as unknown as FlowGraph
}

let saves: FlowLayoutChange[]
let center: DesignerCenterSession
let clock: FakeClock

beforeEach(() => {
  resizeObserverFake()
  elementSize(HTMLElement.prototype, { width: 800, height: 600 })
  saves = []
  clock = fakeClock()
})

async function mountWith(empty = false) {
  center = selectionSession(() => graphOf(empty), saves)
  return mountCanvasScreen(center)
}

const zoomOf = () => center.activeView.value!.viewport!.zoom

describe('Canvas view requests', () => {
  it('zooms in and out about the Canvas inside the zoom range and stores the result', async () => {
    const w = await mountWith()
    center.recordViewport('f1', { x: 0, y: 0, zoom: 1 })
    await settle(4)
    expect(center.requestView('f1', { kind: 'zoom-in' })).toBe(true)
    await settle(4)
    await runDueSaves(clock)
    expect(zoomOf()).toBeGreaterThan(1)
    expect(zoomOf()).toBeLessThanOrEqual(CANVAS_MAX_ZOOM)
    expect(w.get('[data-test="designer-canvas"]').attributes('data-zoom')).toBe(String(zoomOf()))
    expect(saves.at(-1)?.viewport?.zoom).toBe(zoomOf())

    center.requestView('f1', { kind: 'zoom-out' })
    await settle(4)
    await runDueSaves(clock)
    expect(zoomOf()).toBeCloseTo(1, 5)
  })

  it('zooms to a preset (100%) and clamps a preset outside the range', async () => {
    await mountWith()
    center.requestView('f1', { kind: 'zoom-to', zoom: 0.5 })
    await settle(4)
    expect(zoomOf()).toBe(0.5)
    center.requestView('f1', { kind: 'zoom-to', zoom: 1 })
    await settle(4)
    expect(zoomOf()).toBe(1)
    center.requestView('f1', { kind: 'zoom-to', zoom: 9 })
    await settle(4)
    expect(zoomOf()).toBe(CANVAS_MAX_ZOOM)
    center.requestView('f1', { kind: 'zoom-to', zoom: 0.01 })
    await settle(4)
    expect(zoomOf()).toBe(CANVAS_MIN_ZOOM)
  })

  it('fits the Nodes without enlarging beyond 1x, and stores it', async () => {
    await mountWith()
    center.requestView('f1', { kind: 'zoom-to', zoom: 2 })
    await settle(4)
    saves.length = 0
    // jsdom measures no Node: give them the size the browser would, or there is nothing to fit.
    const flow = useVueFlow('designer-canvas:f1')
    for (const id of ['doc:r', 'slot_d']) flow.findNode(id)!.dimensions = { width: 200, height: 80 }
    center.requestView('f1', { kind: 'fit' })
    await settle(4)
    await runDueSaves(clock)
    const viewport = center.activeView.value!.viewport!
    expect(viewport.zoom).toBeLessThanOrEqual(1)
    expect(viewport.zoom).toBeGreaterThanOrEqual(CANVAS_MIN_ZOOM)
    expect([viewport.x, viewport.y].every(Number.isFinite)).toBe(true)
    expect(saves.at(-1)?.viewport).toEqual({ ...viewport, width: 800 })
  })

  it('fits an empty Graph to the default view without failing', async () => {
    await mountWith(true)
    center.requestView('f1', { kind: 'zoom-to', zoom: 2 })
    await settle(4)
    center.requestView('f1', { kind: 'fit' })
    await settle(4)
    expect(center.activeView.value!.viewport).toEqual({ x: 0, y: 0, zoom: 1 })
  })

  it('refuses a request for a Flow without a ready Graph', async () => {
    await mountWith()
    expect(center.requestView('nope', { kind: 'fit' })).toBe(false)
    expect(center.viewRequest.value).toBeNull()
  })
})
