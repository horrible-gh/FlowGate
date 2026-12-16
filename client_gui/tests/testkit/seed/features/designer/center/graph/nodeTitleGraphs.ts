// Card and graph builders with title states for the card title specs.
import type { FlowGraph, FlowGraphNode, FlowGraphTitleState } from '@/features/designer/center/graph/flowGraph'

export const TITLE_FLOW = 'test2.default.0052'

export const ts = (title: string | null, version: number, titleSource: string | null = title === null ? null : 'human'): FlowGraphTitleState => ({ title, titleSource, version })

/** A draft card of the Flow; `nodeType` 'custom' makes a custom card named after an external approval. */
export function card(id: string, fields: Partial<FlowGraphNode> = {}, nodeType = 'document'): FlowGraphNode {
  const custom = nodeType === 'custom'
  return {
    id,
    kind: custom ? 'custom' : 'requirement',
    title: custom ? '외부 승인' : '요구사항',
    state: 'draft',
    docType: custom ? null : 'R',
    x: 0,
    y: 0,
    movable: true,
    structureEditable: true,
    definition: { nodeType, docType: custom ? null : 'R', paletteItemId: custom ? null : 'requirement', label: custom ? '외부 승인' : '요구사항', assignee: null },
    titleState: ts(null, 0),
    ...fields,
  }
}

export const graphOf = (nodes: FlowGraphNode[], extra: Partial<FlowGraph> = {}): FlowGraph => ({
  flowId: TITLE_FLOW,
  ownership: 'graph',
  nodes,
  edges: [],
  draft: { version: 4, editable: true, confirmable: true, blockedReason: null, baseRevisionNo: 1 },
  viewMode: 'draft',
  latestRevisionNo: 1,
  ...extra,
})
