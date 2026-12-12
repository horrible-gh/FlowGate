import { beforeEach, describe, expect, it } from 'vitest'
import { VueFlow, type GraphNode } from '@testkit/seed/features/designer/vueFlowAccess'
import { elementSize } from '@testkit/browser/elementSize'
import { resizeObserverFake } from '@testkit/browser/resizeObserverFake'
import { fakeClock, type FakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import {
  flowOf,
  mountCanvasScreen,
  runDueSaves,
  selectedCards,
  selectionGraph,
  selectionIds,
  selectionSession,
  shownNode,
} from '@testkit/seed/features/designer/center/canvasSelectionFixtures'
import type { DesignerCenterSession } from '@/features/designer/center/designerCenterSession'
import type { FlowGraph } from '@/features/designer/center/graph/flowGraph'
import type { FlowLayoutChange } from '@/features/designer/center/graph/flowGraphSource'

let saves: FlowLayoutChange[]
let graph: FlowGraph
let center: DesignerCenterSession
let clock: FakeClock

beforeEach(() => {
  resizeObserverFake()
  elementSize(HTMLElement.prototype, { width: 800, height: 600 })
  saves = []
  graph = selectionGraph()
  clock = fakeClock()
})

const flow = () => flowOf()
const selection = () => selectionIds(center)

async function mountCanvas() {
  center = selectionSession(() => graph, saves)
  return mountCanvasScreen(center)
}

describe('FlowCanvas — select mode with the real Vue Flow', () => {
  it('select mode off keeps the earlier Canvas settings: drag pans, a card click selects one card', async () => {
    const w = await mountCanvas()
    const vf = w.findComponent(VueFlow)
    expect(vf.props()).toMatchObject({
      elementsSelectable: false,
      selectionKeyCode: null,
      multiSelectionKeyCode: null,
      panOnDrag: true,
      panOnScroll: false,
      zoomOnScroll: true,
    })
    expect(w.get('[data-test="designer-canvas"]').attributes('data-select-mode')).toBe('false')
    await w.get('.vue-flow__node[data-id="a"]').trigger('click')
    await w.get('.vue-flow__node[data-id="b"]').trigger('click')
    await settle(4)
    expect(selection()).toEqual(['b'])
    expect(selectedCards(w)).toEqual(['b'])
  })

  it('select mode on: drag selects nodes, the wheel zooms and Vue Flow multi-selection is on', async () => {
    const w = await mountCanvas()
    center.setSelectMode(true)
    await settle(4)
    expect(w.findComponent(VueFlow).props()).toMatchObject({
      elementsSelectable: true,
      selectionKeyCode: true,
      multiSelectionKeyCode: true,
      selectNodesOnDrag: false,
      panOnDrag: false,
      panOnScroll: false,
      zoomOnScroll: true,
    })
    expect(w.get('[data-test="designer-canvas"]').attributes('data-select-mode')).toBe('true')
    expect(flow().multiSelectionActive.value).toBe(true)
    expect(w.find('.vue-flow__pane.selection').exists()).toBe(true)
  })

  it('select mode on: a card click adds it to the Selection and a second click removes it', async () => {
    const w = await mountCanvas()
    center.setSelectMode(true)
    await settle(4)
    await w.get('.vue-flow__node[data-id="a"]').trigger('click')
    await settle(4)
    await w.get('.vue-flow__node[data-id="c"]').trigger('click')
    await settle(4)
    expect(selection()).toEqual(['a', 'c'])
    expect(selectedCards(w)).toEqual(['a', 'c'])
    expect(flow().findNode('a')!.selected).toBe(true)
    expect(center.activeSelectedNode.value).toBeNull()

    await w.get('.vue-flow__node[data-id="a"]').trigger('click')
    await settle(4)
    expect(selection()).toEqual(['c'])
    expect(center.activeSelectedNode.value?.id).toBe('c')
  })

  it('select mode on: several reported changes in one tick build on each other', async () => {
    await mountCanvas()
    center.setSelectMode(true)
    await settle(4)
    flow().emits.nodesChange([{ type: 'select', id: 'a', selected: true }])
    flow().emits.nodesChange([{ type: 'select', id: 'b', selected: true }])
    await settle(4)
    expect(selection()).toEqual(['a', 'b'])
    flow().emits.nodesChange([{ type: 'position', id: 'a', dragging: false } as never])
    await settle(4)
    expect(selection()).toEqual(['a', 'b'])
  })

  it('dragging the selection moves its movable cards together, clamped as a group and saved', async () => {
    const w = await mountCanvas()
    center.selectAll('f1')
    await settle(4)
    // Only selected movable cards are dragged: c is selected but stays.
    expect(['a', 'b', 'c'].map((id) => flow().findNode(id)!.draggable)).toEqual([true, true, false])
    const dropped = ['a', 'b'].map((id) => {
      const node = flow().findNode(id)!
      return { ...node, position: { x: node.position.x - 40, y: node.position.y + 30 } } as GraphNode
    })
    flow().emits.nodeDragStop({ event: new MouseEvent('mouseup'), node: dropped[0], nodes: dropped, intersections: undefined } as never)
    await settle(4)
    expect(shownNode(center, 'a')).toMatchObject({ x: 0, y: 30 })
    expect(shownNode(center, 'b')).toMatchObject({ x: 260, y: 30 })
    expect(shownNode(center, 'c')).toMatchObject({ x: 100, y: 200 })
    await runDueSaves(clock)
    expect(saves).toEqual([
      {
        positions: [
          { nodeId: 'a', x: 0, y: 30 },
          { nodeId: 'b', x: 260, y: 30 },
        ],
        viewport: null,
      },
    ])
    // The edge and the cards follow the stored positions.
    expect(flow().findNode('b')!.position).toEqual({ x: 260, y: 30 })
    expect(selectedCards(w)).toEqual(['a', 'b', 'c'])
  })

  it('a group dropped past the left edge and clamped back to where it was is drawn there again', async () => {
    const w = await mountCanvas()
    center.selectAll('f1')
    await settle(4)
    const before = JSON.stringify(center.state.graphs.f1)
    // Vue Flow's own drag: a and b are moved 40 to the left only (a past the Canvas origin).
    flow().updateNodePositions(
      ['a', 'b'].map((id) => {
        const node = flow().findNode(id)!
        const from = { ...node.position }
        return { id, from, position: { x: from.x - 40, y: from.y }, distance: { x: 0, y: 0 }, dimensions: node.dimensions }
      }) as never,
      true,
      true,
    )
    await settle(4)
    expect(flow().findNode('a')!.position).toEqual({ x: -40, y: 0 })
    expect(flow().findNode('b')!.position).toEqual({ x: 220, y: 0 })
    // The drop hands the dragged Vue Flow Nodes themselves.
    const dragged = ['a', 'b'].map((id) => flow().findNode(id)!)
    flow().emits.nodeDragStop({ event: new MouseEvent('mouseup'), node: dragged[0], nodes: dragged, intersections: undefined } as never)
    await settle(4)
    // The group clamp brings it back to (0,0) / (260,0): the Graph is unchanged and nothing is saved ...
    expect(JSON.stringify(center.state.graphs.f1)).toBe(before)
    await runDueSaves(clock)
    expect(saves).toEqual([])
    // ... and the Canvas shows the cards (and draws their edge) at the Graph positions again.
    for (const id of ['a', 'b']) {
      const node = flow().findNode(id)!
      expect(node.position).toEqual({ x: shownNode(center, id)!.x, y: shownNode(center, id)!.y })
      expect({ x: node.computedPosition.x, y: node.computedPosition.y }).toEqual({ x: shownNode(center, id)!.x, y: shownNode(center, id)!.y })
    }
    expect(w.get('.vue-flow__node[data-id="a"]').attributes('style')).toContain('translate(0px,0px)')
    expect(w.get('.vue-flow__node[data-id="b"]').attributes('style')).toContain('translate(260px,0px)')
  })

  it('turning the mode off clears the multi-Selection on screen and in Vue Flow, nothing else', async () => {
    const w = await mountCanvas()
    center.selectAll('f1')
    await settle(4)
    center.setSelectMode(false)
    await settle(4)
    expect(selectedCards(w)).toEqual([])
    expect(['a', 'b', 'c'].map((id) => flow().findNode(id)!.selected)).toEqual([false, false, false])
    expect(['a', 'b', 'c'].map((id) => flow().findNode(id)!.draggable)).toEqual([true, true, false])
    expect(flow().multiSelectionActive.value).toBe(false)
    expect(w.findComponent(VueFlow).props('panOnDrag')).toBe(true)
  })

  it('a Canvas first shown while the mode is on toggles on click too', async () => {
    center = selectionSession(() => graph, saves)
    center.setSelectMode(true)
    const w = await mountCanvasScreen(center)
    expect(flow().multiSelectionActive.value).toBe(true)
    await w.get('.vue-flow__node[data-id="a"]').trigger('click')
    await settle(4)
    await w.get('.vue-flow__node[data-id="b"]').trigger('click')
    await settle(4)
    expect(selection()).toEqual(['a', 'b'])
  })
})
