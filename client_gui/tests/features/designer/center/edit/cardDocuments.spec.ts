import { describe, expect, it } from 'vitest'
import { deferred, type Deferred } from '@testkit/time/deferred'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { createDraftEditor } from '@/features/designer/center/edit/draftEditor'
import { draftFromGraph, withCardDocuments, withDraft } from '@/features/designer/center/edit/draftModel'
import { applyCommand } from '@/features/designer/center/edit/graphEditCommands'
import type { FlowGraph, FlowGraphCardDocument, FlowGraphNode } from '@/features/designer/center/graph/flowGraph'
import type { FlowDraftSaveResult } from '@/features/designer/center/graph/flowGraphSource'
import { toFlowGraph } from '@/features/designer/center/graph/serverFlowGraphSource'
import type { FlowCanvas } from '@/features/project'

const line = (slot: string, docType: string, docId: string | null, author: 'human' | 'run'): FlowGraphCardDocument => ({
  slot, docType, author, docId, title: `구현 · ${slot}`, status: 'draft', docReviewStatus: null,
})

const TASK_LINES = [line('instruction', 'T', 'f1.0002-T', 'human'), line('report', 'TR', 'f1.0003-TR', 'run')]

const draftNode = (id: string, docType: string, extra: Partial<FlowGraphNode> = {}): FlowGraphNode => ({
  id,
  kind: 'task',
  title: '구현',
  x: 0,
  y: 0,
  movable: true,
  structureEditable: true,
  definition: { nodeType: 'document', docType, paletteItemId: 'task', label: '구현', assignee: null },
  ...extra,
})

describe('the Canvas read keeps the card lines', () => {
  it('carries the lines on a graph or draft node and none on a node without them', () => {
    const canvas = {
      flowId: 'f1',
      projectId: 'p',
      ownership: { state: 'unassigned', sequenceRootDocId: null, graphRevisionNo: null, assignedAt: null },
      projection: 'graph',
      nodes: [
        { nodeKey: 'gn_t', identitySource: 'graph_node', origin: 'draft_node', kind: 'task', docType: 'T', title: '구현', state: 'draft', position: { x: 0, y: 0, source: 'saved' }, editable: { move: true, structure: true }, document: null, slot: null, cardDocuments: TASK_LINES },
        { nodeKey: 'doc:r', identitySource: 'document', origin: 'document', kind: 'requirement', docType: 'R', title: 'R', state: 'draft', position: { x: 0, y: 0, source: 'auto' }, editable: { move: true, structure: false }, document: null, slot: null },
      ],
      edges: [],
      externalRelations: [],
      viewport: null,
      identity: { sequenceTag: null, rematched: false, retiredNodeKeys: [] },
      collapsed: { applied: [], ignoredKeys: [], hiddenCounts: {} },
      view: { mode: 'draft', revisionNo: null, draftVersion: 1 },
      graph: { draft: null, latestRevisionNo: null, rootBinding: null },
    } as FlowCanvas
    const graph = toFlowGraph(canvas)
    expect(graph.nodes[0].cardDocuments).toEqual(TASK_LINES)
    expect(graph.nodes[1]).not.toHaveProperty('cardDocuments')
  })
})

