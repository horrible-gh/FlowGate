// Graph builders shared by the designer center canvas specs: a mixed Graph and a draft Graph with two editable nodes.
import type { FlowGraph, FlowGraphNode } from '@/features/designer/center/graph/flowGraph'

export const def = (nodeType: string, docType: string | null, label: string) => ({
  nodeType,
  docType,
  paletteItemId: null,
  label,
  assignee: null,
})

export const node = (id: string, state: string | null, extra: Partial<FlowGraphNode> = {}): FlowGraphNode => ({
  id,
  kind: 'task',
  title: id,
  state,
  x: 0,
  y: 0,
  movable: true,
  ...extra,
})

/**
 * A draft next to two documents: the execution edge between the documents is progressed, the reference
 * relation between the same two is not, and neither is the draft edge.
 */
export function mixedGraph(): FlowGraph {
  return {
    flowId: 'f1',
    ownership: 'unassigned',
    viewport: { x: 0, y: 0, zoom: 1 },
    nodes: [
      { id: 'doc:r', kind: 'requirement', title: 'R 문서', state: 'done', x: 0, y: 0, movable: true },
      { id: 'doc:t', kind: 'task', title: 'T 문서', state: 'in_progress', x: 260, y: 0, movable: true },
      { id: 'gn_a', kind: 'design', docType: 'L', title: '로직 노드', state: 'draft', x: 0, y: 320, movable: true, structureEditable: true, definition: def('document', 'L', '로직 노드') },
      { id: 'gn_b', kind: 'design', docType: 'DB', title: 'DB 노드', state: 'draft', x: 260, y: 320, movable: true, structureEditable: true, definition: def('document', 'DB', 'DB 노드') },
    ],
    edges: [
      { id: 'seq:doc:r>doc:t', source: 'doc:r', target: 'doc:t', edgeClass: 'execution' },
      { id: 'ref:triggered_by:r>t', source: 'doc:r', target: 'doc:t', edgeClass: 'reference' },
      { id: 'ge_ab', source: 'gn_a', target: 'gn_b', edgeClass: 'execution', editable: true },
    ],
    draft: { version: 2, editable: true, confirmable: true, blockedReason: null, baseRevisionNo: null },
    viewMode: 'draft',
  }
}

/** A stored draft of a Graph Flow: two draft nodes (a requirement and a design) that can be connected and edited. */
export function draftGraph(): FlowGraph {
  return {
    flowId: 'f1',
    ownership: 'unassigned',
    viewport: { x: 0, y: 0, zoom: 1 },
    nodes: [
      { id: 'doc:r', kind: 'requirement', title: 'R 문서', state: 'done', x: 0, y: 0, movable: true },
      { id: 'gn_a', kind: 'requirement', title: '요구', state: 'draft', x: 0, y: 320, movable: true, structureEditable: true, definition: def('document', 'R', '요구') },
      { id: 'gn_b', kind: 'design', title: '설계', state: 'draft', x: 260, y: 320, movable: true, structureEditable: true, definition: def('document', 'D', '설계') },
    ],
    edges: [],
    draft: { version: 2, editable: true, confirmable: true, blockedReason: null, baseRevisionNo: null },
    viewMode: 'draft',
  }
}
