// F116-5 — the Canvas lines (requirement 3.8 of F116-1): what the Canvas draws of the lines the server computed from
// the arrows (F116-2). Pure TypeScript, no Vue: the mapping (vueFlowMapping.ts), the Canvas, the arrow menu
// (contextMenu) and the session share it.
//
// - A line is told by its arrows' color only. No line name, number or branch is written on the Canvas: no band over a
//   card, no hover text. Line 1 keeps the run state colors every Flow has (a Flow that never
//   branches looks as before); line 2 on takes one of LINE_COLORS and shows its run state by the stroke instead —
//   faint before the run, dashed and moving while it runs, bold once run. A problem arrow stays orange on any line.
// - A click on a card or an arrow of a branched Flow keeps that line and fades the rest (lineFocus); a second click on
//   the same card / arrow or a click on the blank Canvas shows every line again.
// - A join card (node type `join`, F116-4) has a shape of its own; a plain card fed by two or more lines (a Flow drawn
//   before the join rule) is marked "use a join card".
// - The arrow menu's "continue the original line" (F116-2 mainline) is offered on a branch arrow only: an execution
//   arrow whose source card has two or more execution arrows out.
import type { FlowGraph, FlowGraphEdge, FlowGraphLines, FlowGraphNode } from '../graph/flowGraph'

/** The node type of a join card (F116-2 / F116-4 `JOIN_NODE_TYPE`) and its palette id (the chat's default). */
export const JOIN_NODE_TYPE = 'join'
export const JOIN_PALETTE_ID = 'join'

/** A draft key the server has not answered yet (draftModel `CLIENT_KEY_PREFIX`): no mainline can name it. */
const CLIENT_KEY_PREFIX = 'tmp_'

/**
 * The colors of line 2 on (`_02` first), taken in turn after the last (32 lines repeat them; lines next in number never
 * share one). Kept apart from the run state colors line 1 is drawn in — gray, info blue, success teal and
 * the problem orange — and from each other on the dark Canvas.
 */
export const LINE_COLORS: readonly string[] = Object.freeze(['#b48cff', '#f472b6', '#a3e635', '#facc15', '#f43f5e'])

/** The color of a line, or null: line 1 (drawn in the run state colors) and no line have none. */
export function lineColor(lineNo: number | null | undefined): string | null {
  if (typeof lineNo !== 'number' || !Number.isInteger(lineNo) || lineNo < 2) return null
  return LINE_COLORS[(lineNo - 2) % LINE_COLORS.length]
}

/** The `_02` suffix of a line (null for line 1), as the server names it (F116-2 `line_suffix`). */
export function lineSuffix(lineNo: number): string | null {
  return lineNo > 1 ? `_${String(lineNo).padStart(2, '0')}` : null
}

/**
 * The branch of a line as the server named it (null without a git branch, or for a line no card is on — such a line
 * never gets a branch, F116-3).
 */
export function lineBranch(lines: FlowGraphLines | null | undefined, lineNo: number): string | null {
  if (!lines?.flowBranch) return null
  return lines.lines.find((line) => line.lineNo === lineNo)?.branch ?? null
}

/** What the Canvas keeps of a card's line (never written on the card: it marks the card `data-line-no` only). */
export interface LineBandView {
  readonly lineNo: number
  /** `_02` ...; null for line 1. */
  readonly suffix: string | null
  /** The line's branch (git Flows only), else null. */
  readonly branch: string | null
  /** The line's arrow color; null for line 1. */
  readonly color: string | null
  /** The card is the first card of its line. */
  readonly head: boolean
  /** The line's number is pinned (its branch was made): arrows never renumber it. */
  readonly pinned: boolean
}

/** The line of a card, or null (no line read for it). */
export function lineBand(graph: Pick<FlowGraph, 'lines'>, node: Pick<FlowGraphNode, 'line'>): LineBandView | null {
  const line = node.line
  if (!line || !Number.isInteger(line.lineNo) || line.lineNo < 1) return null
  return {
    lineNo: line.lineNo,
    suffix: line.suffix ?? lineSuffix(line.lineNo),
    branch: lineBranch(graph.lines, line.lineNo),
    color: lineColor(line.lineNo),
    head: line.head,
    pinned: line.pinned,
  }
}

/** A join card: its definition says `join` (a placed one), or the server drew it as the `join` kind. */
export function isJoinNode(node: Pick<FlowGraphNode, 'kind' | 'definition'>): boolean {
  return node.definition?.nodeType === JOIN_NODE_TYPE || node.kind === JOIN_NODE_TYPE
}

const isExecution = (edge: Pick<FlowGraphEdge, 'edgeClass'>) => !edge.edgeClass || edge.edgeClass === 'execution'

/** What the arrow menu offers for "continue the original line" on one arrow. */
export interface ContinueLineChoice {
  readonly source: string
  readonly target: string
  /** The arrow already continues its source card's line (nothing to change). */
  readonly current: boolean
  /** The arrow is not stored yet (a `tmp_` key): the server cannot be told about it before the draft save answers. */
  readonly unsaved: boolean
}

/**
 * The "continue the original line" choice of an arrow: null when the arrow is no branch arrow (one arrow out of its
 * source card, a reference line) or the Canvas read no lines (an older server, a sample source).
 */
