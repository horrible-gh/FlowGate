// the Graph draft the Center edits:
// the draft's nodes and execution edges taken from the shown Graph, the whole-draft content a
// save sends, key remapping once a save answers the keys of new nodes / edges, and the shown
// Graph rebuilt from an edited draft. Pure: no Vue, no transport.
// a Graph Flow's latest revision shown with no draft is offered for
// editing as is (`editableRevision`) — its first edit saves a new draft (version 0, the revision's
// nodes and edges with their keys), so Edit needs no button and the revision itself never changes.
// the shown Graph keeps a draft node's documents while its kind stays, and takes
// the card lines a save answered (withCardDocuments).
// a card's title state is no part of the draft — the draft content, its saves and its undo /
// redo history never carry it (a title is saved apart, graph/nodeTitle.ts). A draft node shown again after an edit, an
// undo or a redo keeps the title and title state it shows now.
import type {
  FlowGraph,
  FlowGraphCardDocument,
  FlowGraphEdge,
  FlowGraphNode,
  FlowGraphNodeDefinition,
  FlowGraphNodeDocument,
} from '../graph/flowGraph'
import type { FlowDraftContent } from '../graph/flowGraphSource'
import { isNonLatestRevision } from '../graph/revisionView'

export const CLIENT_KEY_PREFIX = 'tmp_'

export interface DraftNode {
  /** Stored node key, or a `tmp_` client key while `isNew`. */
  readonly key: string
  readonly isNew: boolean
  readonly nodeType: string
  readonly docType: string | null
  readonly paletteItemId: string | null
  readonly label: string
  readonly assignee: FlowGraphNodeDefinition['assignee']
  /** Display only: the Canvas kind key the node is drawn with. */
  readonly kind: string
  readonly x: number
  readonly y: number
  /** A new card an undo brings back: the stored key it had while discarded. Its save discards it again. */
  readonly discardedFrom?: string
}

export interface DraftEdge {
  readonly key: string
  readonly isNew: boolean
  readonly source: string
  readonly target: string
}

export interface DraftModel {
  readonly nodes: readonly DraftNode[]
  readonly edges: readonly DraftEdge[]
}

/** What a Palette drop asks the Canvas to create (handed over by the Shell). */
export interface CanvasNodeSpec {
  /** `document` | `gate` | `custom` (P0008 §5.1). */
  readonly nodeType: string
  readonly docType: string | null
  readonly paletteItemId: string | null
  readonly label: string
  readonly kind: string
}

export const EMPTY_DRAFT: DraftModel = Object.freeze({ nodes: [], edges: [] })

const isDraftNode = (node: FlowGraphNode) => node.structureEditable === true && !!node.definition

/** The editable draft shown in `graph` (its draft nodes and the editable edges between them). */
export function draftFromGraph(graph: FlowGraph): DraftModel {
  const nodes: DraftNode[] = graph.nodes.filter(isDraftNode).map((node) => ({
    key: node.id,
    isNew: node.id.startsWith(CLIENT_KEY_PREFIX),
    nodeType: node.definition!.nodeType,
    docType: node.definition!.docType,
    paletteItemId: node.definition!.paletteItemId,
    label: node.definition!.label,
    assignee: node.definition!.assignee,
    kind: node.kind,
    x: node.x,
    y: node.y,
  }))
  const keys = new Set(nodes.map((n) => n.key))
  const edges = graph.edges
    .filter((edge) => edge.editable === true && keys.has(edge.source) && keys.has(edge.target))
    .map((edge) => ({ key: edge.id, isNew: edge.id.startsWith(CLIENT_KEY_PREFIX), source: edge.source, target: edge.target }))
  return { nodes, edges }
}

