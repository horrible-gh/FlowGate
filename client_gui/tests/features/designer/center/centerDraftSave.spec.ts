import { beforeEach, describe, expect, it } from 'vitest'
import { argsOf, dataTransfer, draftSetup, loadViews, shown, unassigned } from '@testkit/seed/features/designer/center/centerSessionFake'
import { fakeClock, type FakeClock } from '@testkit/time/fakeClock'
import { toVueFlowNodes } from '@/features/designer/center/canvas/vueFlowMapping'
import type { FlowDraftContent } from '@/features/designer/center/graph/flowGraphSource'

const DRAIN_MS = 5000 // long enough for every save and re-read in this file
let clock: FakeClock

beforeEach(() => {
  clock = fakeClock()
})

describe('Center session draft saving', () => {
  it('keeps the version and local edits after a storage refusal, then saves them with the next edit', async () => {
    const { center, once, calls, drafts } = draftSetup([unassigned()])
    await clock.advance(DRAIN_MS)
    once('saveDraft', async () => { throw { code: 'document_storage_unwritable' } })
    center.dropOnCanvas('f1', dataTransfer('task'), 560, 320)
    await clock.advance(60)
    expect(loadViews(calls)).toHaveLength(1)
    expect(shown(center).draft?.version).toBe(0)
    expect(shown(center).nodes.filter((n) => n.id.startsWith('tmp_'))).toHaveLength(1)
    expect(center.state.edits.f1.errorCode).toBe('document_storage_unwritable')
    center.dropOnCanvas('f1', dataTransfer('task'), 800, 320)
    await clock.advance(DRAIN_MS)
    expect(drafts[0].version).toBe(0)
    expect(drafts[0].content.nodes).toHaveLength(2)
    expect(center.state.edits.f1.status).toBe('idle')
  })

  it('a Palette drop creates the first draft and stores the node position once it has its key', async () => {
    const { center, drafts, layouts } = draftSetup([unassigned()])
    await clock.advance(DRAIN_MS)
    expect(center.dropOnCanvas('f1', dataTransfer('task'), 560, 320)).toBe(true)
    const local = shown(center).nodes.find((n) => n.id.startsWith('tmp_'))!
    expect([local.title, local.x, local.y, local.structureEditable]).toEqual(['구현', 560, 320, true])
    expect(toVueFlowNodes(shown(center), null).find((n) => n.id === local.id)?.connectable).toBe(true)
    center.moveNode('f1', local.id, 600, 330)              // not stored yet: no key
    await clock.advance(60)
    expect(drafts).toHaveLength(1)
    expect(drafts[0].version).toBe(0)
    expect(drafts[0].content.nodes).toEqual([{ key: local.id, isNew: true, nodeType: 'document', docType: 'T', paletteItemId: 'task', label: '구현', assignee: null }])
    await clock.advance(DRAIN_MS)
    expect(shown(center).nodes.map((n) => n.id)).toEqual(['doc:r', 'gn_new10'])
    expect(layouts).toEqual([{ positions: [{ nodeId: 'gn_new10', x: 600, y: 330 }], viewport: null }])
    expect(center.state.edits.f1.status).toBe('idle')
  })

  it('connect, remove and undo edit the draft; a drop without Palette data is ignored', async () => {
    const graph = unassigned(2, {
      nodes: [
        { id: 'gn_a', kind: 'requirement', title: 'R', x: 0, y: 320, movable: true, structureEditable: true,
          definition: { nodeType: 'document', docType: 'R', paletteItemId: null, label: 'R', assignee: null } },
        { id: 'gn_b', kind: 'design', title: 'D', x: 260, y: 320, movable: true, structureEditable: true,
          definition: { nodeType: 'document', docType: 'D', paletteItemId: 'basic_design', label: 'D', assignee: null } },
      ],
    })
    const { center, drafts } = draftSetup([graph])
    await clock.advance(DRAIN_MS)
    expect(center.dropOnCanvas('f1', { getData: () => '' }, 1, 1)).toBe(false)
    expect(center.checkConnection('f1', 'gn_a', 'doc:r')).toEqual({ ok: false, reason: 'not_editable' })
    expect(center.connectNodes('f1', 'gn_a', 'gn_b')).toBe(true)
    expect(center.connectNodes('f1', 'gn_a', 'gn_b')).toBe(false)                 // duplicate
    expect(shown(center).edges.map((e) => [e.source, e.target, e.editable])).toEqual([['gn_a', 'gn_b', true]])
    expect(center.removeNode('f1', 'gn_b')).toBe(true)
    expect(shown(center).edges).toEqual([])
    expect(center.state.edits.f1.canUndo).toBe(true)
    expect(center.undoEdit('f1')).toBe(true)
    expect(shown(center).nodes.map((n) => n.id).sort()).toEqual(['gn_a', 'gn_b'])
    expect(shown(center).edges).toHaveLength(1)
    await clock.advance(DRAIN_MS)
    expect(drafts.at(-1)!.version).toBe(2)
    expect(drafts.at(-1)!.content.nodes.map((n) => n.key)).toEqual(['gn_a', 'gn_b'])
  })

  it('a refused save keeps the card and retries without rolling back its position', async () => {
    for (const code of ['draft_version_conflict', 'request_failed', 'graph_node_protected']) {
      const { center, once, calls } = draftSetup([unassigned(1)])
      await clock.advance(DRAIN_MS)
      once('saveDraft', async () => { throw { code } })
      center.dropOnCanvas('f1', dataTransfer('task'), 10, 10)
      const id = shown(center).nodes.find((node) => node.id.startsWith('tmp_'))!.id
      center.moveNode('f1', id, 500, 700)
      await clock.advance(60)
      expect(shown(center).nodes).toHaveLength(2)
      expect(shown(center).nodes.find((node) => node.id === id)).toMatchObject({ x: 500, y: 700 })
      await clock.advance(1100)
      expect(argsOf(calls, 'saveDraft')).toHaveLength(2)
      const retried = argsOf(calls, 'saveDraft')[1][3] as FlowDraftContent
      expect(retried.nodes.filter((n) => n.isNew).map((n) => n.label), code).toEqual(['구현'])
      expect(center.state.edits.f1.status).toBe('idle')
      expect(shown(center).nodes.find((node) => node.id.startsWith('gn_'))).toMatchObject({ x: 500, y: 700 })
      center.dispose()
    }
  })

  it('a re-read asked while a draft save waits runs only after the save', async () => {
    const { center, calls } = draftSetup([unassigned()])
    await clock.advance(DRAIN_MS)
    center.dropOnCanvas('f1', dataTransfer('task'), 10, 10)
    const before = loadViews(calls).length
    center.reloadDraft('f1')                                  // a re-read request while busy
    expect(loadViews(calls).length).toBe(before)
    await clock.advance(DRAIN_MS)
    expect(loadViews(calls).length).toBe(before + 1)
  })

  it('validate and confirm run on the saved version; confirmation re-reads the Flow', async () => {
    const { center, calls } = draftSetup([unassigned(1), unassigned(1)])
    await clock.advance(DRAIN_MS)
    await center.validateDraft('f1')
    expect(argsOf(calls, 'validateDraft')).toContainEqual(['p', 'f1', 1])
    expect(center.state.edits.f1.check).toEqual({ confirmable: true, issues: [] })
    await center.confirmDraft('f1')
    expect(argsOf(calls, 'confirmDraft')).toContainEqual(['p', 'f1', 1, null])
    expect(center.state.edits.f1.notice).toEqual({ kind: 'confirmed', revisionNo: 1 })
    await clock.advance(DRAIN_MS)
    expect(loadViews(calls).at(-1)).toEqual({ view: undefined })
  })

  it('a refused confirmation shows its issues; an ownership refusal re-reads', async () => {
    const { center, once, calls } = draftSetup([unassigned(1)])
    await clock.advance(DRAIN_MS)
    once('confirmDraft', async () => {
      throw Object.assign(new Error('x'), { code: 'graph_validation_failed', issues: [{ code: 'rule_undecided', structure: 'branch', nodeIds: ['gn_a'], edgeIds: ['ge_1'], message: '분기' }] })
    })
    await center.confirmDraft('f1')
    expect(center.state.edits.f1.check?.issues.map((i) => i.nodeIds)).toEqual([['gn_a']])
    once('confirmDraft', async () => {
      throw Object.assign(new Error('x'), { code: 'flow_owned_by_v01' })
    })
    const before = loadViews(calls).length
    await center.confirmDraft('f1')
    expect(center.state.edits.f1.notice).toEqual({ kind: 'error', code: 'flow_owned_by_v01' })
    await clock.advance(DRAIN_MS)
    expect(loadViews(calls).length).toBe(before + 1)
  })
})
