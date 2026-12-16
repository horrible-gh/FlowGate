import { beforeEach, describe, expect, it } from 'vitest'
import { fakeClock, type FakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import {
  canvasAttr,
  clickEdge,
  draftSelectionGraph,
  draftSelectionSession,
  flowOf,
  mountCanvasScreen,
  pressKey,
  runDueSaves,
  selectedState,
  selectionIds,
  shownGraph,
  shownIds,
  singleDraftGraph,
} from '@testkit/seed/features/designer/center/canvasSelectionFixtures'
import type { DesignerCenterSession } from '@/features/designer/center/designerCenterSession'
import type { FlowGraph } from '@/features/designer/center/graph/flowGraph'
import type { FlowDraftContent, FlowLayoutChange } from '@/features/designer/center/graph/flowGraphSource'

/** Long by default, so no draft save answers inside a test unless it waits for it. */
const LATER_DRAFT_SAVE_MS = 10_000

let drafts: FlowDraftContent[]
let saves: FlowLayoutChange[]
let graph: FlowGraph
let center: DesignerCenterSession
let clock: FakeClock

beforeEach(() => {
  saves = []
  drafts = []
  graph = draftSelectionGraph()
  clock = fakeClock()
})

const selection = () => selectionIds(center)

async function mountDraft(draftSaveDelayMs = LATER_DRAFT_SAVE_MS) {
  drafts = []
  center = draftSelectionSession(() => graph, drafts, saves, draftSaveDelayMs)
  return mountCanvasScreen(center)
}

describe('Selection with the structure edits of an editable draft', () => {
  it('an Edge click ends a Selection of several cards; Delete then removes the Edge only', async () => {
    const w = await mountDraft()
    center.selectAll('f1')
    await settle(4)
    expect(selection()).toEqual(['gn_a', 'gn_b'])
    expect(center.activeView.value!.selectedNodeId).toBeNull()

    clickEdge('ge_ab')
    await settle(4)
    expect(canvasAttr(w, 'data-selected-edge-id')).toBe('ge_ab')
    expect(flowOf().findEdge('ge_ab')?.data).toMatchObject({ selected: true })
    expect(selectedState(center, w)).toEqual({ ids: [], single: null, inspector: null, cards: [] })
    expect(['gn_a', 'gn_b'].map((id) => flowOf().findNode(id)!.selected)).toEqual([false, false])

    pressKey(w, 'Delete')
    await settle(4)
    expect(shownGraph(center).edges.map((e) => e.id)).toEqual([])
    expect(shownIds(center)).toEqual(['gn_a', 'gn_b'])
    expect(canvasAttr(w, 'data-selected-edge-id')).toBe('')
  })

  it('select all while an Edge is selected ends Edge selection; Delete removes the selected cards together', async () => {
    const w = await mountDraft()
    clickEdge('ge_ab')
    await settle(4)
    expect(canvasAttr(w, 'data-selected-edge-id')).toBe('ge_ab')

    center.selectAll('f1')
    await settle(4)
    expect(canvasAttr(w, 'data-selected-edge-id')).toBe('')
    expect(flowOf().findEdge('ge_ab')?.data?.selected).not.toBe(true)
    expect(selectedState(center, w)).toEqual({ ids: ['gn_a', 'gn_b'], single: null, inspector: null, cards: ['gn_a', 'gn_b'] })

    // Multi-delete removes the two selected cards and their incident edge in a single undo entry.
    pressKey(w, 'Delete')
    pressKey(w, 'Backspace')
    await settle(4)
    expect(shownGraph(center).edges.map((e) => e.id)).toEqual([])
    expect(shownIds(center)).toEqual([])
    expect(selectedState(center, w).cards).toEqual([])
    expect(center.undoEdit('f1')).toBe(true)
    await settle(4)
    expect(shownIds(center).sort()).toEqual(['gn_a', 'gn_b'])
    expect(shownGraph(center).edges.map((e) => [e.source, e.target])).toEqual([['gn_a', 'gn_b']])
    expect(center.undoEdit('f1')).toBe(false)
  })

  it('an undone add takes the new card out of the Selection: the card left is the single selection again', async () => {
    graph = singleDraftGraph()
    const w = await mountDraft()
    expect(center.dropOnCanvas('f1', { getData: () => '' }, 520, 320)).toBe(true)
    await settle(4)
    const added = shownIds(center).find((id) => id.startsWith('tmp_'))!
    expect(added).toBeDefined()
    center.selectAll('f1')
    await settle(4)
    expect(selectedState(center, w)).toEqual({ ids: ['gn_a', added], single: null, inspector: null, cards: ['gn_a', added] })

    expect(center.undoEdit('f1')).toBe(true)
    await settle(4)
    expect(shownIds(center)).toEqual(['gn_a'])
    expect(selectedState(center, w)).toEqual({ ids: ['gn_a'], single: 'gn_a', inspector: 'gn_a', cards: ['gn_a'] })
  })

  it('a redone removal takes the removed card out of the Selection too', async () => {
    const w = await mountDraft()
    expect(center.removeNode('f1', 'gn_b')).toBe(true)
    expect(center.undoEdit('f1')).toBe(true)
    await settle(4)
    expect([...shownIds(center)].sort()).toEqual(['gn_a', 'gn_b'])
    center.selectAll('f1')
    await settle(4)
    expect([...selection()].sort()).toEqual(['gn_a', 'gn_b'])
    expect(center.activeSelection.value).toBeNull()

    expect(center.redoEdit('f1')).toBe(true)
    await settle(4)
    expect(shownIds(center)).toEqual(['gn_a'])
    expect(selectedState(center, w)).toEqual({ ids: ['gn_a'], single: 'gn_a', inspector: 'gn_a', cards: ['gn_a'] })
  })

  it('a save answering the new card its key renames it in the Selection instead of dropping it', async () => {
    graph = singleDraftGraph()
    const w = await mountDraft(0)
    expect(center.dropOnCanvas('f1', { getData: () => '' }, 520, 320)).toBe(true)
    const added = shownIds(center).find((id) => id.startsWith('tmp_'))!
    center.selectAll('f1')
    await runDueSaves(clock)
    await settle(4)
    expect(drafts.map((d) => d.nodes.map((n) => n.key))).toEqual([['gn_a', added]])
    expect(shownIds(center)).toEqual(['gn_a', 'gn_new0'])
    expect(selectedState(center, w)).toEqual({ ids: ['gn_a', 'gn_new0'], single: null, inspector: null, cards: ['gn_a', 'gn_new0'] })
  })
})
