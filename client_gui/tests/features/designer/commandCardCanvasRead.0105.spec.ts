/**
 * Command card (0105): a run that ends within milliseconds of its start must not leave the Canvas card on
 * "실행 중 1/3". The run's start and end each send a Canvas change; the end's read used to get the answer of the start's
 * read, because the screen's GET helper hands a read of the same address still on its way to the next caller. The Center
 * now reads once more after a read that overlapped an earlier one.
 */
import { flushPromises } from '@vue/test-utils'
import { afterEach, describe, expect, it, vi } from 'vitest'

vi.mock('@shared/api', () => ({
  getRequest: vi.fn(),
  postRequest: vi.fn(),
  putRequest: vi.fn(),
  patchRequest: vi.fn(),
  extractApiErrorMessage: (_error: unknown, fallback: string) => fallback,
}))

import type { FlowGraph } from '@/features/designer/center/graph/flowGraph'
import type { FlowGraphChangeSignal, FlowGraphSource } from '@/features/designer/center/graph/flowGraphSource'
import { createDesignerCenterSession, type DesignerCenterSession } from '@/features/designer/center/designerCenterSession'

const P = 'p'
const F = 'p.v02test.0105'

const graphOf = (title: string): FlowGraph => ({
  flowId: F,
  ownership: 'unassigned',
  viewMode: 'draft',
  draft: { version: 1, editable: true, confirmable: true, blockedReason: null, baseRevisionNo: null },
  nodes: [{ id: 'gn_exec', kind: 'exec', title, x: 0, y: 0, movable: true, structureEditable: true }],
  edges: [],
} as unknown as FlowGraph)

/** A Graph source whose reads behave like `getRequest`: a read asked while one is on its way gets that one's answer. */
function sharingSource() {
  const state = { title: 'idle', reads: 0, pending: [] as Array<() => void>, changed: null as ((flowId: string, signal?: FlowGraphChangeSignal) => void) | null }
  let inflight: Promise<FlowGraph> | null = null
  const source = {
    isSample: false,
    loadGraph: () => {
      if (inflight) return inflight
      state.reads += 1
      const answer = graphOf(state.title)
      inflight = new Promise<FlowGraph>((resolve) => state.pending.push(() => { inflight = null; resolve(answer) }))
      return inflight
    },
    loadRun: async () => null,
    watchChanges: (_projectId: string, handlers: { changed: (flowId: string, signal?: FlowGraphChangeSignal) => void }) => {
      state.changed = handlers.changed
      return () => { state.changed = null }
    },
  } as unknown as FlowGraphSource
  return { source, state }
}

const settle = async () => { for (let i = 0; i < 6; i += 1) await flushPromises() }
const shownTitle = (session: DesignerCenterSession) => {
  const load = session.state.graphs[F]
  return load?.status === 'ready' ? (load.graph as FlowGraph).nodes[0]?.title : null
}

let center: DesignerCenterSession | null = null
afterEach(() => {
  center?.dispose()
  center = null
})

async function open() {
  const { source, state } = sharingSource()
  center = createDesignerCenterSession({ source, readArchive: async () => ({ archived: false }) })
  center.setProject(P)
  center.openFlow({ projectId: P, flowId: F, flowName: F })
  await settle()
  state.pending.shift()!()
  await settle()
  state.reads = 0
  return { session: center, state }
}

describe('a command card run that ends at once', () => {
  it('the end signal arriving while the start signal\'s read is out still shows the end', async () => {
    const { session, state } = await open()
    state.title = 'running 1/3'
    state.changed!(F)                                   // run started: a read goes out
    state.title = 'stopped at 1/3'
    state.changed!(F)                                   // run ended: the read shares the one still out
    await settle()
    expect(state.reads).toBe(1)
    state.pending.shift()!()
    await settle()
    expect(shownTitle(session)).toBe('running 1/3')
    expect(state.reads).toBe(2)                         // ...so one more read goes out
    state.pending.shift()!()
    await settle()
    expect(shownTitle(session)).toBe('stopped at 1/3')
    expect(state.pending).toEqual([])
  })

  it('a read that overlapped nothing is not repeated', async () => {
    const { session, state } = await open()
    state.title = 'succeeded 3/3'
    state.changed!(F)
    await settle()
    state.pending.shift()!()
    await settle()
    expect(shownTitle(session)).toBe('succeeded 3/3')
    expect(state.reads).toBe(1)
    expect(state.pending).toEqual([])
  })
})
