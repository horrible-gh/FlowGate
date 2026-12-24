// Card moves in the Center session (CH contracts C / D): every action that moves cards — a drop of one card or of
// the dragged selection (`moveNodes`), alignment / distribution of the selected cards (`arrangeNodes`), auto-layout at a
// spacing scale (`autoLayout`, the server's auto_layout rules) — puts the movable cards through one path
// (Graph, layout save queue) and is one entry of the Flow's undo / redo, next to its structure edits. An
// undone / redone move entry comes back through the same path; the draft is never saved for a move.
// auto-layout takes the server's layout input: when the shown Graph leaves part of it out (documents the read
// collapsed, a v0.1 root only its supersede chain tells — arrange/autoLayout.ts), the Flow is read whole
// first and the cards move once that answers; only the Flow's latest auto-layout moves them, and none does
// when the read fails. Nor does one whose answer comes after `cancelAutoLayout`, after the
// session was disposed, or after a read replaced the Graph it was asked for (a retry, a change elsewhere, the
// re-read of an ignored / failed save, a reset) — the cards stay where they are shown.
import { markRaw, shallowRef } from 'vue'
import { arrangeSelection, type ArrangeKind } from './arrange/arrangeNodes'
import { loadLayoutBasis, needsLayoutBasis, type FlowLayoutBasis } from './arrange/autoLayout'
// validate the directional candidate before one move/history/save operation.
import { checkDirectionalLayout, planDirectionalLayout } from './arrange/directionalLayout'
import type { LayoutDirection } from './arrange/layoutInput'
import type { DraftController } from './edit/draftController'
import { CLIENT_KEY_PREFIX } from './edit/draftModel'
import type { NodeMove, NodePlacement } from './edit/editHistory'
import { pendingKey, writePending } from './edit/pendingDraft'
import type { FlowGraph } from './graph/flowGraph'
import type { FlowGraphSource } from './graph/flowGraphSource'
import { canvasId } from './graph/subflow'
import type { LayoutSaveQueue } from './layoutSaveQueue'
import type { CanvasNodeSize, DesignerCenterState, LayoutNotice } from './centerSessionTypes'
import { flowTabProject } from './flowTabs'

export interface CenterLayoutDeps {
  readonly state: DesignerCenterState
  readonly source: FlowGraphSource
  readonly drafts: Pick<DraftController, 'placed' | 'recordMove'>
  /** The layout save queue of the current project (a new one per project). */
  queue(): LayoutSaveQueue
  readyGraph(flowId: string): FlowGraph | null
  isFlowReadOnly(flowId: string): boolean
  isOpen(projectId: string, flowId: string): boolean
  isDisposed(): boolean
  /** The Graph definition the Flow shows ('draft' | 'revision'), if chosen. */
  graphView(flowId: string): string | undefined
  /** The subflow whose inside the Flow shows (null: the main Canvas). */
  subflowOf(flowId: string): string | null
  /** The mark of the read that last put the Flow's Graph (or its loading / error) on screen. */
  shownRead(flowId: string): number | undefined
}

export type CenterLayout = ReturnType<typeof createCenterLayout>

