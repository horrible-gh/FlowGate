import { beforeEach, describe, expect, it } from 'vitest'
import { canvas } from '@testkit/seed/features/designer/center/canvasReadFixture'
import { fakeClock, type FakeClock } from '@testkit/time/fakeClock'
import { createDesignerCenterSession, type DesignerCenterSession } from '@/features/designer/center/designerCenterSession'
import type { FlowGraphChangeHandlers, FlowGraphSource, FlowLayoutChange } from '@/features/designer/center/graph/flowGraphSource'
import { toFlowGraph } from '@/features/designer/center/graph/serverFlowGraphSource'

const DRAIN_MS = 5000 // long enough for every save and re-read in this file
let clock: FakeClock
let loads: number
let saves: FlowLayoutChange[]
let release: Array<() => void>
let handlers: FlowGraphChangeHandlers | null
let watched: string[]
let stops: number

function source(): FlowGraphSource {
  return {
    isSample: false,
    loadGraph: async (_p, flowId) => {
      loads += 1
      return toFlowGraph(canvas({ flowId }))
    },
    saveLayout: (_p, _flowId, change) => {
      saves.push(change)
      return new Promise((ok) => release.push(() => ok({ ignoredNodeIds: [] })))
    },
    watchChanges: (projectId, h) => {
      watched.push(projectId)
      handlers = h
      return () => {
        stops += 1
      }
    },
  }
}

async function ready(): Promise<DesignerCenterSession> {
  const center = createDesignerCenterSession({ source: source(), layoutSaveDelayMs: 50 })
  center.setProject('p')
  center.openFlow({ projectId: 'p', flowId: 'f1', flowName: 'F1' })
  center.openFlow({ projectId: 'p', flowId: 'f2', flowName: 'F2' })
  await clock.advance(DRAIN_MS)
  return center
}

beforeEach(() => {
  clock = fakeClock()
  loads = 0
  saves = []
  release = []
  handlers = null
  watched = []
  stops = 0
})

describe('Center session — Graph changed in another tab / device', () => {
  it('reads a changed open Flow again while still showing it, and every open Flow after a resync', async () => {
    const center = await ready()
    expect(watched).toEqual(['p'])
    const shown = center.state.graphs.f1
    handlers!.changed('f1')
    expect(center.state.graphs.f1).toBe(shown)
    await clock.advance(DRAIN_MS)
    expect(loads).toBe(3)
    expect(center.state.graphs.f1?.status).toBe('ready')
    expect(center.state.graphs.f1).not.toBe(shown)
    handlers!.changed('not-open')
    await clock.advance(DRAIN_MS)
    expect(loads).toBe(3)
    handlers!.resync()
    await clock.advance(DRAIN_MS)
    expect(loads).toBe(5)
  })

  it('waits with the re-read until this tab\'s waiting / running save of the Flow settles', async () => {
    const center = await ready()
    center.moveNode('f1', 'doc:a', 7, 7)
    handlers!.changed('f1')
    await clock.advance(50)
    expect(saves).toHaveLength(1)
    handlers!.changed('f1')
    await clock.advance(0)
    expect(loads).toBe(2)
    release[0]()
    await clock.advance(DRAIN_MS)
    expect(loads).toBe(3)
    expect(center.state.graphs.f1?.status).toBe('ready')
  })

  it('watches the projects of open tabs and stops watching on close or dispose, sending what is pending', async () => {
    const center = await ready()
    center.moveNode('f1', 'doc:a', 1, 2)
    center.setProject('q')
    expect([watched, stops, saves.length]).toEqual([['p'], 0, 0])
    center.openFlow({ projectId: 'q', flowId: 'q1', flowName: 'Q1' })
    expect([watched, stops, saves.length]).toEqual([['p', 'q'], 0, 0])
    center.closeProjectTabs('p')
    expect([watched, stops, saves.length]).toEqual([['p', 'q'], 1, 1])
    center.dispose()
    expect(stops).toBe(2)
  })
})
