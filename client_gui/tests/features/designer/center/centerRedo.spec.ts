import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { FlowGraph } from '@/features/designer/center/graph/flowGraph'
import { fakeClock, type FakeClock } from '@testkit/time/fakeClock'
import { flushSaves, openCenter } from '@testkit/seed/features/designer/center/centerSessionSource'

const base = (): FlowGraph => ({
  flowId: 'f1',
  ownership: 'unassigned',
  nodes: [
    { id: 'gn_a', kind: 'requirement', title: 'R', x: 0, y: 320, movable: true, structureEditable: true,
      definition: { nodeType: 'document', docType: 'R', paletteItemId: null, label: 'R', assignee: null } },
    { id: 'gn_b', kind: 'design', title: 'D', x: 260, y: 320, movable: true, structureEditable: true,
      definition: { nodeType: 'document', docType: 'D', paletteItemId: 'basic_design', label: 'D', assignee: null } },
  ],
  edges: [],
  draft: { version: 2, editable: true, confirmable: true, blockedReason: null, baseRevisionNo: null },
  viewMode: 'draft',
})

describe('Center session redo', () => {
  let clock: FakeClock
  beforeEach(() => {
    clock = fakeClock()
  })

  it('redoEdit takes an undone connect / remove back and mirrors canRedo', async () => {
    const { center, source, shown } = openCenter(base, false)
    await flushSaves(clock)
    expect(center.state.edits.f1.canRedo).toBe(false)
    expect(center.redoEdit('f1')).toBe(false)
    center.connectNodes('f1', 'gn_a', 'gn_b')
    center.removeNode('f1', 'gn_b')
    center.undoEdit('f1')
    center.undoEdit('f1')
    expect(shown().edges).toEqual([])
    expect(center.state.edits.f1).toMatchObject({ canUndo: false, canRedo: true })
    expect(center.redoEdit('f1')).toBe(true)
    expect(shown().edges).toHaveLength(1)
    expect(center.redoEdit('f1')).toBe(true)
    expect(shown().nodes.map((n) => n.id)).toEqual(['gn_a'])
    expect(center.state.edits.f1).toMatchObject({ canUndo: true, canRedo: false })
    await flushSaves(clock)
    expect(source.saveDraft).toHaveBeenCalled()
  })

  it('a new connect empties redo; a refused save keeps its undo history', async () => {
    const { center, source } = openCenter(base, false)
    await flushSaves(clock)
    center.connectNodes('f1', 'gn_a', 'gn_b')
    center.undoEdit('f1')
    expect(center.state.edits.f1.canRedo).toBe(true)
    center.connectNodes('f1', 'gn_b', 'gn_a')
    expect(center.state.edits.f1.canRedo).toBe(false)
    center.undoEdit('f1')
    expect(center.state.edits.f1.canRedo).toBe(true)
    source.saveDraft = vi.fn(async () => {
      throw Object.assign(new Error('refused'), { code: 'draft_version_conflict' })
    })
    center.connectNodes('f1', 'gn_a', 'gn_b')
    center.undoEdit('f1')
    await flushSaves(clock)
    expect(center.state.edits.f1.canRedo).toBe(true)
    expect(center.redoEdit('f1')).toBe(true)
    center.dispose()
  })

  it('closing the Flow forgets its redo state', async () => {
    const { center } = openCenter(base, false)
    await flushSaves(clock)
    center.connectNodes('f1', 'gn_a', 'gn_b')
    center.undoEdit('f1')
    center.closeFlow('f1')
    expect(center.redoEdit('f1')).toBe(false)
  })
})
