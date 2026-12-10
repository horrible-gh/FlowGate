import { beforeEach, describe, expect, it } from 'vitest'
import { argsOf, dataTransfer, draftSetup, holdDraftSaves, shown, unassigned } from '@testkit/seed/features/designer/center/centerSessionFake'
import { fakeClock, type FakeClock } from '@testkit/time/fakeClock'

const DRAIN_MS = 5000 // long enough for every save and re-read in this file
let clock: FakeClock

beforeEach(() => {
  clock = fakeClock()
})

describe('Center session draft saves across a tab close', () => {
  it('a tab closed while a new node waits for its key still stores the node where it was shown', async () => {
    const { center, source, calls, layouts } = draftSetup([unassigned()])
    const held = holdDraftSaves(source)
    await clock.advance(DRAIN_MS)
    center.dropOnCanvas('f1', dataTransfer('task'), 560, 320)
    const local = shown(center).nodes.find((n) => n.id.startsWith('tmp_'))!
    center.moveNode('f1', local.id, 600, 330)
    await clock.advance(60)
    expect(held).toHaveLength(1)                              // the draft save is on the wire
    center.closeFlow('f1')
    expect(center.state.graphs.f1).toBeUndefined()
    held.shift()!()
    await clock.advance(DRAIN_MS)
    expect(argsOf(calls, 'saveLayout')).toContainEqual(['p', 'f1', { positions: [{ nodeId: 'gn_new10', x: 600, y: 330 }], viewport: null }])
    expect(layouts).toEqual([{ positions: [{ nodeId: 'gn_new10', x: 600, y: 330 }], viewport: null }])
    expect(center.state.edits.f1).toBeUndefined()
  })

  it('edits made during the save still go out after the close; a reopened tab reads once positions are stored', async () => {
    const { center, source, calls, drafts, layouts } = draftSetup([unassigned()])
    const held = holdDraftSaves(source)
    await clock.advance(DRAIN_MS)
    center.dropOnCanvas('f1', dataTransfer('task'), 560, 320)
    await clock.advance(60)                                   // save 1 (node A) on the wire
    center.dropOnCanvas('f1', dataTransfer('task'), 100, 50)  // node B waits for the next save
    center.closeFlow('f1')
    center.openFlow({ projectId: 'p', flowId: 'f1', flowName: 'F1' })   // reopened before the save answered
    await clock.advance(0)
    held.shift()!()
    await clock.advance(0)
    expect(held).toHaveLength(1)                              // save 2 (node B) went out after the close
    held.shift()!()
    await clock.advance(DRAIN_MS)
    expect(drafts.map((d) => [d.version, d.content.nodes.map((n) => n.isNew)])).toEqual([[0, [true]], [1, [false, true]]])
    expect(layouts).toEqual([
      { positions: [{ nodeId: 'gn_new10', x: 560, y: 320 }], viewport: null },
      { positions: [{ nodeId: 'gn_new20', x: 100, y: 50 }], viewport: null },
    ])
    const order = calls.map((c) => c.method)
    expect(order.lastIndexOf('loadGraph')).toBeGreaterThan(order.lastIndexOf('saveLayout'))   // the reopened tab read after the last position save
  })

  it('a project change while the save runs stores the position for the project the save belongs to', async () => {
    const { center, source, calls } = draftSetup([unassigned()])
    const held = holdDraftSaves(source)
    await clock.advance(DRAIN_MS)
    center.dropOnCanvas('f1', dataTransfer('task'), 40, 70)
    await clock.advance(60)
    center.setProject('q')
    held.shift()!()
    await clock.advance(DRAIN_MS)
    expect(argsOf(calls, 'saveDraft')).toContainEqual(['p', 'f1', 0, expect.anything()])
    expect(argsOf(calls, 'saveLayout')).toContainEqual(['p', 'f1', { positions: [{ nodeId: 'gn_new10', x: 40, y: 70 }], viewport: null }])
  })
})