export function continueLineChoice(graph: Pick<FlowGraph, 'nodes' | 'edges' | 'lines'>, edgeId: string): ContinueLineChoice | null {
  if (!graph.lines) return null
  const edge = graph.edges.find((candidate) => candidate.id === edgeId)
  if (!edge || !isExecution(edge)) return null
  const out = graph.edges.filter((candidate) => candidate.source === edge.source && isExecution(candidate))
  if (out.length < 2) return null
  const source = graph.nodes.find((node) => node.id === edge.source)
  const chosen = graph.lines.mainlines.find((mainline) => mainline.source === edge.source)
  const current = chosen
    ? chosen.target === edge.target
    : typeof edge.lineNo === 'number' && edge.lineNo === source?.line?.lineNo
  return { source: edge.source, target: edge.target, current, unsaved: edge.id.startsWith(CLIENT_KEY_PREFIX) }
}

/**
 * Whether taking `choice` would move a card that has started (`started`: the protected cards) off the line it ran on:
 * the arrow's own target, or the target of the arrow that continues the line now. The server refuses such a change
 * (409 `graph_line_mainline_started`), so the arrow menu shows the item disabled.
 */
export function continueLineMovesStarted(
  graph: Pick<FlowGraph, 'nodes' | 'edges' | 'lines'>,
  choice: Pick<ContinueLineChoice, 'source' | 'target'>,
  started: ReadonlySet<string>,
): boolean {
  if (started.has(choice.target)) return true
  const source = graph.nodes.find((node) => node.id === choice.source)
  const chosen = graph.lines?.mainlines.find((mainline) => mainline.source === choice.source)
  const current = chosen?.target ?? graph.edges.find((edge) => edge.source === choice.source && isExecution(edge)
    && typeof edge.lineNo === 'number' && edge.lineNo === source?.line?.lineNo)?.target
  return current !== undefined && started.has(current)
}

/**
 * The shown Graph with the lines of a newer read taken over — each card's line and join mark, each arrow's line, and the
 * top-level lines — and nothing else (the cards, positions, run state and the draft editor stay as they are). Used after
 * a stored draft save, so a branch drawn just now gets its new line's band without reading the Flow again as a whole.
 */
export function withLines(graph: FlowGraph, read: Pick<FlowGraph, 'nodes' | 'edges' | 'lines'>): FlowGraph {
  const nodes = new Map(read.nodes.map((node) => [node.id, node] as const))
  const edges = new Map(read.edges.map((edge) => [edge.id, edge] as const))
  return {
    ...graph,
    lines: read.lines ?? null,
    nodes: graph.nodes.map((node) => {
      const fresh = nodes.get(node.id)
      return fresh ? { ...node, line: fresh.line ?? null, joinCardNeeded: fresh.joinCardNeeded === true } : node
    }),
    edges: graph.edges.map((edge) => {
      const fresh = edges.get(edge.id)
      return fresh ? { ...edge, lineNo: fresh.lineNo ?? null, continuesLine: fresh.continuesLine === true } : edge
    }),
  }
}

/** The Graph draws two or more lines (a card or an arrow on line 2 or later): only then does a line focus mean anything. */
export function hasBranchLines(graph: Pick<FlowGraph, 'nodes' | 'edges'>): boolean {
  return graph.nodes.some((node) => (node.line?.lineNo ?? 1) > 1)
    || graph.edges.some((edge) => typeof edge.lineNo === 'number' && edge.lineNo > 1)
}

/**
 * The line a click focuses: the line of the one selected card, else of the selected arrow; null when the Graph has a
 * single line (nothing to fade), several cards are selected, or the clicked thing is on no line.
 */
export function focusedLine(
  graph: Pick<FlowGraph, 'nodes' | 'edges'>,
  selectedNodeIds: readonly string[],
  selectedEdgeId: string | null,
): number | null {
  if (!hasBranchLines(graph)) return null
  if (selectedNodeIds.length === 1) {
    const lineNo = graph.nodes.find((node) => node.id === selectedNodeIds[0])?.line?.lineNo
    return typeof lineNo === 'number' && lineNo >= 1 ? lineNo : null
  }
  if (selectedNodeIds.length > 1 || selectedEdgeId === null) return null
  const lineNo = graph.edges.find((edge) => edge.id === selectedEdgeId)?.lineNo
  return typeof lineNo === 'number' && lineNo >= 1 ? lineNo : null
}

/** What stays bright while a line is focused. */
export interface LineFocus {
  readonly lineNo: number
  readonly nodeIds: ReadonlySet<string>
  readonly edgeIds: ReadonlySet<string>
}

/**
 * The cards and arrows of line `lineNo`: its arrows, the cards on it, and both ends of its arrows — the card it branches
 * from and the join card it ends in stay bright with it.
 */
export function lineFocus(graph: Pick<FlowGraph, 'nodes' | 'edges'>, lineNo: number): LineFocus {
  const nodeIds = new Set(graph.nodes.filter((node) => node.line?.lineNo === lineNo).map((node) => node.id))
  const edgeIds = new Set<string>()
  for (const edge of graph.edges) {
    if (edge.edgeClass === 'reference' || edge.lineNo !== lineNo) continue
    edgeIds.add(edge.id)
    nodeIds.add(edge.source)
    nodeIds.add(edge.target)
  }
  return { lineNo, nodeIds, edgeIds }
}
