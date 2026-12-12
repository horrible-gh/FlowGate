import { beforeEach, describe, expect, it } from 'vitest'
import type { FlowGraph } from '@/features/designer/center/graph/flowGraph'
import { fakeClock, type FakeClock } from '@testkit/time/fakeClock'
import { flushSaves, openCenter, storedPositions } from '@testkit/seed/features/designer/center/centerSessionSource'

const definition = (docType: string) => ({ nodeType: 'document', docType, paletteItemId: null, label: docType, assignee: null })

const draftGraph = (): FlowGraph => ({
  flowId: 'f1',
  ownership: 'unassigned',
  projection: 'documents',
  nodes: [
    { id: 'doc:r', kind: 'requirement', title: 'R', x: 0, y: 0, movable: true },
    { id: 'gn_a', kind: 'requirement', title: 'A', x: 40, y: 320, movable: true, structureEditable: true, definition: definition('R') },
    { id: 'gn_b', kind: 'design', title: 'B', x: 300, y: 380, movable: true, structureEditable: true, definition: definition('D') },
    { id: 'doc:fixed', kind: 'research', title: 'F', x: 900, y: 0, movable: false },
  ],
  edges: [],
  draft: { version: 2, editable: true, confirmable: true, blockedReason: null, baseRevisionNo: null },
  viewMode: 'draft',
})

const v01Graph = (): FlowGraph => ({
  flowId: 'f1',
  ownership: 'v01',
  projection: 'sequence',
  nodes: [
    { id: 'doc:root', kind: 'requirement', title: 'R', x: 0, y: 0, movable: true },
    { id: 'slot_1', kind: 'design', title: 'D', x: 260, y: 0, movable: true },
  ],
  edges: [{ id: 'seq:1', source: 'doc:root', target: 'slot_1', edgeClass: 'execution' }],
  draft: null,
})

