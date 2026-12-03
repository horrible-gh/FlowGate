// F116-5 — the Canvas line bands (requirement 3.8 of F116-1): what the Canvas draws of the lines the server computed
// from the arrows (F116-2). Pure TypeScript, no Vue: the mapping (vueFlowMapping.ts), the card band (FlowLineBand.vue),
// the arrow menu (contextMenu) and the session share it.
//
// - A card on a line shows that line's color band and name (line 1 / `_02` ...) and, when the Flow has a git branch,
//   the line's branch name. The Canvas never numbers a line itself: a card the server has not placed on a line yet
//   (placed since the last read) shows no band until the next read.
// - The arrows carrying a line get the same color under their run state color, so a line reads as one track.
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
 * The line colors by line number (line 1 first), repeated after the last. Chosen to stay apart from each other and
 * readable on the dark Canvas; line 1 takes the requirement blue of the start card.
 */
export const LINE_COLORS: readonly string[] = Object.freeze([
  '#5b8def', '#22c98c', '#f59e0b', '#ec4899', '#9b72ff', '#15c9d4', '#ef6b4a', '#a3c43a',
])

/** The color of a line, or null for no line. */
export function lineColor(lineNo: number | null | undefined): string | null {
  if (typeof lineNo !== 'number' || !Number.isInteger(lineNo) || lineNo < 1) return null
  return LINE_COLORS[(lineNo - 1) % LINE_COLORS.length]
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

/** What a card shows of its line. */
export interface LineBandView {
  readonly lineNo: number
  /** `_02` ...; null for line 1. */
  readonly suffix: string | null
  /** The line's branch (git Flows only), else null. */
  readonly branch: string | null
  readonly color: string
  /** The card is the first card of its line (the band names the line there). */
  readonly head: boolean
  /** The line's number is pinned (its branch was made): arrows never renumber it. */
  readonly pinned: boolean
}

/** The band of a card, or null (no line read for it). */
export function lineBand(graph: Pick<FlowGraph, 'lines'>, node: Pick<FlowGraphNode, 'line'>): LineBandView | null {
  const line = node.line
  const color = lineColor(line?.lineNo)
  if (!line || !color) return null
  return {
    lineNo: line.lineNo,
    suffix: line.suffix ?? lineSuffix(line.lineNo),
    branch: lineBranch(graph.lines, line.lineNo),
    color,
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