export function createCenterLayout(deps: CenterLayoutDeps) {
  const { state, source, drafts, readyGraph, isFlowReadOnly, isOpen } = deps
  // Node moves per Flow; a read compares it to tell whether a move happened meanwhile.
  const moveCounts = new Map<string, number>()
  // the latest auto-layout asked per Flow; an earlier one still reading the whole Flow
  // moves nothing.
  const layoutRuns = new Map<string, number>()
  let layoutRunSeq = 0
  // the cards' measured sizes per Flow, as the Canvas reports them (recordNodeSizes).
  const nodeSizes = shallowRef<Readonly<Record<string, Readonly<Record<string, CanvasNodeSize>>>>>({})

  const layoutNoticeRef = shallowRef<LayoutNotice | null>(null)
  let layoutNoticeSeq = 0
  function notifyLayout(notice: Omit<LayoutNotice, 'seq'>) {
    layoutNoticeSeq += 1
    layoutNoticeRef.value = { ...notice, seq: layoutNoticeSeq }
  }

  /**
   * Puts movable Nodes of a ready Graph at new positions and saves them (a Node not movable, unknown or
   * already there stays). the one path of every move — a drop, alignment / distribution,
   * auto-layout, and an undone / redone move. The draft keeps the same positions. The moves made.
   */
  function placeNodes(flowId: string, placements: readonly NodePlacement[]): NodeMove[] {
    const load = state.graphs[flowId]
    if (load?.status !== 'ready' || isFlowReadOnly(flowId)) return []
    const at = new Map(placements.filter((p) => Number.isFinite(p.x) && Number.isFinite(p.y)).map((p) => [p.nodeId, p] as const))
    const moves: NodeMove[] = []
    const nodes = load.graph.nodes.map((node) => {
      const to = at.get(node.id)
      if (!to || node.movable !== true || (node.x === to.x && node.y === to.y)) return node
      moves.push({ nodeId: node.id, from: { x: node.x, y: node.y }, to: { x: to.x, y: to.y } })
      return { ...node, x: to.x, y: to.y, positionSource: 'saved' }
    })
    if (moves.length === 0) return moves
    state.graphs[flowId] = { status: 'ready', graph: markRaw({ ...load.graph, nodes }) }
    const projectId = flowTabProject(state, flowId)
    if (projectId) writePending(pendingKey(projectId, canvasId(flowId, deps.subflowOf(flowId)), 'canvas'), { ...load.graph, nodes })
    moveCounts.set(flowId, (moveCounts.get(flowId) ?? 0) + 1)
    for (const { nodeId, to } of moves) {
      // A node created here is stored with its position once its draft save answers its key.
      if (source.saveLayout && !nodeId.startsWith(CLIENT_KEY_PREFIX)) deps.queue().queuePosition(flowId, nodeId, to.x, to.y)
    }
    drafts.placed(flowId, moves.map(({ nodeId, to }) => ({ nodeId, ...to })))
    return moves
  }

  /** one action's moves — placed, and one entry of the Flow's undo / redo. */
  function moveNodes(flowId: string, placements: readonly NodePlacement[]): boolean {
    const moves = placeNodes(flowId, placements)
    if (moves.length > 0) drafts.recordMove(flowId, moves)
    return moves.length > 0
  }

  function arrangeNodes(flowId: string, kind: ArrangeKind): boolean {
    const graph = readyGraph(flowId)
    const view = state.views[flowId]
    return !!graph && !!view && moveNodes(flowId, arrangeSelection(graph.nodes, view.selectedNodeIds, kind))
  }

  /**
   * the plan, its check and — accepted — one move of every card. `sizes`: the
   * measured sizes when the command was given. A refusal moves nothing and is told once.
   */
  function layOut(flowId: string, direction: LayoutDirection, sizes: Readonly<Record<string, CanvasNodeSize>>, basis?: FlowLayoutBasis): boolean {
    const graph = readyGraph(flowId)
    if (!graph) return false
    const plan = planDirectionalLayout(graph, basis, direction, (nodeId) => sizes[nodeId])
    if (plan.candidate.length === 0) return false
    const refusal = checkDirectionalLayout(plan)
    if (refusal !== null) {
      console.warn(`[designer] auto layout refused: ${refusal}`)
      notifyLayout({ kind: 'invalid', reason: refusal, flowId, flowName: null })
      return false
    }
    if (plan.remainingPierces > 0) console.info(`[designer] auto layout kept ${plan.remainingPierces} unavoidable edge crossing(s)`)
    return moveNodes(flowId, plan.candidate)
  }

  function autoLayout(flowId: string, direction: LayoutDirection): boolean | Promise<boolean> {
    const graph = readyGraph(flowId)
    const projectId = flowTabProject(state, flowId)
    if (deps.isDisposed() || !graph || projectId === null) return false
    layoutRunSeq += 1
    const run = layoutRunSeq
    layoutRuns.set(flowId, run)
    // The sizes of the moment the command is given.
    const sizes = nodeSizes.value[flowId] ?? {}
    if (!needsLayoutBasis(graph) || !source.loadLayoutGraph) return layOut(flowId, direction, sizes)
    const view = deps.graphView(flowId)
    const subflow = deps.subflowOf(flowId)
    const shownAt = deps.shownRead(flowId)
    const readDocument = source.readDocumentLink
      ? (docId: string) => source.readDocumentLink!(projectId, docId)
      : undefined
    // The answer belongs to the Graph shown when it was asked: not cancelled, the session alive, the tab open,
    // and no read put another Graph (or its loading) on screen meanwhile.
    const current = () =>
      !deps.isDisposed() && layoutRuns.get(flowId) === run && deps.shownRead(flowId) === shownAt && isOpen(projectId, flowId)
    const loadWhole = () => (subflow
      ? source.loadLayoutGraph!(projectId, flowId, view, subflow)
      : source.loadLayoutGraph!(projectId, flowId, view))
    return loadLayoutBasis(loadWhole, readDocument).then(
      (basis) => current() && layOut(flowId, direction, sizes, basis),
      () => false,
    )
  }

  function cancelAutoLayout() {
    layoutRuns.clear()
  }

  function recordNodeSizes(flowId: string, sizes: Readonly<Record<string, CanvasNodeSize>>) {
    if (!state.views[flowId]) return
    nodeSizes.value = { ...nodeSizes.value, [flowId]: { ...sizes } }
  }

  return {
    nodeSizes,
    layoutNotice: layoutNoticeRef,
    moveCount: (flowId: string) => moveCounts.get(flowId) ?? 0,
    placeNodes,
    moveNodes,
    arrangeNodes,
    autoLayout,
    cancelAutoLayout,
    recordNodeSizes,
    forget(flowId: string) {
      moveCounts.delete(flowId)
      layoutRuns.delete(flowId)
      if (nodeSizes.value[flowId]) nodeSizes.value = Object.fromEntries(Object.entries(nodeSizes.value).filter(([id]) => id !== flowId))
    },
    clear() {
      nodeSizes.value = {}
      moveCounts.clear()
      layoutRuns.clear()
    },
  }
}
