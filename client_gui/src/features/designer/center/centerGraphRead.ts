// The Center session's Graph reads. A Graph read that arrives after its tab closed, the project changed or a newer
// read of the same Flow started is dropped. A read that comes back while a save of the Flow is waiting or running, or
// after a Node of the Flow was moved here since the read went out, may predate those moves: it does not replace a shown
// Graph, and the Flow is read again once its saves settle.
import { markRaw } from 'vue'
import type { DraftController } from './edit/draftController'
import { editableRevision } from './edit/draftModel'
import { pendingKey, readPending, writePending } from './edit/pendingDraft'
import type { FlowGraph, FlowGraphTitleState } from './graph/flowGraph'
import type { FlowGraphSource } from './graph/flowGraphSource'
import { takeTitleStates } from './graph/nodeTitle'
import { canvasId, loadCanvasGraph } from './graph/subflow'
import type { LayoutSaveQueue } from './layoutSaveQueue'
import type { DesignerCenterState, FlowGraphLoad } from './centerSessionTypes'
import { flowTabProject } from './flowTabs'

/** The `httpStatus` / `network` of a failed read's error (the features/project loaders' `status` / `network`). */
function readFailure(error: unknown): { httpStatus?: number; network?: true } {
  const mark = error as { status?: unknown; network?: unknown } | null
  return {
    ...(typeof mark?.status === 'number' ? { httpStatus: mark.status } : {}),
    ...(mark?.network === true ? { network: true as const } : {}),
  }
}

export interface CenterGraphReadDeps {
  readonly state: DesignerCenterState
  readonly source: FlowGraphSource
  /** S3: the Graph definition a Graph Flow shows ('draft' | 'revision'), if chosen (by the read itself, never by a button). */
  readonly graphViews: Map<string, string>
  readonly drafts: Pick<DraftController, 'graphLoaded'>
  queue(): LayoutSaveQueue
  refreshArchive(flowId: string): void
  moveCount(flowId: string): number
  holdMark(): number
  takeHolds(flowId: string, read: Readonly<Record<string, boolean>> | undefined, writesAtSend: number,
            discards?: Readonly<Record<string, boolean>>): void
  titlesOf(flowId: string): Map<string, FlowGraphTitleState>
  savesBusy(flowId: string): boolean
  readWhenSaved(flowId: string): void
  readRun(flowId: string): void
  keepShownSelection(flowId: string, graph: FlowGraph): void
  /** The subflow whose inside the Flow shows (null: the main Canvas). */
  subflowOf(flowId: string): string | null
  /** The open inner Canvas was read. */
  canvasRead(flowId: string, graph: FlowGraph): void
  /** The server no longer has the open subflow. */
  subflowGone(flowId: string): void
  forgetSignals(flowId: string): void
  markStale(flowId: string): void
}

export type CenterGraphReads = ReturnType<typeof createCenterGraphReads>