export function draftContent(model: DraftModel): FlowDraftContent {
  return {
    nodes: model.nodes.map(({ key, isNew, nodeType, docType, paletteItemId, label, assignee, discardedFrom }) => ({
      key, isNew, nodeType, docType, paletteItemId, label, assignee, ...(isNew && discardedFrom ? { discardedFrom } : {}),
    })),
    edges: model.edges.map(({ key, isNew, source, target }) => ({ key, isNew, source, target })),
  }
}

const mapKey = (key: string, keyMap: Readonly<Record<string, string>>) => keyMap[key] ?? key

export function remapDraft(model: DraftModel, keyMap: Readonly<Record<string, string>>): DraftModel {
  return {
    nodes: model.nodes.map((n) => (keyMap[n.key] ? { ...n, key: keyMap[n.key], isNew: false } : n)),
    edges: model.edges.map((e) => ({
      ...e,
      key: mapKey(e.key, keyMap),
      isNew: keyMap[e.key] ? false : e.isNew,
      source: mapKey(e.source, keyMap),
      target: mapKey(e.target, keyMap),
    })),
  }
}

/**
 * a Graph Flow showing its latest revision with no draft, made editable — its Graph
 * nodes and execution edges become the draft part, saved as a new draft (base = that revision) by
 * the first edit. Else null: another ownership or view, a stored draft (it is shown instead), or a
 * run pinned to an older revision (editing it would copy that older structure).
 */
export function editableRevision(graph: FlowGraph): FlowGraph | null {
  const latest = graph.latestRevisionNo ?? null
  if (graph.ownership !== 'graph' || graph.viewMode !== 'revision' || graph.draft || latest === null) return null
  if (isNonLatestRevision(graph)) return null
  return {
    ...graph,
    nodes: graph.nodes.map((node) => (node.definition ? { ...node, structureEditable: true } : node)),
    edges: graph.edges.map((edge) => (edge.edgeClass === 'execution' ? { ...edge, editable: true } : edge)),
    draft: { version: 0, editable: true, confirmable: true, blockedReason: null, baseRevisionNo: latest },
  }
}

/** `graph` with its draft part replaced by `model` (other nodes / edges and positions kept). */
export function withDraft(graph: FlowGraph, model: DraftModel): FlowGraph {
  const shown = new Map(graph.nodes.map((node) => [node.id, node]))
  const kept = graph.nodes.filter((node) => !isDraftNode(node))
  const nodes: FlowGraphNode[] = model.nodes.map((n) => {
    const before = shown.get(n.key)
    return {
      id: n.key,
      kind: before?.kind ?? n.kind,
      title: before?.title ?? n.label,
      state: before?.state ?? 'draft',
      docType: before?.docType ?? n.docType,
      x: before?.x ?? n.x,
      y: before?.y ?? n.y,
      positionSource: before?.positionSource ?? 'saved',
      movable: true,
      structureEditable: true,
      definition: {
        nodeType: n.nodeType, docType: n.docType, paletteItemId: n.paletteItemId, label: n.label,
        assignee: n.assignee, rootBound: before?.definition?.rootBound ?? false,
      },
      // a node keeps its documents while it keeps its kind (an edit elsewhere, a
      // move); a retyped node shows none until its save answers the new card lines (withCardDocuments).
      ...(sameKind(before, n) ? keptDocuments(before!) : {}),
      ...(before?.titleState !== undefined ? { titleState: before.titleState } : {}),
      // the line the server last placed the card on stays shown until the next read of the lines.
      ...(before?.line !== undefined ? { line: before.line } : {}),
      // the card number (`#20`), its slot, run state and command summary the server sent stay shown
      // after an edit until the next read; dropping them blanked the card number on every save.
      ...(before?.cardRef !== undefined ? { cardRef: before.cardRef } : {}),
      ...(before?.slot !== undefined ? { slot: before.slot } : {}),
      ...(before?.nodeRun !== undefined ? { nodeRun: before.nodeRun } : {}),
      ...(before?.commands !== undefined ? { commands: before.commands } : {}),
      ...(before?.subflow !== undefined ? { subflow: before.subflow } : {}),
    }
  })
  // Draft edges are exactly the editable ones; reference edges to a removed node are skipped
  // when drawn (vueFlowMapping drops dangling edges).
  const keptEdges = graph.edges.filter((edge) => edge.editable !== true)
  const shownEdges = new Map(graph.edges.map((edge) => [edge.id, edge] as const))
  const edges: FlowGraphEdge[] = model.edges.map((e) => {
    const shown = shownEdges.get(e.key)
    // an arrow keeps the line it carried while its ends stay the same.
    const same = shown && shown.source === e.source && shown.target === e.target ? shown : undefined
    return {
      id: e.key, source: e.source, target: e.target, edgeClass: 'execution', editable: true,
      ...(same?.lineNo !== undefined ? { lineNo: same.lineNo } : {}),
      ...(same?.continuesLine !== undefined ? { continuesLine: same.continuesLine } : {}),
    }
  })
  // a discarded card brought back under a new key shows discarded before its save is answered.
  const back = model.nodes.filter((n) => n.isNew && n.discardedFrom).map((n) => [n.key, true] as const)
  const discards = back.length ? { discards: { ...graph.discards, ...Object.fromEntries(back) } } : {}
  return { ...graph, ...discards, nodes: [...kept, ...nodes], edges: [...keptEdges, ...edges] }
}

