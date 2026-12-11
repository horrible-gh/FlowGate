// The targets and selections the Q&A specs open: a document with its card line (a body to check), another document, one without questions, and a card just placed.
import type { FlowGraph, FlowGraphCardDocument, FlowGraphNode, FlowGraphSelection } from '@/features/designer/center/graph/flowGraph'
import type { InspectorCardDocument, InspectorTarget } from '@/features/designer/inspector/inspectorTarget'
import { SELECTIONS, selectionOf, targetOf } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import { qnaDoc, qnaEmptyDoc, qnaOtherDoc } from '@testkit/seed/features/qna/qnaServer'

/** The card line of a document whose body is there (answering needs one); `fields` change it. */
export const qnaCardLine = (docId: string, fields: Partial<InspectorCardDocument> = {}): InspectorCardDocument => ({
  slot: 'report',
  docType: 'TR',
  author: 'run',
  docId,
  title: docId,
  status: 'open',
  docReviewStatus: 'approved',
  hasBody: true,
  bodyState: null,
  ...fields,
})

/** The sequence Flow's report Node on the default document with its card line, unless `fields` give other values. */
export function qnaTarget(fields: Partial<InspectorTarget> = {}): InspectorTarget {
  const docId = fields.docId === undefined ? qnaDoc : fields.docId
  return { ...targetOf(SELECTIONS.sequence), cardDocuments: docId ? [qnaCardLine(docId)] : [], ...fields }
}

/** The same Flow's Node on another document (it has one question). */
export const qnaOtherTarget = (fields: Partial<InspectorTarget> = {}): InspectorTarget => qnaTarget({ docId: qnaOtherDoc, nodeId: `doc:${qnaOtherDoc}`, ...fields })

/** The same Flow's Node on a document without questions. */
export const qnaEmptyTarget = (fields: Partial<InspectorTarget> = {}): InspectorTarget => qnaTarget({ docId: qnaEmptyDoc, nodeId: `doc:${qnaEmptyDoc}`, ...fields })

/** The target of a Graph, Flow or unassigned selection with the card line of its document. */
export function qnaTargetOfSelection(selection: FlowGraphSelection): InspectorTarget {
  const target = targetOf(selection)
  return { ...target, cardDocuments: target.docId ? [qnaCardLine(target.docId)] : [] }
}

/** The sequence selection whose Node carries the card line of its document (the Frame reads the line from the Node). */
export function qnaSelection(): FlowGraphSelection {
  const { node } = SELECTIONS.sequence
  return { ...SELECTIONS.sequence, node: { ...node, cardDocuments: [qnaCardLine(qnaDoc)] } }
}

/** The selection of the same Flow's other document, as the Canvas gives it: that document's Node. */
export function qnaOtherSelection(): FlowGraphSelection {
  const { node, ...rest } = qnaSelection()
  return { ...rest, node: { ...node, id: `doc:${qnaOtherDoc}`, document: { ...node.document!, docId: qnaOtherDoc }, cardDocuments: [qnaCardLine(qnaOtherDoc)] } }
}

const PLACED_FLOW = 'flowgate.v02.0060'
/** The instruction document of a card just placed in an unassigned Flow. */
export const qnaPlacedDoc = `${PLACED_FLOW}.0009-T`

const placedLine = (slot: string, docType: string, docId: string, author: 'human' | 'run', hasBody?: boolean): FlowGraphCardDocument => ({
  slot,
  docType,
  author,
  docId,
  title: `card ${slot}`,
  status: 'draft',
  docReviewStatus: null,
  ...(hasBody === undefined ? {} : { hasBody }),
})

/** A task card as the shown Graph has it right after the save answered its key: its instruction is written, its report not. */
export function qnaPlacedSelection(): FlowGraphSelection {
  const node: FlowGraphNode = {
    id: 'gn_t',
    kind: 'task',
    title: 'new card',
    state: 'draft',
    docType: 'T',
    x: 0,
    y: 0,
    structureEditable: true,
    definition: { nodeType: 'document', docType: 'T', paletteItemId: null, label: 'new card', assignee: null, rootBound: false },
    document: { docId: qnaPlacedDoc, typeCode: 'T', seq: null, title: 'card instruction', docReviewStatus: null, status: 'draft', supersedes: [] },
    cardDocuments: [placedLine('instruction', 'T', qnaPlacedDoc, 'human', true), placedLine('report', 'TR', `${PLACED_FLOW}.0010-TR`, 'run')],
  }
  const graph: FlowGraph = {
    flowId: PLACED_FLOW,
    nodes: [node],
    edges: [],
    ownership: 'unassigned',
    viewMode: 'draft',
    draft: { version: 1, editable: true, confirmable: true, blockedReason: null, baseRevisionNo: null },
  }
  return selectionOf(graph, node.id)
}
