/**
 * Command card (0105): a run that ends within milliseconds of its start must not leave the Canvas card on
 * "실행 중 1/3". The run's start and end each send a Canvas change; the end's read used to get the answer of the start's
 * read, because the screen's GET helper hands a read of the same address still on its way to the next caller. The
 * server Graph source now lets a read asked while one of the same Flow is out wait for it and then read again.
 */
import { flushPromises } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'

import {
  createServerFlowGraphSource,
  type FlowCanvasLoaders,
} from '@/features/designer/center/graph/serverFlowGraphSource'

const F = 'p.v02test.0105'

const canvasOf = (title: string) => ({
  flowId: F,
  nodes: [{
    nodeKey: 'gn_exec',
    kind: 'exec',
    title,
    state: 'open',
    docType: null,
    position: { x: 0, y: 0, source: 'auto' },
    editable: { move: true, structure: true },
    graphNode: null,
    document: null,
    slot: null,
  }],
  edges: [],
  ownership: { state: 'unassigned' },
  viewport: null,
  graph: null,
  view: null,
  projection: null,
})

/** Canvas loaders whose reads behave like `getRequest`: a read asked while one is on its way gets that one's answer. */
function sharingLoaders() {
  const state = { title: 'idle', reads: 0, pending: [] as Array<() => void> }
  let inflight: Promise<unknown> | null = null
  const loaders = {
    loadFlowCanvas: () => {
      if (inflight) return inflight
      state.reads += 1
      const answer = canvasOf(state.title)
      inflight = new Promise((resolve) => state.pending.push(() => { inflight = null; resolve(answer) }))
      return inflight
    },
    saveFlowCanvasLayout: async () => ({ ignored: [] }),
  } as unknown as FlowCanvasLoaders
  return { loaders, state }
}

const settle = async () => { for (let i = 0; i < 6; i += 1) await flushPromises() }
const titleOf = (graph: unknown) => (graph as { nodes: Array<{ title: string }> }).nodes[0]?.title

describe('a command card run that ends at once', () => {
  it('a read asked while the previous read is out gets the state after it, not the shared answer', async () => {
    const { loaders, state } = sharingLoaders()
    const source = createServerFlowGraphSource(loaders)
    state.title = 'running 1/3'
    const started = source.loadGraph('p', F)            // run started: a read goes out
    state.title = 'stopped at 1/3'
    const ended = source.loadGraph('p', F)              // run ended: asked while the first is out
    await settle()
    expect(state.reads).toBe(1)                         // the second waits instead of sharing the first
    state.pending.shift()!()
    await settle()
    expect(titleOf(await started)).toBe('running 1/3')
    expect(state.reads).toBe(2)                         // ...then reads on its own
    state.pending.shift()!()
    expect(titleOf(await ended)).toBe('stopped at 1/3')
    expect(state.pending).toEqual([])
  })

  it('a read that overlapped nothing goes out at once and only once', async () => {
    const { loaders, state } = sharingLoaders()
    const source = createServerFlowGraphSource(loaders)
    state.title = 'succeeded 3/3'
    const read = source.loadGraph('p', F)
    expect(state.reads).toBe(1)
    state.pending.shift()!()
    expect(titleOf(await read)).toBe('succeeded 3/3')
    await settle()
    expect(state.reads).toBe(1)
    expect(state.pending).toEqual([])
  })

  it('a failed earlier read does not stop the next one', async () => {
    const { loaders, state } = sharingLoaders()
    let fail = true
    const failing = {
      ...loaders,
      loadFlowCanvas: (...args: Parameters<FlowCanvasLoaders['loadFlowCanvas']>) =>
        fail ? Promise.reject(new Error('offline')) : loaders.loadFlowCanvas(...args),
    } as FlowCanvasLoaders
    const source = createServerFlowGraphSource(failing)
    const first = source.loadGraph('p', F)
    fail = false
    state.title = 'stopped at 1/3'
    const second = source.loadGraph('p', F)
    await expect(first).rejects.toThrow('offline')
    await settle()
    state.pending.shift()!()
    expect(titleOf(await second)).toBe('stopped at 1/3')
  })
})
