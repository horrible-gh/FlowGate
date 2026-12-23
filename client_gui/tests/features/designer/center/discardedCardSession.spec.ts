import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { FlowGraph } from '@/features/designer/center/graph/flowGraph'
import type { FlowDraftContent } from '@/features/designer/center/graph/flowGraphSource'
import { fakeClock, type FakeClock } from '@testkit/time/fakeClock'
import { flushSaves, openCenter } from '@testkit/seed/features/designer/center/centerSessionSource'

type Pair = [string, string]

const flow = (pairs: Pair[], discarded: string[]) => (): FlowGraph => ({
  flowId: 'f1',
  ownership: 'graph',
  nodes: [...new Set(pairs.flat())].map((id, i) => ({
    id, kind: 'task', title: id, x: i * 260, y: 320, movable: true, structureEditable: true,
    definition: { nodeType: 'document', docType: 'T', paletteItemId: 'task', label: id, assignee: null },
  })),
  edges: pairs.map(([source, target]) => ({ id: `${source}>${target}`, source, target, edgeClass: 'execution', editable: true })),
  discards: Object.fromEntries(discarded.map((id) => [id, true])),
  draft: { version: 2, editable: true, confirmable: true, blockedReason: null, baseRevisionNo: null },
  viewMode: 'draft',
})

const CHAIN: Pair[] = [['a', 'b'], ['b', 'c']]
const CROSS: Pair[] = [['a', 'b'], ['x', 'b'], ['b', 'c'], ['b', 'd']]

describe('discarded cards of an open Flow', () => {
  let clock: FakeClock
  beforeEach(() => {
    clock = fakeClock()
  })

  async function open(pairs: Pair[], discarded: string[], issueKeys = false) {
    const fake = openCenter(flow(pairs, discarded), issueKeys)
    fake.source.discardCard = vi.fn(async () => true)
    await flushSaves(clock)
    return {
      ...fake,
      arrows: () => fake.shown().edges.map((edge) => `${edge.source}>${edge.target}`),
      lastSaved: () => vi.mocked(fake.source.saveDraft!).mock.calls.at(-1)![3] as FlowDraftContent,
      /** The card shown besides the ones the Flow was opened with and still has. */
      broughtBack: () => fake.shown().nodes.map((node) => node.id).find((id) => id !== 'a' && id !== 'c')!,
    }
  }

  it('take no new arrow, in or out, and keep the ones they have', async () => {
    const { center, arrows } = await open([...CHAIN, ['a', 'z']], ['b'])
    for (const [source, target] of [['b', 'z'], ['z', 'b']]) {
      expect(center.checkConnection('f1', source, target)).toEqual({ ok: false, reason: 'discarded' })
      expect(center.connectNodes('f1', source, target)).toBe(false)
    }
    expect(arrows()).toEqual(['a>b', 'b>c', 'a>z'])
    expect(center.connectNodes('f1', 'z', 'c')).toBe(true)
  })

  it('are deleted with their neighbours joined, as one edit that is saved and undone at once', async () => {
    const { center, source, arrows } = await open(CHAIN, ['b'])
    expect(center.removeNode('f1', 'b')).toBe(true)
    expect(arrows()).toEqual(['a>c'])
    center.undoEdit('f1')
    expect(arrows()).toEqual(['a>b', 'b>c'])
    expect(center.state.edits.f1.canUndo).toBe(false)
    center.redoEdit('f1')
    await flushSaves(clock)
    const saved = vi.mocked(source.saveDraft!).mock.calls.at(-1)![3] as FlowDraftContent
    expect(saved.nodes.map((node) => node.key)).toEqual(['a', 'c'])
    expect(saved.edges.map((edge) => [edge.source, edge.target, edge.isNew])).toEqual([['a', 'c', true]])
  })

  it('come back discarded when their stored delete is undone, so deleting them again joins their neighbours', async () => {
    const { center, arrows, lastSaved, broughtBack } = await open(CHAIN, ['b'], true)
    let was = 'b'
    for (let round = 0; round < 2; round += 1) {
      expect(center.removeNode('f1', was)).toBe(true)
      expect(arrows()).toEqual(['a>c'])
      await flushSaves(clock)
      center.undoEdit('f1')
      expect(center.cardDiscarded('f1', broughtBack())).toBe(true)
      expect(center.checkConnection('f1', 'c', broughtBack())).toEqual({ ok: false, reason: 'discarded' })
      await flushSaves(clock)
      expect(lastSaved().nodes.map((node) => node.discardedFrom)).toEqual([undefined, undefined, was])
      was = broughtBack()
      expect(center.cardDiscarded('f1', was)).toBe(true)
      expect(arrows()).toEqual([`a>${was}`, `${was}>c`])
    }
  })

  it('come back discarded too when the delete is redone and undone again', async () => {
    const { center, arrows, broughtBack } = await open(CHAIN, ['b'], true)
    center.removeNode('f1', 'b')
    for (const step of [center.undoEdit, center.redoEdit, center.undoEdit]) {
      await flushSaves(clock)
      step('f1')
    }
    await flushSaves(clock)
    expect(center.cardDiscarded('f1', broughtBack())).toBe(true)
    expect(center.removeNode('f1', broughtBack())).toBe(true)
    expect(arrows()).toEqual(['a>c'])
  })

  it('leave a plain card plain when its stored delete is undone', async () => {
    const { center, lastSaved, broughtBack } = await open(CHAIN, [], true)
    center.removeNode('f1', 'b')
    await flushSaves(clock)
    center.undoEdit('f1')
    await flushSaves(clock)
    expect(center.cardDiscarded('f1', broughtBack())).toBe(false)
    expect(lastSaved().nodes.some((node) => node.discardedFrom)).toBe(false)
  })

  it('leave a plain card delete as it was: its arrows go, nothing is joined', async () => {
    const { center, arrows } = await open(CHAIN, [])
    expect(center.removeNode('f1', 'b')).toBe(true)
    expect(arrows()).toEqual([])
  })

  it('stay while several cards are on both sides: the menu says why and a delete tells it', async () => {
    const { center, arrows } = await open(CROSS, ['b'])
    expect(center.cardMenu('f1', 'b').find((item) => item.key === 'delete')).toMatchObject({ disabled: true, reason: 'links_first' })
    expect(center.removeNode('f1', 'b')).toBe(false)
    expect(center.cardEditTally.value).toMatchObject({ kind: 'links_first' })
    expect(arrows()).toHaveLength(4)
    center.removeEdge('f1', 'x>b')
    expect(center.cardMenu('f1', 'b').find((item) => item.key === 'delete')).toMatchObject({ disabled: false, reason: null })
    expect(center.removeNode('f1', 'b')).toBe(true)
    expect(arrows()).toEqual(['a>c', 'a>d'])
  })

  it('are joined over by a multi-card delete, which counts the ones it left', async () => {
    const { center, arrows } = await open([...CROSS, ['d', 'e'], ['e', 'g']], ['b', 'e'])
    expect(center.removeNodes('f1', ['b', 'e'])).toEqual({ done: 1, skipped: 1 })
    expect(arrows()).toEqual(['a>b', 'x>b', 'b>c', 'b>d', 'd>g'])
    expect(center.cardEditTally.value).toMatchObject({ kind: 'delete', done: 1, skipped: 1 })
  })
})
