import { beforeEach, describe, expect, it } from 'vitest'
import { argsOf, dataTransfer, draftSetup, graphNode, loadViews, runView } from '@testkit/seed/features/designer/center/centerSessionFake'
import { fakeClock, type FakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import type { FlowGraph } from '@/features/designer/center/graph/flowGraph'

const DRAIN_MS = 5000 // long enough for every save and re-read in this file
let clock: FakeClock

beforeEach(() => {
  clock = fakeClock()
})

describe('Center session draft view of a Graph Flow', () => {
  it('a Graph Flow showing its latest revision is edited as is: the first save creates the draft from it', async () => {
    const { center, calls, drafts } = draftSetup([runView()])
    await clock.advance(DRAIN_MS)
    const current = center.activeGraphLoad.value
    expect(current?.status === 'ready' && current.graph.draft).toEqual({ version: 0, editable: true, confirmable: true, blockedReason: null, baseRevisionNo: 2 })
    expect(current?.status === 'ready' && current.graph.nodes[0].state).toBe('done')        // run state kept
    expect(center.dropOnCanvas('f1', dataTransfer('task'), 40, 70)).toBe(true)
    await clock.advance(DRAIN_MS)
    expect(drafts).toHaveLength(1)
    expect(drafts[0].version).toBe(0)
    expect(drafts[0].content.nodes.map((n) => [n.key, n.isNew])).toEqual([['gn_r', false], [expect.stringMatching(/^tmp_/), true]])
    expect(argsOf(calls, 'loadRevision')).toHaveLength(0)
    // Run: confirmed on top of revision 2, then the server's default view (the run) is read.
    await expect(center.prepareRun('f1')).resolves.toBe(true)
    expect(argsOf(calls, 'confirmDraft')).toContainEqual(['p', 'f1', 1, 2])
    await clock.advance(DRAIN_MS)
    expect(loadViews(calls).at(-1)).toEqual({ view: undefined })
  })

  it('a run pinned to an older revision is not offered for editing', async () => {
    const { center } = draftSetup([runView({ viewRevisionNo: 1 })])
    await clock.advance(DRAIN_MS)
    expect(center.dropOnCanvas('f1', dataTransfer('task'), 1, 1)).toBe(false)
    const current = center.activeGraphLoad.value
    expect(current?.status === 'ready' && current.graph.draft).toBeNull()
  })

  it('a Graph Flow with a stored draft shows the draft without asking', async () => {
    const stored = { version: 3, editable: false, confirmable: true, blockedReason: null, baseRevisionNo: 2 }
    const draftView: FlowGraph = { ...runView(), nodes: [{ ...graphNode, structureEditable: true }], draft: { ...stored, editable: true }, viewMode: 'draft' }
    const { center, calls } = draftSetup([runView({ draft: stored }), draftView])
    await clock.advance(DRAIN_MS)
    expect(loadViews(calls)).toEqual([{ view: undefined }, { view: 'draft' }])
    const current = center.activeGraphLoad.value
    expect(current?.status === 'ready' && current.graph.viewMode).toBe('draft')
    expect(center.dropOnCanvas('f1', dataTransfer('task'), 1, 1)).toBe(true)
  })

  it('a draft gone before its read falls back to the server default', async () => {
    const { center, once, calls } = draftSetup([runView()])
    await settle()
    once('loadGraph', async () => runView({ draft: { version: 1, editable: false, confirmable: true, blockedReason: null, baseRevisionNo: 2 } }))
    once('loadGraph', async () => { throw new Error('draft_not_found') })
    once('loadGraph', async () => runView())
    center.retryGraph('f1')
    await clock.advance(DRAIN_MS)
    expect(loadViews(calls).slice(-3)).toEqual([{ view: undefined }, { view: 'draft' }, { view: undefined }])
    expect(center.activeGraphLoad.value?.status).toBe('ready')
  })
})