export function createCenterGraphReads(deps: CenterGraphReadDeps) {
  const { state, source, graphViews, drafts } = deps
  // Latest read token per Flow id; a result whose token is no longer the latest is dropped.
  // Cleared on close and on project change, so their late results are dropped too.
  const pendingReads = new Map<string, number>()
  let readSeq = 0
  // a new mark per Flow each time a read puts a Graph on screen (or its loading /
  // error); a auto-layout whose input was read for an earlier one moves nothing.
  const shownReads = new Map<string, number>()
  let shownReadSeq = 0
  function setShownLoad(flowId: string, load: FlowGraphLoad) {
    shownReadSeq += 1
    shownReads.set(flowId, shownReadSeq)
    state.graphs[flowId] = load
  }

  // `background`: a refresh — a ready Graph stays on screen until the new one arrives, and a
  // failed refresh keeps it (the next change report or retry reads again).
  function readGraph(flowId: string, background = false) {
    const projectId = flowTabProject(state, flowId)
    if (projectId === null) return
    readSeq += 1
    const token = readSeq
    pendingReads.set(flowId, token)
    deps.refreshArchive(flowId)
    const keepShown = background && state.graphs[flowId]?.status === 'ready'
    if (!keepShown) setShownLoad(flowId, { status: 'loading' })
    const isCurrent = () => pendingReads.get(flowId) === token && flowTabProject(state, flowId) === projectId
    const movesAtStart = deps.moveCount(flowId)
    const holdWritesAtSend = deps.holdMark()
    const view = graphViews.get(flowId)
    // Opening another Canvas starts a newer read, so an answer of this one is always for the Canvas shown.
    const subflow = deps.subflowOf(flowId)
    const copyKey = pendingKey(projectId, canvasId(flowId, subflow), 'canvas')

    let request: Promise<FlowGraph>
    try {
      request = loadCanvasGraph(source, projectId, flowId, view, subflow)
    } catch (error) {
      request = Promise.reject(error)
    }
    request.then(
      (graph) => {
        if (!isCurrent()) return
        pendingReads.delete(flowId)
        // the inside came from the stored draft (loadCanvasGraph): the Flow shows the draft from now on.
        if (subflow !== null && graph.ownership === 'graph' && graph.viewMode === 'draft') graphViews.set(flowId, 'draft')
        // the read may predate a move made here or a save still waiting or
        // running — keep the shown Graph (with its local moves) and read again once the saves
        // settle. A Graph still loading (a reopened tab) shows this one meanwhile.
        const outdated = deps.savesBusy(flowId) || deps.moveCount(flowId) !== movesAtStart
        if (outdated && state.graphs[flowId]?.status === 'ready') {
          deps.readWhenSaved(flowId)
          return
        }
        // a Graph Flow with a stored draft shows the draft — read it instead.
        if (graph.ownership === 'graph' && graph.viewMode === 'revision' && graph.draft && !graph.draft.editable) {
          graphViews.set(flowId, 'draft')
          readGraph(flowId, true)
          return
        }
        // a card keeps a newer title this tab already shows (a save answered after the read went).
        const pendingPositions = deps.queue().positions(flowId)
        graph = { ...graph, nodes: graph.nodes.map(node => {
          const position = pendingPositions.get(node.id)
          return position ? { ...node, ...position, positionSource: 'saved' as const } : node
        }) }
        const shown = takeTitleStates(source.saveDraft ? editableRevision(graph) ?? graph : graph, deps.titlesOf(flowId))
        writePending(copyKey, shown)
        deps.canvasRead(flowId, shown)
        setShownLoad(flowId, { status: 'ready', graph: markRaw(shown) })
        deps.takeHolds(flowId, graph.holds, holdWritesAtSend, graph.discards)
        drafts.graphLoaded(flowId, shown)
        // the run goes with the Graph it moves (a run event reads both again).
        deps.readRun(flowId)
        // A retried Graph keeps the selection only when the selected Node still exists.
        const view = state.views[flowId]
        // the user's saved Viewport, unless this tab already has one.
        if (view && view.viewport === null && graph.viewport) {
          view.viewport = { x: graph.viewport.x, y: graph.viewport.y, zoom: graph.viewport.zoom }
        }
        deps.keepShownSelection(flowId, graph)
        if (outdated) deps.readWhenSaved(flowId)
      },
      (error: unknown) => {
        if (!isCurrent()) return
        pendingReads.delete(flowId)
        deps.forgetSignals(flowId)
        // the draft is gone meanwhile (run / removed elsewhere) — the server's default.
        if (view === 'draft') {
          graphViews.delete(flowId)
          readGraph(flowId, background)
          return
        }
        const failure = readFailure(error)
        if (subflow !== null && failure.httpStatus === 404) {
          deps.subflowGone(flowId)
          return
        }
        if (keepShown && state.graphs[flowId]?.status === 'ready') return
        const cached = failure.network || (failure.httpStatus !== undefined && failure.httpStatus >= 500)
          ? readPending<FlowGraph>(copyKey) : null
        if (cached?.flowId === flowId && Array.isArray(cached.nodes) && Array.isArray(cached.edges)) {
          const positions = deps.queue().positions(flowId)
          const shown = { ...cached, nodes: cached.nodes.map(node => ({ ...node, ...(positions.get(node.id) ?? {}) })) }
          setShownLoad(flowId, { status: 'ready', graph: markRaw(shown) })
          drafts.graphLoaded(flowId, shown)
          deps.markStale(flowId)
          return
        }
        setShownLoad(flowId, { status: 'error', message: error instanceof Error ? error.message : '', ...failure })
      },
    )
  }

  return {
    readGraph,
    /** A Graph read of the Flow is under way. */
    isReading: (flowId: string) => pendingReads.has(flowId),
    shownRead: (flowId: string) => shownReads.get(flowId),
    forget(flowId: string) {
      pendingReads.delete(flowId)
      shownReads.delete(flowId)
    },
    clear() {
      pendingReads.clear()
      shownReads.clear()
    },
  }
}
