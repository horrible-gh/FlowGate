import { beforeEach, describe, expect, it } from 'vitest'
import { createDesignerCenterSession, type DesignerCenterSession } from '@/features/designer/center/designerCenterSession'
import type { FlowGraphSource } from '@/features/designer/center/graph/flowGraphSource'
import { SUBFLOW_KEY, confirmedFlowServer, innerGraph, mainGraph } from '@testkit/seed/features/designer/center/subflowFlow'
import { fakeClock, type FakeClock } from '@testkit/time/fakeClock'

const DRAIN_MS = 5000
let clock: FakeClock
let saves: Array<[string | null, unknown]>
let innerGone: boolean

const source = (): FlowGraphSource => ({
  isSample: false,
  loadGraph: async (_p, _f, _view, subflow) => {
    if (!subflow) return mainGraph()
    if (innerGone) throw Object.assign(new Error('gone'), { status: 404 })
    return innerGraph()
  },
  saveLayout: async (_p, _f, change, subflow) => {
    saves.push([subflow ?? null, change])
    return { ignoredNodeIds: [] }
  },
  findCard: async (_p, _f, nodeKey) => (nodeKey === 'gn_b' ? { subflowKey: SUBFLOW_KEY } : nodeKey === 'gn_a' ? { subflowKey: null } : null),
})

async function open(): Promise<DesignerCenterSession> {
  const center = createDesignerCenterSession({ source: source(), layoutSaveDelayMs: 50 })
  center.setProject('p')
  center.openFlow({ projectId: 'p', flowId: 'f1', flowName: 'F1' })
  await clock.advance(DRAIN_MS)
  return center
}

const shownKeys = (center: DesignerCenterSession) => {
  const load = center.state.graphs.f1
  return load?.status === 'ready' ? load.graph.nodes.map((node) => node.id) : null
}

beforeEach(() => {
  clock = fakeClock()
  saves = []
  innerGone = false
})

describe('Center session: the Canvases of a Flow with a subflow', () => {
  it('opens the inside and returns, each Canvas with its own Viewport and Selection', async () => {
    const center = await open()
    expect(center.activeSubflow.value).toBeNull()
    center.selectNode('f1', 'gn_a')
    center.commitViewport('f1', { x: 1, y: 2, zoom: 1.5 })

    expect(center.openCanvas('f1', SUBFLOW_KEY)).toBe(true)
    // The crumb has its name at once, before the inside is read.
    expect(center.activeSubflow.value).toEqual({ key: SUBFLOW_KEY, title: 'Payment' })
    await clock.advance(DRAIN_MS)
    expect(shownKeys(center)).toEqual(['gn_in', 'gn_b', 'gn_out'])
    expect(center.activeView.value!.viewport).toEqual({ x: -7, y: 3, zoom: 0.8 })
    expect(center.activeSelectedNode.value).toBeNull()
    center.commitViewport('f1', { x: 9, y: 9, zoom: 0.3 })

    center.openCanvas('f1', null)
    await clock.advance(DRAIN_MS)
    expect(shownKeys(center)).toEqual(['gn_a', SUBFLOW_KEY])
    expect(center.activeView.value!.viewport).toEqual({ x: 1, y: 2, zoom: 1.5 })
    expect(center.activeSelectedNode.value?.id).toBe('gn_a')

    center.openCanvas('f1', SUBFLOW_KEY)
    await clock.advance(DRAIN_MS)
    expect(center.activeView.value!.viewport).toEqual({ x: 9, y: 9, zoom: 0.3 })
  })

  it('gives the Inspector nothing for the subflow, its start and its end, and the other cards as before', async () => {
    const center = await open()
    const inspected = (key: string) => {
      center.selectNode('f1', key)
      return center.activeSelection.value?.node.id ?? null
    }
    expect([inspected('gn_a'), inspected(SUBFLOW_KEY)]).toEqual(['gn_a', null])
    center.openCanvas('f1', SUBFLOW_KEY)
    await clock.advance(DRAIN_MS)
    expect([inspected('gn_in'), inspected('gn_b'), inspected('gn_out')]).toEqual([null, 'gn_b', null])
  })

  it('names the Canvas of every layout save, also the one sent while leaving it', async () => {
    const center = await open()
    center.moveNode('f1', 'gn_a', 5, 5)
    center.openCanvas('f1', SUBFLOW_KEY)
    await clock.advance(DRAIN_MS)
    center.moveNode('f1', 'gn_b', 300, 40)
    await clock.advance(DRAIN_MS)
    expect(saves).toEqual([
      [null, { positions: [{ nodeId: 'gn_a', x: 5, y: 5 }], viewport: null }],
      [SUBFLOW_KEY, { positions: [{ nodeId: 'gn_b', x: 300, y: 40 }], viewport: null }],
    ])
  })

  it('shows a card by its key on whichever Canvas it is', async () => {
    const center = await open()
    expect(await center.showCard('f1', 'gn_b')).toBe(true)
    await clock.advance(DRAIN_MS)
    expect(center.activeSubflow.value?.key).toBe(SUBFLOW_KEY)
    expect(center.activeSelectedNode.value?.id).toBe('gn_b')

    expect(await center.showCard('f1', 'gn_a')).toBe(true)
    await clock.advance(DRAIN_MS)
    expect(center.activeSubflow.value).toBeNull()
    expect(center.activeSelectedNode.value?.id).toBe('gn_a')
    expect(await center.showCard('f1', 'gn_nowhere')).toBe(false)
  })

  it('goes back to the main Canvas when the open subflow is gone', async () => {
    const center = await open()
    innerGone = true
    center.openCanvas('f1', SUBFLOW_KEY)
    await clock.advance(DRAIN_MS)
    expect(center.activeSubflow.value).toBeNull()
    expect(shownKeys(center)).toEqual(['gn_a', SUBFLOW_KEY])
  })

  it('tells the project tree every subflow from the main Canvas and the open one from the inside', async () => {
    const center = await open()
    const row = { nodeKey: SUBFLOW_KEY, name: 'Payment', ref: '#5', cards: 2, done: 1, state: 'running' }
    expect(center.shownSubflows.value).toEqual({ flowId: 'f1', rows: [row], complete: true })
    center.openCanvas('f1', SUBFLOW_KEY)
    await clock.advance(DRAIN_MS)
    expect(center.shownSubflows.value).toEqual({ flowId: 'f1', rows: [row], complete: false })
  })
})

