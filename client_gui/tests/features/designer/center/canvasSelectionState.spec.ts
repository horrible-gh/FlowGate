import { describe, expect, it } from 'vitest'
import { toVueFlowNodes } from '@/features/designer/center/canvas/vueFlowMapping'
import { clampGroupToCanvas, createCanvasViewState, setViewSelection } from '@/features/designer/center/canvasView'
import { selectionGraph } from '@testkit/seed/features/designer/center/canvasSelectionFixtures'

describe('Selection state', () => {
  it('keeps selectedNodeId as the Node of a one-Node Selection only', () => {
    const view = createCanvasViewState()
    expect(view).toEqual({ viewport: null, selectedNodeIds: [], selectedNodeId: null })
    expect(setViewSelection(view, ['a'])).toBe(true)
    expect(view).toMatchObject({ selectedNodeIds: ['a'], selectedNodeId: 'a' })
    expect(setViewSelection(view, ['a', 'b', 'a'])).toBe(true)
    expect(view).toMatchObject({ selectedNodeIds: ['a', 'b'], selectedNodeId: null })
    expect(setViewSelection(view, ['a', 'b'])).toBe(false)
    setViewSelection(view, [])
    expect(view).toMatchObject({ selectedNodeIds: [], selectedNodeId: null })
  })
})

describe('group clamp', () => {
  it('moves a dropped group back over the origin as a whole, keeping its relative layout', () => {
    const drops = clampGroupToCanvas([
      { nodeId: 'a', x: -40, y: 30 },
      { nodeId: 'b', x: 220, y: -10 },
    ])
    expect(drops).toEqual([
      { nodeId: 'a', x: 0, y: 40 },
      { nodeId: 'b', x: 260, y: 0 },
    ])
    expect(drops[1].x - drops[0].x).toBe(260)
    expect(drops[0].y - drops[1].y).toBe(40)
  })

  it('clamps one Node as before and leaves a group inside the Canvas untouched', () => {
    expect(clampGroupToCanvas([{ nodeId: 'a', x: -15, y: -7 }])).toEqual([{ nodeId: 'a', x: 0, y: 0 }])
    expect(clampGroupToCanvas([{ nodeId: 'a', x: 15, y: -7 }])).toEqual([{ nodeId: 'a', x: 15, y: 0 }])
    const inside = [
      { nodeId: 'a', x: 5, y: 6 },
      { nodeId: 'b', x: 300, y: 7 },
    ]
    expect(clampGroupToCanvas(inside)).toEqual(inside)
    expect(clampGroupToCanvas([])).toEqual([])
  })
})

describe('Vue Flow mapping of the Selection', () => {
  it('outside select mode nodes map as before and never stay selected for the library', () => {
    const nodes = toVueFlowNodes(selectionGraph(), ['a', 'b'])
    expect(nodes.map((n) => n.data!.selected)).toEqual([true, true, false])
    for (const node of nodes) expect(node).toMatchObject({ selectable: false, selected: false })
    expect(nodes.map((n) => n.draggable)).toEqual([true, true, false])
  })

  it('in select mode nodes are selectable and only selected movable nodes can be dragged', () => {
    const nodes = toVueFlowNodes(selectionGraph(), ['a', 'c'], new Map(), { selectMode: true })
    expect(nodes.map((n) => [n.id, n.selectable, n.selected, n.draggable])).toEqual([
      ['a', true, true, true],
      ['b', true, false, false],
      ['c', true, true, false],
    ])
  })
})