describe('the draft model keeps the card lines', () => {
  const graph: FlowGraph = {
    flowId: 'f1',
    nodes: [{ id: 'doc:r', kind: 'requirement', title: 'R', x: 0, y: 0 }, draftNode('gn_t', 'T'), draftNode('gn_g', 'T')],
    edges: [],
  }

  it('puts the answered lines on the draft nodes and shows the first line a person writes as the document of a node without one', () => {
    const report = { ...TASK_LINES[1] }
    const shown = withCardDocuments(graph, { gn_t: [report, TASK_LINES[0]] })
    const task = shown.nodes.find((node) => node.id === 'gn_t')!
    expect(task.cardDocuments).toEqual([report, TASK_LINES[0]])
    expect(task.document).toEqual({ docId: 'f1.0002-T', typeCode: 'T', seq: null, title: '구현 · instruction', docReviewStatus: null, status: 'draft', supersedes: [] })
    // A draft node the answer has no lines for has none; a node that is not a draft node is left as it is.
    expect(shown.nodes.find((node) => node.id === 'gn_g')!.cardDocuments).toEqual([])
    expect(shown.nodes.find((node) => node.id === 'gn_g')).not.toHaveProperty('document')
    expect(shown.nodes[0]).toBe(graph.nodes[0])
  })

  it('keeps the document a node has and else shows the first filled line when no line is written by a person', () => {
    const bound = { docId: 'f1.0001-R', typeCode: 'R', seq: 1, title: 'R', docReviewStatus: null, status: 'open', supersedes: [] }
    const withDocument = { ...graph, nodes: [draftNode('gn_t', 'T', { document: bound })] }
    expect(withCardDocuments(withDocument, { gn_t: TASK_LINES }).nodes[0].document).toBe(bound)
    const runOnly = withCardDocuments(graph, { gn_t: [line('instruction', 'T', null, 'human'), line('report', 'TR', 'f1.0003-TR', 'run')] })
    expect(runOnly.nodes.find((node) => node.id === 'gn_t')!.document?.docId).toBe('f1.0003-TR')
  })

  it('keeps the documents of a node while its kind stays and drops them when it is retyped', () => {
    const shown = withCardDocuments(graph, { gn_t: TASK_LINES })
    const model = draftFromGraph(shown)
    const other = { key: 'tmp_x', isNew: true, nodeType: 'document', docType: 'N', paletteItemId: 'research', label: '조사', assignee: null, kind: 'research', x: 9, y: 9 }
    const edited = applyCommand(model, { type: 'add_node', node: other })!.model
    const kept = withDraft(shown, edited).nodes.find((node) => node.id === 'gn_t')!
    expect(kept.cardDocuments).toEqual(TASK_LINES)
    expect(kept.document?.docId).toBe('f1.0002-T')
    const retyped = { ...model, nodes: model.nodes.map((node) => (node.key === 'gn_t' ? { ...node, docType: 'N' } : node)) }
    const dropped = withDraft(shown, retyped).nodes.find((node) => node.id === 'gn_t')!
    expect(dropped).not.toHaveProperty('cardDocuments')
    expect(dropped).not.toHaveProperty('document')
  })
})

describe('the draft editor reports every stored save', () => {
  it('reports after the key renames with what the server answered, and does not report a refused save', async () => {
    const clock = fakeClock()
    const order: string[] = []
    const saves: Array<Deferred<FlowDraftSaveResult>> = []
    const editor = createDraftEditor({ nodes: [], edges: [] }, 0, {
      save: () => {
        const pending = deferred<FlowDraftSaveResult>()
        saves.push(pending)
        return pending.promise
      },
      onKeys: () => order.push('keys'),
      onSaved: (result) => order.push(`saved:${Object.keys(result.cardDocuments ?? {}).join(',')}`),
      onChange: () => {},
      delayMs: 10,
    })
    editor.apply({ type: 'add_node', node: { key: 'tmp_a', isNew: true, nodeType: 'document', docType: 'T', paletteItemId: 'task', label: '구현', assignee: null, kind: 'task', x: 0, y: 0 } })
    await clock.advance(10)
    saves[0].resolve({ version: 1, keyMap: { tmp_a: 'gn_a' }, cardDocuments: { gn_a: TASK_LINES } })
    await settle(4)
    expect(order).toEqual(['keys', 'saved:gn_a'])
    editor.apply({ type: 'add_node', node: { key: 'tmp_b', isNew: true, nodeType: 'document', docType: 'N', paletteItemId: 'research', label: '조사', assignee: null, kind: 'research', x: 0, y: 0 } })
    await clock.advance(10)
    saves[1].reject(Object.assign(new Error('x'), { code: 'save_failed' }))
    await settle(4)
    await clock.advance(60000)
    await settle(4)
    expect(order).toEqual(['keys', 'saved:gn_a'])
  })
})