describe('Center session: a subflow only the new draft of a confirmed Flow has', () => {
  /** The confirmed Flow, shown as its revision, with a subflow just placed on it and saved. */
  async function placed() {
    const { server, source: confirmed } = confirmedFlowServer()
    const center = createDesignerCenterSession({
      source: confirmed,
      layoutSaveDelayMs: 50,
      draftSaveDelayMs: 50,
      readDrop: () => ({ nodeType: 'subflow', docType: null, paletteItemId: 'subflow', label: 'Payment', kind: 'subflow' }),
    })
    center.setProject('p')
    center.openFlow({ projectId: 'p', flowId: 'f1', flowName: 'F1' })
    await clock.advance(DRAIN_MS)
    expect(shownKeys(center)).toEqual(['gn_a'])
    expect(center.dropOnCanvas('f1', { getData: () => '' }, 260, 0)).toBe(true)
    await clock.advance(DRAIN_MS)
    expect(shownKeys(center)).toEqual(['gn_a', SUBFLOW_KEY])
    server.reads.length = 0
    server.layouts.length = 0
    return { center, server }
  }

  it('opens at the first try, read from the draft, and the main Canvas shows the draft after it', async () => {
    const { center, server } = await placed()
    center.openCanvas('f1', SUBFLOW_KEY)
    await clock.advance(DRAIN_MS)
    expect(center.activeSubflow.value?.key).toBe(SUBFLOW_KEY)
    expect(shownKeys(center)).toEqual(['gn_in', 'gn_b', 'gn_out'])
    expect(server.reads).toEqual([[null, SUBFLOW_KEY], ['draft', SUBFLOW_KEY]])

    center.openCanvas('f1', null)
    await clock.advance(DRAIN_MS)
    expect(shownKeys(center)).toEqual(['gn_a', SUBFLOW_KEY])
    expect(server.reads.at(-1)).toEqual(['draft', null])
  })

  it('shows a card inside it by its key', async () => {
    const { center } = await placed()
    expect(await center.showCard('f1', 'gn_b')).toBe(true)
    await clock.advance(DRAIN_MS)
    expect(center.activeSubflow.value?.key).toBe(SUBFLOW_KEY)
    expect(center.activeSelectedNode.value?.id).toBe('gn_b')
  })

  it('opens also when the draft is confirmed between the two reads', async () => {
    const { center, server } = await placed()
    server.onDraftRead = () => { Object.assign(server, { hasDraft: false, confirmed: true }) }
    center.openCanvas('f1', SUBFLOW_KEY)
    await clock.advance(DRAIN_MS)
    expect(center.activeSubflow.value?.key).toBe(SUBFLOW_KEY)
    expect(shownKeys(center)).toEqual(['gn_in', 'gn_b', 'gn_out'])
  })

  it('goes back to the main Canvas when neither the revision nor the draft has it', async () => {
    const { center, server } = await placed()
    server.hasDraft = false
    center.openCanvas('f1', SUBFLOW_KEY)
    await clock.advance(DRAIN_MS)
    expect(center.activeSubflow.value).toBeNull()
    expect(shownKeys(center)).toEqual(['gn_a'])
    expect(server.reads).toEqual([[null, SUBFLOW_KEY], ['draft', SUBFLOW_KEY], [null, SUBFLOW_KEY], [null, null]])
  })

  it('stays inside with the error when the draft read fails for another reason', async () => {
    const { center, server } = await placed()
    server.onDraftRead = () => { throw Object.assign(new Error('refused'), { status: 403 }) }
    center.openCanvas('f1', SUBFLOW_KEY)
    await clock.advance(DRAIN_MS)
    expect(center.activeSubflow.value?.key).toBe(SUBFLOW_KEY)
    expect(center.state.graphs.f1).toMatchObject({ status: 'error', httpStatus: 403 })
  })

  it('sends a position again that the server did not store yet', async () => {
    const { center, server } = await placed()
    center.openCanvas('f1', SUBFLOW_KEY)
    await clock.advance(DRAIN_MS)
    server.ignored = [['gn_b']]
    center.moveNode('f1', 'gn_b', 300, 40)
    await clock.advance(DRAIN_MS)
    expect(server.layouts).toEqual([SUBFLOW_KEY, SUBFLOW_KEY])
  })
})