const sameKind = (before: FlowGraphNode | undefined, node: DraftNode) =>
  !!before?.definition && before.definition.nodeType === node.nodeType && before.definition.docType === node.docType

const keptDocuments = (node: FlowGraphNode): Pick<FlowGraphNode, 'document' | 'cardDocuments'> => ({
  ...(node.document ? { document: node.document } : {}),
  ...(node.cardDocuments ? { cardDocuments: node.cardDocuments } : {}),
})

/**
 * the shown Graph after a draft save answered the card lines (stored node key ->
 * lines, the earlier implementation `card_documents`): each draft node takes its lines (none when the answer has none for it). A
 * draft node without a document shows its first line's document — a line a person writes first — as the
 * Canvas read does (graph_projector.first_line_document), so the placed card's Q&A and attachments work
 * before the Flow is read again.
 */
export function withCardDocuments(graph: FlowGraph, lines: Readonly<Record<string, readonly FlowGraphCardDocument[]>>): FlowGraph {
  return {
    ...graph,
    nodes: graph.nodes.map((node) => {
      if (!isDraftNode(node)) return node
      const own = lines[node.id] ?? []
      const document = node.document ?? lineDocument(own)
      return { ...node, cardDocuments: own, ...(document ? { document } : {}) }
    }),
  }
}

function lineDocument(lines: readonly FlowGraphCardDocument[]): FlowGraphNodeDocument | null {
  const filled = lines.filter((line) => line.docId !== null)
  const line = filled.find((candidate) => candidate.author === 'human') ?? filled[0]
  if (!line?.docId) return null
  return {
    docId: line.docId,
    typeCode: line.docType,
    seq: null,
    title: line.title,
    docReviewStatus: line.docReviewStatus,
    status: line.status,
    supersedes: [],
  }
}

/** `graph` with node / edge ids renamed after a save (selection and positions follow the node). */
export function remapGraph(graph: FlowGraph, keyMap: Readonly<Record<string, string>>): FlowGraph {
  return {
    ...graph,
    ...(graph.discards ? { discards: Object.fromEntries(Object.entries(graph.discards).map(([key, on]) => [mapKey(key, keyMap), on])) } : {}),
    // a renamed node names its `tmp_` key, so a card held in a drag stays the same card.
    nodes: graph.nodes.map((node) => (keyMap[node.id] ? { ...node, id: keyMap[node.id], renamedFrom: node.id } : node)),
    edges: graph.edges.map((edge) => ({
      ...edge, id: mapKey(edge.id, keyMap), source: mapKey(edge.source, keyMap), target: mapKey(edge.target, keyMap),
    })),
  }
}
