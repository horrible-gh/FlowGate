import { afterEach, describe, expect, it } from 'vitest'
import { settle } from '@testkit/time/settle'
import { createDesignerCenterSession, type DesignerCenterSession } from '@/features/designer/center/designerCenterSession'
import type { FlowGraph } from '@/features/designer/center/graph/flowGraph'
import type { FlowGraphChangeSignal, FlowGraphSource } from '@/features/designer/center/graph/flowGraphSource'

const P = 'p'
const F = 'p.ui.a'
const G = 'p.ui.b'

interface CountingSource extends FlowGraphSource {
  graphReads: string[]
  archiveReads: number
  /** When set, each Canvas read waits until the test answers it. */
  manual: boolean
  pending: Array<{ flowId: string; resolve: () => void; reject: (error: Error) => void }>
  changed: ((flowId: string, signal?: FlowGraphChangeSignal) => void) | null
  retitle: (title: string) => void
}

const graphOf = (flowId: string, title: string): FlowGraph => ({
  flowId,
  ownership: 'unassigned',
  viewMode: 'draft',
  draft: { version: 1, editable: true, confirmable: true, blockedReason: null, baseRevisionNo: null },
  nodes: [{ id: 'doc:root', kind: 'requirement', title, x: 0, y: 0, movable: true, structureEditable: true }],
  edges: [],
} as unknown as FlowGraph)

function countingSource(): CountingSource {
  let title = 'v0'
  const source = {
    isSample: false,
    graphReads: [] as string[],
    archiveReads: 0,
    manual: false,
    pending: [] as CountingSource['pending'],
    changed: null as CountingSource['changed'],
    loadGraph: (_projectId: string, flowId: string) => {
      source.graphReads.push(flowId)
      const answer = graphOf(flowId, title)
      if (!source.manual) return Promise.resolve(answer)
      return new Promise<FlowGraph>((resolve, reject) => {
        source.pending.push({ flowId, resolve: () => resolve(answer), reject })
      })
    },
    loadRun: async () => null,
    watchChanges: (_projectId: string, handlers: { changed: CountingSource['changed'] }) => {
      source.changed = handlers.changed
      return () => { source.changed = null }
    },
    retitle: (next: string) => { title = next },
  } as unknown as CountingSource
  return source
}

let center: DesignerCenterSession | null = null
afterEach(() => {
  center?.dispose()
  center = null
})

async function openFlows(source: CountingSource, ...flowIds: string[]) {
  center = createDesignerCenterSession({ source, readArchive: async () => { source.archiveReads += 1; return { archived: false } } })
  center.setProject(P)
  for (const flowId of flowIds) center.openFlow({ projectId: P, flowId, flowName: flowId })
  await settle(6)
  source.graphReads = []
  source.archiveReads = 0
  return center
}

const shownTitle = (session: DesignerCenterSession, flowId: string) => {
  const load = session.state.graphs[flowId]
  return load?.status === 'ready' ? (load.graph as FlowGraph).nodes[0]?.title : null
}

describe('one Canvas read for a switch answer and its own Canvas event', () => {
  it('reads once when the answer comes first and the event with the same id after it', async () => {
    const source = countingSource()
    const session = await openFlows(source, F)
    session.refreshFlow(F, { originClientId: 'kind_1' })
    await settle(6)
    source.changed!(F, { originClientId: 'kind_1' })
    await settle(6)
    expect(source.graphReads).toEqual([F])
    expect(source.archiveReads).toBe(1)
  })

  it('reads once when the event comes first and the answer after it', async () => {
    const source = countingSource()
    const session = await openFlows(source, F)
    source.changed!(F, { originClientId: 'kind_2' })
    session.refreshFlow(F, { originClientId: 'kind_2' })
    await settle(6)
    expect(source.graphReads).toEqual([F])
  })

  it('starts nothing for the event arriving while the read of the answer is still on its way, and shows that read', async () => {
    const source = countingSource()
    const session = await openFlows(source, F)
    source.manual = true
    source.retitle('switched')
    session.refreshFlow(F, { originClientId: 'kind_3' })
    source.changed!(F, { originClientId: 'kind_3' })
    await settle(6)
    expect(source.pending.map((p) => p.flowId)).toEqual([F])
    source.pending[0].resolve()
    await settle(6)
    expect(shownTitle(session, F)).toBe('switched')
  })

  it('reads as before for an answer without an id, and reads for each of ids that differ', async () => {
    const source = countingSource()
    const session = await openFlows(source, F)
    session.refreshFlow(F)
    await settle(6)
    session.refreshFlow(F, { originClientId: 'kind_4' })
    await settle(6)
    source.changed!(F, { originClientId: 'kind_other' })
    await settle(6)
    expect(source.graphReads).toEqual([F, F, F])
  })

  it('never pairs the events of another tab with each other, so that every one reads', async () => {
    const source = countingSource()
    await openFlows(source, F)
    source.changed!(F, { originClientId: 'tab_other' })
    await settle(6)
    source.changed!(F, { originClientId: 'tab_other' })
    await settle(6)
    source.changed!(F)
    await settle(6)
    expect(source.graphReads).toEqual([F, F, F])
  })

  it('pairs an id once so that a later signal with it reads again', async () => {
    const source = countingSource()
    const session = await openFlows(source, F)
    session.refreshFlow(F, { originClientId: 'kind_5' })
    source.changed!(F, { originClientId: 'kind_5' })
    await settle(6)
    source.changed!(F, { originClientId: 'kind_5' })
    await settle(6)
    expect(source.graphReads).toEqual([F, F])
  })

  it('does not take a read that started before the switch for its result, and the answer reads again', async () => {
    const source = countingSource()
    const session = await openFlows(source, F)
    source.manual = true
    source.changed!(F) // an earlier change: its read is still on its way
    source.retitle('switched')
    session.refreshFlow(F, { originClientId: 'kind_6' })
    source.changed!(F, { originClientId: 'kind_6' })
    await settle(6)
    expect(source.pending.map((p) => p.flowId)).toEqual([F, F])
    source.pending[1].resolve()
    source.pending[0].resolve() // the older answer comes last and is dropped
    await settle(6)
    expect(shownTitle(session, F)).toBe('switched')
  })

  it('lets the second signal of the pair read after a failed first read', async () => {
    const source = countingSource()
    const session = await openFlows(source, F)
    source.manual = true
    session.refreshFlow(F, { originClientId: 'kind_7' })
    await settle(6)
    source.pending[0].reject(new Error('offline'))
    await settle(6)
    source.manual = false
    source.changed!(F, { originClientId: 'kind_7' })
    await settle(6)
    expect(source.graphReads).toEqual([F, F])
  })

  it('reads only the Flow named by the switch, once, while another Flow tab is active', async () => {
    const source = countingSource()
    const session = await openFlows(source, F, G)
    session.activateFlow(G)
    session.refreshFlow(F, { originClientId: 'kind_8' })
    source.changed!(F, { originClientId: 'kind_8' })
    await settle(6)
    expect(source.graphReads).toEqual([F])
  })

  it('forgets the ids of a closed Flow', async () => {
    const source = countingSource()
    const session = await openFlows(source, F)
    session.refreshFlow(F, { originClientId: 'kind_9' })
    await settle(6)
    session.closeFlow(F)
    session.openFlow({ projectId: P, flowId: F, flowName: F })
    await settle(6)
    source.changed!(F, { originClientId: 'kind_9' })
    await settle(6)
    expect(source.graphReads).toEqual([F, F, F])
  })
})