describe('Center session — moves in the Flow undo / redo', () => {
  let clock: FakeClock
  beforeEach(() => {
    clock = fakeClock()
  })

  it('one card move: undo puts it back, redo moves it again, each saved through the layout queue', async () => {
    const { center, layouts, at } = openCenter(draftGraph)
    await flushSaves(clock)
    expect(center.state.edits.f1).toMatchObject({ canUndo: false, canRedo: false })
    center.moveNode('f1', 'gn_b', 500, 100)
    expect(center.state.edits.f1).toMatchObject({ canUndo: true, canRedo: false })
    await flushSaves(clock)
    expect(storedPositions(layouts)).toEqual({ gn_b: [500, 100] })
    expect(center.undoEdit('f1')).toBe(true)
    expect(at('gn_b')).toEqual([300, 380])
    expect(center.state.edits.f1).toMatchObject({ canUndo: false, canRedo: true })
    await flushSaves(clock)
    expect(storedPositions(layouts)).toEqual({ gn_b: [300, 380] })
    expect(center.redoEdit('f1')).toBe(true)
    expect(at('gn_b')).toEqual([500, 100])
    await flushSaves(clock)
    expect(storedPositions(layouts)).toEqual({ gn_b: [500, 100] })
    expect(center.state.edits.f1).toMatchObject({ canUndo: true, canRedo: false })
  })

  it('a group move is one entry: one undo takes every card back', async () => {
    const { center, at } = openCenter(draftGraph)
    await flushSaves(clock)
    expect(center.moveNodes('f1', [{ nodeId: 'doc:r', x: 100, y: 50 }, { nodeId: 'gn_a', x: 140, y: 370 }, { nodeId: 'doc:fixed', x: 1, y: 1 }])).toBe(true)
    expect([at('doc:r'), at('gn_a'), at('doc:fixed')]).toEqual([[100, 50], [140, 370], [900, 0]])
    center.undoEdit('f1')
    expect([at('doc:r'), at('gn_a')]).toEqual([[0, 0], [40, 320]])
    expect(center.state.edits.f1.canUndo).toBe(false)
    // A drop that moves nothing (same place / not movable) is no entry.
    expect(center.moveNodes('f1', [{ nodeId: 'gn_a', x: 40, y: 320 }, { nodeId: 'doc:fixed', x: 5, y: 5 }])).toBe(false)
    expect(center.state.edits.f1).toMatchObject({ canUndo: false, canRedo: true })
  })

  it('an add, a move and a connect take three undos and three redos, in order', async () => {
    const { center, shown, at, drop, source } = openCenter(draftGraph)
    await flushSaves(clock)
    expect(drop(500, 40)).toBe(true)
    const added = shown().nodes.find((n) => n.id.startsWith('tmp_'))!.id
    center.moveNode('f1', added, 600, 80)
    expect(center.connectNodes('f1', 'gn_a', added)).toBe(true)
    const edges = () => shown().edges.map((e) => [e.source, e.target])
    center.undoEdit('f1')
    expect([at(added), edges()]).toEqual([[600, 80], []])
    center.undoEdit('f1')
    expect([at(added), edges()]).toEqual([[500, 40], []])
    center.undoEdit('f1')
    expect(at(added)).toBeNull()
    expect(center.state.edits.f1.canUndo).toBe(false)
    center.redoEdit('f1')
    expect([at(added), edges()]).toEqual([[500, 40], []])
    center.redoEdit('f1')
    expect([at(added), edges()]).toEqual([[600, 80], []])
    center.redoEdit('f1')
    expect([at(added), edges()]).toEqual([[600, 80], [['gn_a', added]]])
    expect(center.state.edits.f1).toMatchObject({ canUndo: true, canRedo: false })
    await flushSaves(clock)
    expect(source.saveDraft).toHaveBeenCalled()
  })

  it('a new card moved before its save answered: the stored key takes over its moves (undo saves that key)', async () => {
    const { center, shown, at, drop, layouts } = openCenter(draftGraph)
    await flushSaves(clock)
    drop(500, 40)
    const added = shown().nodes.find((n) => n.id.startsWith('tmp_'))!.id
    center.moveNode('f1', added, 600, 80)
    await flushSaves(clock)
    expect(at(added)).toBeNull()
    expect(at('gn_new0')).toEqual([600, 80])
    expect(storedPositions(layouts)).toEqual({ gn_new0: [600, 80] })
    center.undoEdit('f1')
    expect(at('gn_new0')).toEqual([500, 40])
    await flushSaves(clock)
    expect(storedPositions(layouts)).toEqual({ gn_new0: [500, 40] })
  })

  it('a card removed after a move comes back where it was moved to', async () => {
    const { center, at } = openCenter(draftGraph)
    await flushSaves(clock)
    center.moveNode('f1', 'gn_b', 700, 90)
    center.removeNode('f1', 'gn_b')
    expect(at('gn_b')).toBeNull()
    center.undoEdit('f1')
    expect(at('gn_b')).toEqual([700, 90])
    center.undoEdit('f1')
    expect(at('gn_b')).toEqual([300, 380])
  })

  it('a Flow with no editable draft still undoes / redoes its moves', async () => {
    const { center, at } = openCenter(v01Graph)
    await flushSaves(clock)
    expect(center.state.edits.f1).toMatchObject({ canUndo: false, canRedo: false })
    center.moveNode('f1', 'slot_1', 400, 200)
    expect(center.state.edits.f1.canUndo).toBe(true)
    expect(center.undoEdit('f1')).toBe(true)
    expect(at('slot_1')).toEqual([260, 0])
    expect(center.redoEdit('f1')).toBe(true)
    expect(at('slot_1')).toEqual([400, 200])
  })

  it('reading the Flow again (a change elsewhere) and closing it empty the move history', async () => {
    const { center } = openCenter(draftGraph)
    await flushSaves(clock)
    center.moveNode('f1', 'gn_b', 500, 100)
    center.undoEdit('f1')
    center.moveNode('f1', 'gn_a', 10, 10)
    expect(center.state.edits.f1).toMatchObject({ canUndo: true, canRedo: false })
    center.refreshFlow('f1')
    await flushSaves(clock)
    expect(center.state.edits.f1).toMatchObject({ canUndo: false, canRedo: false })
    center.moveNode('f1', 'gn_a', 20, 20)
    center.closeFlow('f1')
    expect(center.undoEdit('f1')).toBe(false)
  })

  it('alignment of the selected cards and auto-layout are one entry each', async () => {
    const { center, at } = openCenter(draftGraph)
    await flushSaves(clock)
    expect(center.arrangeNodes('f1', 'align-left')).toBe(false)              // nothing selected
    center.selectAll('f1')
    expect(center.arrangeNodes('f1', 'align-top')).toBe(true)
    expect([at('doc:r'), at('gn_a'), at('gn_b'), at('doc:fixed')]).toEqual([[0, 0], [40, 0], [300, 0], [900, 0]])
    center.undoEdit('f1')
    expect([at('doc:r'), at('gn_a'), at('gn_b')]).toEqual([[0, 0], [40, 320], [300, 380]])
    // Horizontal auto-layout of the documents projection: the unconnected draft cards first (B, A by label),
    // then the free documents in a row below them; the fixed card stays. The 108px card height plus
    // 108px band gap gives 216px; vertical spacing is 108px plus the 84px flow gap.
    expect(center.autoLayout('f1', 'horizontal')).toBe(true)
    expect([at('doc:r'), at('gn_a'), at('gn_b'), at('doc:fixed')]).toEqual([[0, 216], [260, 0], [0, 0], [900, 0]])
    expect(center.autoLayout('f1', 'horizontal')).toBe(false)                // already laid out: no entry
    expect(center.autoLayout('f1', 'vertical')).toBe(true)
    expect([at('gn_a'), at('gn_b')]).toEqual([[0, 192], [0, 0]])
    center.undoEdit('f1')
    expect([at('gn_a'), at('gn_b')]).toEqual([[260, 0], [0, 0]])
    center.undoEdit('f1')
    expect([at('doc:r'), at('gn_a'), at('gn_b')]).toEqual([[0, 0], [40, 320], [300, 380]])
  })
})
