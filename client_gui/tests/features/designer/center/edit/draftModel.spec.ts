import { describe, expect, it } from 'vitest'
import {
  draftContent,
  draftFromGraph,
  remapDraft,
  remapGraph,
  withDraft,
} from '@/features/designer/center/edit/draftModel'
import { applyCommand } from '@/features/designer/center/edit/graphEditCommands'
import type { FlowGraph } from '@/features/designer/center/graph/flowGraph'
import { draftNode } from '@testkit/seed/features/designer/center/edit/draftFixtures'

describe('draft model', () => {
  const graph: FlowGraph = {
    flowId: 'f',
    nodes: [
      { id: 'doc:r', kind: 'requirement', title: 'R', x: 0, y: 0, movable: true },
      { id: 'gn_a', kind: 'design', title: '설계', x: 0, y: 320, movable: true, structureEditable: true,
        definition: { nodeType: 'document', docType: 'D', paletteItemId: 'basic_design', label: '설계', assignee: null } },
    ],
    edges: [{ id: 'ref:1', source: 'doc:r', target: 'doc:r', edgeClass: 'reference' }],
  }

  it('takes only editable draft nodes and puts an edited draft back', () => {
    const draft = draftFromGraph(graph)
    expect(draft.nodes.map((n) => n.key)).toEqual(['gn_a'])
    const edited = applyCommand(draft, { type: 'add_node', node: { ...draftNode('tmp_t', 260, 320, 'T'), kind: 'task', label: '구현' } })!.model
    const linked = applyCommand(edited, { type: 'connect', edge: { key: 'tmp_e', isNew: true, source: 'gn_a', target: 'tmp_t' } })!.model
    const shown = withDraft(graph, linked)
    expect(shown.nodes.map((n) => [n.id, n.x, n.y, n.structureEditable === true])).toEqual([
      ['doc:r', 0, 0, false], ['gn_a', 0, 320, true], ['tmp_t', 260, 320, true],
    ])
    expect(shown.edges.map((e) => [e.id, e.editable === true])).toEqual([['ref:1', false], ['tmp_e', true]])
    expect(draftContent(linked)).toEqual({
      nodes: [
        { key: 'gn_a', isNew: false, nodeType: 'document', docType: 'D', paletteItemId: 'basic_design', label: '설계', assignee: null },
        { key: 'tmp_t', isNew: true, nodeType: 'document', docType: 'T', paletteItemId: null, label: '구현', assignee: null },
      ],
      edges: [{ key: 'tmp_e', isNew: true, source: 'gn_a', target: 'tmp_t' }],
    })
    const keyMap = { tmp_t: 'gn_t', tmp_e: 'ge_e' }
    expect(remapDraft(linked, keyMap).edges).toEqual([{ key: 'ge_e', isNew: false, source: 'gn_a', target: 'gn_t' }])
    expect(remapGraph(shown, keyMap).nodes.map((n) => n.id)).toEqual(['doc:r', 'gn_a', 'gn_t'])
  })
})
