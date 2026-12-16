// FlowCanvas read body with two movable Nodes, one fixed Node and two Edges for the Center layout specs.
import type { FlowCanvas } from '@/features/project'

export function canvas(overrides: Partial<FlowCanvas> = {}): FlowCanvas {
  const node = (key: string, x: number, move = true) => ({
    nodeKey: key, identitySource: 'document', origin: 'document', kind: 'requirement', docType: 'R', title: key,
    state: 'done', position: { x, y: 0, source: 'auto' }, editable: { move, structure: false }, document: null, slot: null,
  })
  return {
    flowId: 'f1',
    projectId: 'p',
    ownership: { state: 'v01', sequenceRootDocId: 'f1.0001-R', graphRevisionNo: null, assignedAt: null },
    projection: 'sequence',
    nodes: [node('doc:a', 0), node('slot_b', 260), node('doc:c', 520, false)],
    edges: [
      { edgeId: 'seq:doc:a>slot_b', edgeClass: 'execution', origin: 'sequence', source: 'doc:a', target: 'slot_b', relation: null, editable: false },
      { edgeId: 'ref:target:a>c', edgeClass: 'reference', origin: 'document_relation', source: 'doc:a', target: 'doc:c', relation: 'target', editable: false },
    ],
    externalRelations: [],
    viewport: null,
    identity: { sequenceTag: null, rematched: false, retiredNodeKeys: [] },
    collapsed: { applied: [], ignoredKeys: [], hiddenCounts: {} },
    ...overrides,
  }
}
