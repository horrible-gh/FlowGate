import { beforeEach, describe, expect, it } from 'vitest'
import { canvas } from '@testkit/seed/features/designer/center/canvasReadFixture'
import { fakeClock, type FakeClock } from '@testkit/time/fakeClock'
import { createDesignerCenterSession, type DesignerCenterSession } from '@/features/designer/center/designerCenterSession'
import type { FlowGraphSource, FlowLayoutChange } from '@/features/designer/center/graph/flowGraphSource'
import { toFlowGraph } from '@/features/designer/center/graph/serverFlowGraphSource'

const DRAIN_MS = 5000 // long enough for every save and re-read in this file
let clock: FakeClock
let loads: number
let saves: Array<[string, FlowLayoutChange]>
let saveResult: () => Promise<{ ignoredNodeIds: readonly string[] }>

function source(): FlowGraphSource {
  return {
    isSample: false,
    loadGraph: async (_p, flowId) => {
      loads += 1
      return toFlowGraph(canvas({ flowId, viewport: { x: 10, y: 20, zoom: 0.5 } }))
    },
    saveLayout: async (_p, flowId, change) => {
      saves.push([flowId, change])
      return saveResult()
    },
  }
}

async function ready(): Promise<DesignerCenterSession> {
  const center = createDesignerCenterSession({ source: source(), layoutSaveDelayMs: 50 })
  center.setProject('p')
  center.openFlow({ projectId: 'p', flowId: 'f1', flowName: 'F1' })
  await clock.advance(DRAIN_MS)
  return center
}

const graphOf = (center: DesignerCenterSession) => {
  const load = center.state.graphs.f1
  if (load?.status !== 'ready') throw new Error('graph not ready')
  return load.graph
}

beforeEach(() => {
  clock = fakeClock()
  loads = 0
  saves = []
  saveResult = async () => ({ ignoredNodeIds: [] })
})

describe('Center session layout', () => {
  it('restores the saved Viewport of the read and reports no sample source', async () => {
    const center = await ready()
    expect(center.isSampleSource).toBe(false)
    expect(center.activeView.value!.viewport).toEqual({ x: 10, y: 20, zoom: 0.5 })
  })

  it('moves a movable Node at once and saves moves + committed Viewport in one batch', async () => {
    const center = await ready()
    center.moveNode('f1', 'slot_b', 300, 40)
    center.moveNode('f1', 'doc:a', 5, 5)
    center.commitViewport('f1', { x: -1, y: -2, zoom: 0.7 })
    expect(graphOf(center).nodes.find((n) => n.id === 'slot_b')).toMatchObject({ x: 300, y: 40, positionSource: 'saved' })
    expect(center.activeView.value!.viewport).toEqual({ x: -1, y: -2, zoom: 0.7 })
    expect(saves).toEqual([])
    await clock.advance(50)
    expect(saves).toEqual([['f1', {
      positions: [{ nodeId: 'slot_b', x: 300, y: 40 }, { nodeId: 'doc:a', x: 5, y: 5 }],
      viewport: { x: -1, y: -2, zoom: 0.7 },
    }]])
    expect(loads).toBe(1)
  })

  it('ignores a Node that is not movable or unknown, and a move to the same place', async () => {
    const center = await ready()
    const before = graphOf(center)
    center.moveNode('f1', 'doc:c', 999, 999)
    center.moveNode('f1', 'nope', 1, 1)
    center.moveNode('f1', 'doc:a', 0, 0)
    await clock.advance(100)
    expect(graphOf(center)).toBe(before)
    expect(saves).toEqual([])
  })

  it('checks ignored keys and retries an existing card or a failed transport without reverting the move', async () => {
    const center = await ready()
    saveResult = async () => ({ ignoredNodeIds: ['slot_b'] })
    center.moveNode('f1', 'slot_b', 1, 1)
    await clock.advance(50)
    expect([loads, saves.length]).toEqual([2, 1])
    expect(graphOf(center).nodes.find((n) => n.id === 'slot_b')).toMatchObject({ x: 1, y: 1 })
    saveResult = async () => ({ ignoredNodeIds: [] })
    await clock.advance(999)
    expect(saves).toHaveLength(1)
    await clock.advance(1)
    expect(saves).toHaveLength(2)
    expect(saves[1]).toEqual(saves[0])
    saveResult = async () => { throw new Error('network') }
    center.moveNode('f1', 'doc:a', 2, 2)
    await clock.advance(50)
    expect([loads, saves.length]).toEqual([2, 3])
    expect(graphOf(center).nodes.find((n) => n.id === 'doc:a')).toMatchObject({ x: 2, y: 2 })
    saveResult = async () => ({ ignoredNodeIds: [] })
    await clock.advance(1000)
    expect(saves[3]).toEqual(saves[2])
    expect(saves).toHaveLength(4)
  })

  it('sends what is pending when the tab closes, and keeps moves on screen only for a source without saveLayout', async () => {
    const center = await ready()
    center.moveNode('f1', 'doc:a', 9, 9)
    center.closeFlow('f1')
    expect(saves).toEqual([['f1', { positions: [{ nodeId: 'doc:a', x: 9, y: 9 }], viewport: null }]])

    const plain = createDesignerCenterSession({
      source: { isSample: false, loadGraph: async (_p, flowId) => toFlowGraph(canvas({ flowId })) },
    })
    plain.setProject('p')
    plain.openFlow({ projectId: 'p', flowId: 'f1', flowName: 'F1' })
    await clock.advance(DRAIN_MS)
    plain.moveNode('f1', 'doc:a', 3, 3)
    plain.commitViewport('f1', { x: 1, y: 1, zoom: 1 })
    expect(plain.activeView.value!.viewport).toEqual({ x: 1, y: 1, zoom: 1 })
    const load = plain.state.graphs.f1
    expect(load?.status === 'ready' && load.graph.nodes[0].x).toBe(3)
  })
})
