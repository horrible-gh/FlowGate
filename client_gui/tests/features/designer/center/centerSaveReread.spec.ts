import { beforeEach, describe, expect, it } from 'vitest'
import { canvas } from '@testkit/seed/features/designer/center/canvasReadFixture'
import { fakeClock, type FakeClock } from '@testkit/time/fakeClock'
import { createDesignerCenterSession, type DesignerCenterSession } from '@/features/designer/center/designerCenterSession'
import type { FlowGraphSource } from '@/features/designer/center/graph/flowGraphSource'
import { toFlowGraph } from '@/features/designer/center/graph/serverFlowGraphSource'

// The server keeps doc:a's x; a read takes the value of the moment it goes out.
let clock: FakeClock
let serverX: number
let reads: Array<() => void>
let saves: Array<{ ok: (ignored?: string[]) => void; fail: () => void }>

function source(): FlowGraphSource {
  return {
    isSample: false,
    loadGraph: (_p, flowId) => {
      const x = serverX
      const graph = toFlowGraph(canvas({ flowId }))
      return new Promise((ok) => reads.push(() => ok({ ...graph, nodes: graph.nodes.map((n) => (n.id === 'doc:a' ? { ...n, x } : n)) })))
    },
    saveLayout: (_p, _flowId, change) =>
      new Promise((ok, fail) => saves.push({
        ok: (ignored = []) => {
          const moved = change.positions.find((p) => p.nodeId === 'doc:a')
          if (moved && !ignored.includes('doc:a')) serverX = moved.x
          ok({ ignoredNodeIds: ignored })
        },
        fail: () => fail(new Error('network')),
      })),
  }
}

async function ready(): Promise<DesignerCenterSession> {
  const center = createDesignerCenterSession({ source: source(), layoutSaveDelayMs: 50 })
  center.setProject('p')
  center.openFlow({ projectId: 'p', flowId: 'f1', flowName: 'F1' })
  reads.shift()!()
  await clock.advance(0)
  return center
}

const xOf = (center: DesignerCenterSession) => {
  const load = center.state.graphs.f1
  if (load?.status !== 'ready') throw new Error('graph not ready')
  return load.graph.nodes.find((n) => n.id === 'doc:a')!.x
}

beforeEach(() => {
  clock = fakeClock()
  serverX = 0
  reads = []
  saves = []
})

describe('Center session — re-read after an ignored / failed save vs. later moves', () => {
  it('reads only after the later save of the Flow settles, not right after the ignored answer', async () => {
    const center = await ready()
    center.moveNode('f1', 'doc:a', 10, 10)
    await clock.advance(50)
    center.moveNode('f1', 'doc:a', 20, 20)
    await clock.advance(50)
    saves[0].ok(['slot_b'])
    await clock.advance(0)
    expect([reads.length, saves.length, xOf(center)]).toEqual([0, 2, 20])
    saves[1].ok()
    await clock.advance(0)
    expect(reads).toHaveLength(1)
    reads.shift()!()
    await clock.advance(0)
    expect([xOf(center), serverX]).toEqual([20, 20])
  })

  it('a re-read answered while a later save is running keeps the moved Node, then reads again', async () => {
    const center = await ready()
    center.moveNode('f1', 'doc:a', 10, 10)
    await clock.advance(50)
    saves[0].fail()
    await clock.advance(0)
    expect(reads).toHaveLength(1)
    center.moveNode('f1', 'doc:a', 30, 30)
    await clock.advance(50)
    expect(saves).toHaveLength(2)
    reads.shift()!()
    await clock.advance(0)
    expect([xOf(center), reads.length]).toEqual([30, 0])
    saves[1].ok()
    await clock.advance(0)
    expect(reads).toHaveLength(1)
    reads.shift()!()
    await clock.advance(0)
    expect([xOf(center), serverX]).toEqual([30, 30])
  })

  it('a re-read older than a move whose save already settled keeps the move and reads again at once', async () => {
    const center = await ready()
    center.moveNode('f1', 'doc:a', 10, 10)
    await clock.advance(50)
    saves[0].ok(['slot_b'])
    await clock.advance(0)
    expect(reads).toHaveLength(1)
    center.moveNode('f1', 'doc:a', 40, 40)
    await clock.advance(50)
    saves[1].ok()
    await clock.advance(0)
    expect([reads.length, serverX]).toEqual([1, 40])
    reads.shift()!()
    await clock.advance(0)
    expect([xOf(center), reads.length]).toEqual([40, 1])
    reads.shift()!()
    await clock.advance(0)
    expect([xOf(center), reads.length]).toEqual([40, 0])
  })
})
