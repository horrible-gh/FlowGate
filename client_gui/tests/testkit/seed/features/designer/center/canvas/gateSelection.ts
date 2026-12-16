// A Graph Flow with a test node and a gate node, selected the way the Canvas hands a gate node to the screens.
import type { FlowGraph, FlowGraphNode, FlowGraphSelection } from '@/features/designer/center/graph/flowGraph'

const TEST_NODE: FlowGraphNode = {
  id: 'gn_ts1',
  kind: 'test',
  title: '테스트 지시',
  state: 'done',
  docType: 'TS',
  x: 0,
  y: 0,
  definition: { nodeType: 'document', docType: 'TS', paletteItemId: 'doc_ts', label: '테스트 지시', assignee: null, rootBound: false },
  document: {
    docId: 'flowgate.v02.0049.0007-TS',
    typeCode: 'TS',
    seq: 7,
    title: '테스트 지시',
    docReviewStatus: 'approved',
    status: 'closed',
    supersedes: [],
  },
  slot: null,
  nodeRun: { status: 'completed', openedAt: '2026-10-09T01:00:00Z', finishedAt: '2026-10-09T01:20:00Z', resultDocId: 'flowgate.v02.0049.0007-TS' },
}

const GATE_NODE: FlowGraphNode = {
  id: 'gn_gate',
  kind: 'approval',
  title: '확인 게이트',
  state: 'draft',
  docType: null,
  x: 260,
  y: 0,
  definition: { nodeType: 'gate', docType: null, paletteItemId: 'gate', label: '확인 게이트', assignee: null, rootBound: false },
  document: null,
  slot: null,
  nodeRun: null,
}

const GRAPH: FlowGraph = {
  flowId: 'flowgate.v02.0049',
  nodes: [TEST_NODE, GATE_NODE],
  edges: [{ id: 'e1', source: TEST_NODE.id, target: GATE_NODE.id, edgeClass: 'execution' }],
  ownership: 'graph',
  viewMode: 'draft',
  draft: { version: 3, editable: true, confirmable: true, blockedReason: null, baseRevisionNo: 2 },
}

/** The gate node of a Graph Flow with its graph, as a Canvas selection. */
export function graphGateSelection(): FlowGraphSelection {
  return { projectId: 'flowgate', graph: GRAPH, node: GATE_NODE }
}
