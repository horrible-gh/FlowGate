// A Canvas read of a Flow with three lines and a join card, and the Graph made from it, for the line band specs.
import { toFlowGraph } from '@/features/designer/center/graph/serverFlowGraphSource'
import type { FlowGraph } from '@/features/designer/center/graph/flowGraph'
import { toFlowCanvas } from '@/features/project/flowCanvasApi'

export const FLOW_BRANCH = 'flow_branch_main'

export interface RawCanvasOptions {
  git?: boolean
  run?: Record<string, unknown> | null
}

/** A Canvas read of A -> B -> J, A -> C -> J (J a join card), A -> D, and X a plain card fed by B and D (an old Flow). */
export function rawCanvas(options: RawCanvasOptions = {}) {
  const git = options.git !== false
  const node = (key: string, line: Record<string, unknown> | null, extra: Record<string, unknown> = {}) => ({
    node_key: key, kind: 'task', doc_type: 'T', title: key, position: { x: 0, y: 0, source: 'auto' },
    editable: { move: true, structure: true },
    graph_node: { node_type: 'document', label: key, palette_item_id: 'task' },
    line, join_card_needed: false, ...extra,
  })
  return {
    flow_id: 'f1', project_id: 'p1', ownership: { state: 'graph' }, projection: 'graph',
    nodes: [
      node('A', { line_no: 1, suffix: null, head: true, pinned: true }),
      node('B', { line_no: 1, suffix: null, head: false, pinned: false }),
      node('C', { line_no: 2, suffix: '_02', head: true, pinned: true }),
      node('D', { line_no: 3, suffix: '_03', head: true, pinned: false }),
      node('J', { line_no: 1, suffix: null, head: false, pinned: false }, {
        kind: 'join', doc_type: null, graph_node: { node_type: 'join', label: '합류', palette_item_id: 'join' },
      }),
      node('X', { line_no: 1, suffix: null, head: false, pinned: false }, { join_card_needed: true }),
      node('Y', null),
    ],
    edges: [
      { edge_id: 'e1', edge_class: 'execution', source: 'A', target: 'B', line_no: 1, continues_line: true, editable: true },
      { edge_id: 'e2', edge_class: 'execution', source: 'A', target: 'C', line_no: 2, continues_line: false, editable: true },
      { edge_id: 'e3', edge_class: 'execution', source: 'A', target: 'D', line_no: 3, continues_line: false, editable: true },
      { edge_id: 'e4', edge_class: 'execution', source: 'B', target: 'J', line_no: 1, continues_line: true, editable: true },
      { edge_id: 'e5', edge_class: 'execution', source: 'C', target: 'J', line_no: 2, continues_line: false, editable: true },
      { edge_id: 'e6', edge_class: 'execution', source: 'D', target: 'X', line_no: 3, continues_line: false, editable: true },
      { edge_id: 'e7', edge_class: 'execution', source: 'B', target: 'X', line_no: 1, continues_line: true, editable: true },
    ],
    external_relations: [], identity: {}, collapsed: {},
    view: { mode: 'draft', revision_no: null, draft_version: 3 },
    graph: { draft: { draft_version: 3, confirmable: true }, latest_revision_no: 1 },
    run: options.run === undefined ? null : options.run,
    lines: {
      flow_branch: git ? FLOW_BRANCH : null,
      lines: [
        { line_no: 1, suffix: null, head_node_key: 'A', pinned: true, edge_ids: ['e1', 'e4', 'e7'], branch: git ? FLOW_BRANCH : null },
        { line_no: 2, suffix: '_02', head_node_key: 'C', pinned: true, edge_ids: ['e2', 'e5'], branch: git ? `${FLOW_BRANCH}_02` : null },
        { line_no: 3, suffix: '_03', head_node_key: 'D', pinned: false, edge_ids: ['e3', 'e6'], branch: git ? `${FLOW_BRANCH}_03` : null },
      ],
      mainlines: [],
      violations: [{ node_key: 'X', lines: [1, 3], edge_ids: ['e6', 'e7'] }],
    },
  }
}

export const graphOf = (options?: RawCanvasOptions): FlowGraph => toFlowGraph(toFlowCanvas(rawCanvas(options)))
