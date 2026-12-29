// Designer Center session: the single owner of the
// Center state — open tabs and their order, the active Flow, and per Flow the Graph read
// state, Viewport and Selection. Not a Pinia store (features/designer owns no store): the
// DesignerShell instance creates one session and it lives and dies with that Shell.
//
// Outside code sees the state read-only and changes it only through the actions below. The
// tab rules are the pure functions of flowTabs.ts; Graphs come from a FlowGraphSource
// (fixture by default). A Graph read that arrives after its tab closed, the project changed or
// a newer read of the same Flow started is dropped.
//
// S2: a Graph carrying a saved Viewport restores it; a dragged movable Node
// and a user-committed Viewport are batched (layoutSaveQueue.ts) and stored through the
// source's saveLayout. A save the source answers with ignored Nodes, or a failed save, reads the
// Graph again so the screen shows what is actually stored (P0008 S2-2). One save per Flow is
// on the wire at a time (layoutSaveQueue.ts), so a slow earlier save cannot overwrite a later one.
// A Graph changed elsewhere (another tab, device or user — the source's watchChanges, P0008 §8.3)
// is read again in the background, keeping the shown Graph until the new one arrives.
// Every such re-read (ignored / failed save, change elsewhere) waits until this tab has no save of
// the Flow waiting or running. A read that comes back while a save of the Flow is waiting or
// running, or after a Node of the Flow was moved here since the read went out, may predate those
// moves: it does not replace a shown Graph, and the Flow is read again once its saves settle.
//
// S3+S4: a shown Graph that is an editable draft is edited through the draft
// controller (edit/draftController.ts) — Palette drop, connect, remove, undo, validate, confirm.
// Draft saves count as saves of the Flow for the re-read rule above. A node created here keeps a
// `tmp_` key until its draft save answers the stored key; only then is its position saved — also
// when the tab was closed (or the project changed) while that save ran: the controller keeps the
// position shown at close and it is saved for the project the save belongs to. A tab of the Flow
// opened again meanwhile reads the Flow once the save and the position save settled.
//
// `activeSelection` gives the bottom Inspector the
// selected Node together with its Flow's Graph and the project; `refreshFlow` reads a Flow again
// quietly (as a change elsewhere does) after a change that sends no event.
//
// no Edit / Finish editing — which definition a Graph Flow shows is
// picked here. A stored draft (edits not run yet) is shown; with none, the latest revision (the
// run view) is shown editable as is (draftModel `editableRevision`) and its first edit saves a new
// draft from it. Run confirms the draft as the next revision and the Flow shows its run again.
// Revisions and runs are never changed by editing (the server keeps them apart from the draft).
//
// the top band's Next Step / Run All / Stop run the Flow on the server
// (run/flowRunControl.ts). Each open Flow keeps its run state next to its Graph; the run is read with
// every Graph read (a run event reads the Canvas again, flowCanvasEvents), so the buttons, the run dot and
// the cards' colour dots show the server's run.
//
// the Toolbar's [선택] mode (`selectMode`, one for the
// Shell) lets a Flow's Selection hold several Nodes — the Canvas reports them (`selectNodes`) and
// Select all (`selectAll`) takes every Node of the Flow and turns the mode on. Turning it off only drops
// such multi-Node Selections; nothing else (Graph, draft, saved layout) changes. A Selection keeps its
// Nodes across a `tmp_` key rename and loses the ones a re-read, an edit or its undo / redo took away.
//
// A Flow with subflow cards has more than one Canvas (centerCanvases.ts). The Graph, view, edits and moves kept here
// are those of the one shown; every read and save names it.
import { cardNodeRun } from './graph/cardStateView'
import { canvasId, loadCanvasGraph, parseCanvasId, shownSubflows, subflowCard, subflowRole } from './graph/subflow'
import { computed, markRaw, reactive, readonly, shallowRef } from 'vue'
import type { FlowRef } from '@/features/project'
import {
  createCanvasViewState,
  sameCanvasSize,
  sameViewport,
  setViewSelection,
  type CanvasSize,
  type CanvasViewport,
} from './canvasView'
import {
  EMPTY_FLOW_TABS,
  activateFlowTab,
  closeFlowTab,
  findFlowTab,
  flowTabProject,
  moveFlowTab,
  openFlowTab,
  renameOpenFlowTab,
  type FlowTabsState,
} from './flowTabs'
import type { ArrangeKind } from './arrange/arrangeNodes'
import type { LayoutRefusal } from './arrange/directionalLayout'
import type { LayoutDirection } from './arrange/layoutInput'
import type { ConnectionCheck } from './edit/connectionRules'
import { createDraftController } from './edit/draftController'
import type { CanvasNodeSpec } from './edit/draftModel'
import type { NodePlacement } from './edit/editHistory'
import { fixtureFlowGraphSource } from './graph/fixtureFlowGraphSource'
import { isEdgeProgressed } from './graph/edgeProgress'
import type { FlowGraph, FlowGraphNode } from './graph/flowGraph'
import type { FlowLayoutChange, FlowRunInfo } from './graph/flowGraphSource'
import { nodeTitleEdit, type NodeTitleSaveOutcome } from './graph/nodeTitle'
import { pendingKey, writePending } from './edit/pendingDraft'
import { createLayoutSaveQueue, type LayoutSaveQueue } from './layoutSaveQueue'
import {
  createFlowRunControl,
  type FlowRunFailure,
  type FlowRunMode,
  type FlowRunState,
  type FlowTimeMachineOutcome,
} from './run/flowRunControl'
import { runV01Flow } from './run/v01RunControl'
import type { FlowCardMenuItem, FlowCardMenuKey } from './run/flowCardMenu'
import { NO_RUN_MARKS, discardDeleteLock, flowRunMarks, isEdgeProtected, isRunLocked, type FlowEditLock, type FlowRunMarks } from './run/flowRunLock'
import type {
  CenterFlowOpenRequest,
  CanvasViewOperation,
  CanvasViewRequest,
  DesignerCenterSession,
  DesignerCenterSessionOptions,
  DesignerCenterState,
  FlowGraphLoad,
  FlowRunStatus,
} from './centerSessionTypes'
import { continueLineChoice, withLines } from './canvas/lineBands'
import { joinAmbiguous, shownLinks } from './edit/cardRemoval'
import { KNOWN_NO_RUN, resolveRunStatus } from './centerRunStatus'
import { createCenterArchive } from './centerArchive'
import { createPairedSignals } from './centerPairedSignals'
import { createCenterCanvases } from './centerCanvases'
import { createCenterCards } from './centerCardMenu'
import { createCenterCardEdit } from './centerCardEdit'
import { createCenterLayout } from './centerLayout'
import { createCenterGraphReads } from './centerGraphRead'
import { createCenterSubflowEdit } from './centerSubflowEdit'
import { createCenterTitles } from './centerTitles'

export type {
  ArrangeKind,
  CanvasNodeSpec,
  FlowCardMenuItem,
  FlowCardMenuKey,
  FlowEditLock,
  FlowRunFailure,
  FlowRunMarks,
  FlowRunMode,
  FlowRunState,
  FlowTimeMachineOutcome,
  LayoutDirection,
  LayoutRefusal,
  NodePlacement,
  NodeTitleSaveOutcome,
}
export type {
  CanvasNodeSize,
  CanvasViewOperation,
  CanvasViewRequest,
  CenterFlowOpenRequest,
  DesignerCenterSession,
  DesignerCenterSessionOptions,
  DesignerCenterState,
  FlowGraphLoad,
  FlowRunStatus,
  FlowTimeMachineDialog,
  FlowCardDiscardDialog,
  LayoutNotice,
  CardEditTally,
  SubflowDialog,
  MultiCardSettingsDialog,
  MultiCardSettingsField,
  MultiCardSettingsValues,
} from './centerSessionTypes'

export function createDesignerCenterSession(options: DesignerCenterSessionOptions = {}): DesignerCenterSession {
  const source = options.source ?? fixtureFlowGraphSource

  const state = reactive<DesignerCenterState>({
    projectId: null,
    tabs: EMPTY_FLOW_TABS.tabs,
    activeFlowId: null,
    graphs: {},
    views: {},
    canvases: {},
    edits: {},
    runs: {},
    holds: {},
    timeMachine: null,
    discards: {},
    cardDiscard: null,
    cardEditTally: null,
    multiSettings: null,
    subflowDialog: null,
  })

  const archive = createCenterArchive({
    // Read live and called through `options`, as before the split: `this` stays the options object.
    get readArchive() {
      return options.readArchive === undefined ? undefined : (flowId: string) => options.readArchive!(flowId)
    },
    projectId: (flowId) => projectOf(flowId),
    isDisposed: () => disposed,
    isOpen: (projectId, flowId) => isOpen(projectId, flowId),
  })
  const { isFlowReadOnly, isFlowShownReadOnly, isFlowArchived, setFlowArchived } = archive

  const tabsState = (): FlowTabsState => ({ tabs: state.tabs, activeFlowId: state.activeFlowId })

  // Flows to read again once this tab's saves of the Flow have settled.
  const staleFlows = new Set<string>()
  // S3: the Graph definition a Graph Flow shows ('draft' | 'revision'), if chosen
  // (chosen by readGraph itself, never by a button).
  const graphViews = new Map<string, string>()
  const paired = createPairedSignals()
  // change subscriptions per project of the open tabs.
  const watches = new Map<string, () => void>()
  let disposed = false
  // the project shown while no tab is active (setProject).
  let idleProjectId: string | null = null

  const projectOf = (flowId: string): string | null => flowTabProject(tabsState(), flowId)

  const isOpen = (projectId: string, flowId: string) => projectOf(flowId) === projectId

  // Bound to the project it was created for, so a save still waiting when the project changes
  // goes out (and re-reads) for that project, not the new one.
  function sendLayout(projectId: string | null, savedCanvas: string, change: FlowLayoutChange): Promise<unknown> | undefined {
    const { flowId, subflowKey } = parseCanvasId(savedCanvas)
    if (projectId === null || !source.saveLayout || isFlowReadOnly(flowId)) return undefined
    // Not at once: a newer batch of the Flow may be waiting or about to go out. The queue's idle
    // report (createQueue) reads once nothing of the Flow is waiting or running.
    let request: Promise<{ ignoredNodeIds: readonly string[] }>
    try {
      request = subflowKey ? source.saveLayout(projectId, flowId, change, subflowKey) : source.saveLayout(projectId, flowId, change)
    } catch (error) {
      request = Promise.reject(error)
    }
    // A subflow removed meanwhile has no layout to keep.
    const goneToo = (error: unknown) => {
      if (subflowKey === null || (error as { status?: unknown } | null)?.status !== 404) throw error
    }
    return request.then(async (result) => {
      if (result.ignoredNodeIds.length === 0) return
      if (drafts.busy(flowId)) throw new Error('Layout not stored yet')
      // Removed cards have no position to save. Check the current draft before retiring their batch.
      let latest = await loadCanvasGraph(source, projectId, flowId, undefined, subflowKey)
      if (latest.draft && !latest.draft.editable) latest = await loadCanvasGraph(source, projectId, flowId, 'draft', subflowKey)
      if (latest.nodes.some(node => result.ignoredNodeIds.includes(node.id))) throw new Error('Layout not stored yet')
      staleFlows.add(flowId)
    }).catch(goneToo)
  }

  function createQueue(projectId: string | null) {
    const storageKey = projectId ? pendingKey(projectId, '', 'layout') : undefined
    return createLayoutSaveQueue(
      (savedCanvas, change) => {
        if (projectId && pendingKey(projectId, '', 'layout') !== storageKey) throw new Error('Session changed')
        return sendLayout(projectId, savedCanvas, change)
      },
      options.layoutSaveDelayMs,
      (savedCanvas) => {
        const { flowId } = parseCanvasId(savedCanvas)
        if (projectId !== null && !savesBusy(flowId) && staleFlows.delete(flowId) && isOpen(projectId, flowId)) {
          reads.readGraph(flowId, true)
        }
      },
      storageKey,
    )
  }

  // one layout save queue per project; a Flow's calls go to the queue of its tab's project.
  const layoutQueues = new Map<string, LayoutSaveQueue>()

  function queueFor(projectId: string): LayoutSaveQueue {
    let queue = layoutQueues.get(projectId)
    if (!queue) {
      queue = createQueue(projectId)
      layoutQueues.set(projectId, queue)
    }
    return queue
  }

  // By Flow id: a change is queued for the Canvas the Flow shows; a flush and the busy check take all its Canvases.
  const shownCanvas = (flowId: string) => canvasId(flowId, canvases.subflowOf(flowId))
  const canvasesWaiting = (queue: LayoutSaveQueue, flowId: string) => queue.waiting().filter((id) => parseCanvasId(id).flowId === flowId)
  const layoutQueue: LayoutSaveQueue = {
    queuePosition: (flowId, nodeId, x, y) => {
      const projectId = projectOf(flowId)
      if (projectId !== null) queueFor(projectId).queuePosition(shownCanvas(flowId), nodeId, x, y)
    },
    queueViewport: (flowId, viewport) => {
      const projectId = projectOf(flowId)
      if (projectId !== null) queueFor(projectId).queueViewport(shownCanvas(flowId), viewport)
    },
    flush: (flowId) => { for (const queue of layoutQueues.values()) for (const id of canvasesWaiting(queue, flowId)) queue.flush(id) },
    flushAll: () => { for (const queue of layoutQueues.values()) queue.flushAll() },
    busy: (flowId) => [...layoutQueues.values()].some((queue) => canvasesWaiting(queue, flowId).length > 0),
    waiting: () => [...layoutQueues.values()].flatMap((queue) => queue.waiting()),
    positions: (flowId) => {
      const projectId = projectOf(flowId)
      return (projectId !== null ? layoutQueues.get(projectId)?.positions(shownCanvas(flowId)) : undefined) ?? new Map()
    },
    dispose: () => {
      for (const queue of layoutQueues.values()) queue.dispose()
      layoutQueues.clear()
    },
  }

  const savesBusy = (flowId: string) => layoutQueue.busy(flowId) || drafts.busy(flowId)

  function readWhenSaved(flowId: string) {
    if (savesBusy(flowId)) staleFlows.add(flowId)
    else reads.readGraph(flowId, true)
  }

  // the latest line refresh per Flow (refreshLines); an answer whose token is no longer the latest is dropped.
  const lineReads = new Map<string, number>()
  let lineReadSeq = 0
  function nextLineRead(flowId: string): number {
    lineReadSeq += 1
    lineReads.set(flowId, lineReadSeq)
    return lineReadSeq
  }

  function readyGraph(flowId: string): FlowGraph | null {
    const load = state.graphs[flowId]
    return load?.status === 'ready' ? load.graph : null
  }


  /**
   * a stored draft save may have changed the lines (a branch drawn, an arrow moved): the Canvas is read again in
   * the background and only its lines are taken onto the shown Graph (withLines) — the draft editor, its undo / redo and
   * the cards stay as they are. Only for a source that reads lines; skipped while another save of the Flow waits (its
   * own refresh follows).
   *
   * Only the latest refresh of the Flow counts: an answer of an earlier one (two saves in a row whose reads come back
   * out of order), one that went out before a line change made here (continueLine) or before a Graph read put a newer
   * Graph on screen is dropped, so older lines and mainlines never cover the latest Graph.
   */
  function refreshLines(flowId: string) {
    const projectId = projectOf(flowId)
    if (projectId === null || readyGraph(flowId)?.lines === undefined) return
    const token = nextLineRead(flowId)
    const shownAtStart = reads.shownRead(flowId)
    const view = graphViews.get(flowId)
    let request: Promise<FlowGraph>
    try {
      request = loadCanvasGraph(source, projectId, flowId, view, canvases.subflowOf(flowId))
    } catch (error) {
      request = Promise.reject(error)
    }
    request.then((read) => {
      if (lineReads.get(flowId) !== token) return
      lineReads.delete(flowId)
      const graph = readyGraph(flowId)
      if (disposed || projectOf(flowId) !== projectId || !graph || drafts.busy(flowId)) return
      if (reads.shownRead(flowId) !== shownAtStart) return
      state.graphs[flowId] = { status: 'ready', graph: markRaw({ ...withLines(graph, read), ...(read.outline ? { outline: read.outline } : {}) }) }
    }, () => {
      if (lineReads.get(flowId) === token) lineReads.delete(flowId)
    })
  }

  /** a refusal's code and words (a FlowGraphApiError / FlowRunError), for the draft notice. */
  const refusalOf = (error: unknown): { code: string | null; message: string | null } => {
    const value = error as { code?: unknown; message?: unknown } | null
    return {
      code: value && typeof value.code === 'string' && value.code ? value.code : null,
      message: value && typeof value.message === 'string' && value.message ? value.message : null,
    }
  }

  /** tells a refusal of a line change on the Flow's draft notice (the same place a refused save is told). */
  function tellLineRefusal(flowId: string, error: unknown, fallback: string) {
    const { code, message } = refusalOf(error)
    const notice = { kind: 'error' as const, code: code ?? fallback, ...(message ? { message } : {}) }
    const edit = state.edits[flowId]
    if (edit) edit.notice = notice
    else state.edits[flowId] = { status: 'idle', errorCode: null, canUndo: false, canRedo: false, action: null, check: null, notice }
  }

  /**
   * "continue the original line" on a branch arrow. The server numbers the lines not pinned
   * yet again; the Flow is read again at once (after its saves) so the bands are drawn anew.
   */
  async function continueLine(flowId: string, edgeId: string): Promise<boolean> {
    const projectId = projectOf(flowId)
    const graph = readyGraph(flowId)
    const choice = graph ? continueLineChoice(graph, edgeId) : null
    if (!source.setLineMainline || projectId === null || !choice || choice.current || choice.unsaved) return false
    if (runMarks(flowId).lock !== null || isFlowReadOnly(flowId)) return false
    try {
      await source.setLineMainline(projectId, flowId, choice.source, choice.target)
    } catch (error) {
      if (!disposed && projectOf(flowId) === projectId) tellLineRefusal(flowId, error, 'graph_line_mainline_failed')
      return false
    }
    // A line refresh that went out before the change answers with the lines before it: dropped.
    nextLineRead(flowId)
    if (!disposed && isOpen(projectId, flowId)) readWhenSaved(flowId)
    return true
  }

  const drafts = createDraftController({
    source,
    canWrite: (flowId) => !isFlowReadOnly(flowId),
    held: (flowId) => subflowEdit.busy(flowId),
    stepSubflow: (flowId, step, from) => subflowEdit.step(flowId, step, from),
    nodeProtected: (flowId, nodeId) => runMarks(flowId).protectedNodeIds.has(nodeId),
    projectId: (flowId) => projectOf(flowId),
    graph: readyGraph,
    refreshLines: (flowId) => refreshLines(flowId),
    setGraph: (flowId, graph) => {
      if (!state.graphs[flowId]) return
      state.graphs[flowId] = { status: 'ready', graph: markRaw(graph) }
      const projectId = projectOf(flowId)
      if (projectId) writePending(pendingKey(projectId, shownCanvas(flowId), 'canvas'), graph)
      // An edit, its undo or its redo may take selected Nodes away.
      keepShownSelection(flowId, graph)
    },
    renameSelection: (flowId, keyMap) => {
      const view = state.views[flowId]
      if (view) setViewSelection(view, view.selectedNodeIds.map((id) => keyMap[id] ?? id))
      // pasted cards take their copied settings once stored.
      cardEdit.keysAnswered(flowId, keyMap)
      canvases.keysAnswered(flowId, keyMap)
    },
    subflowOf: (flowId) => canvases.subflowOf(flowId),
    stoppedKeys: (projectId, flowId, keyMap) => {
      if (disposed || projectOf(flowId) !== projectId) return
      cardEdit.keysAnswered(flowId, keyMap)
      canvases.keysAnswered(flowId, keyMap)
    },
    queuePosition: (flowId, nodeId, x, y) => {
      if (source.saveLayout) layoutQueue.queuePosition(flowId, nodeId, x, y)
    },
    placeNodes: (flowId, placements) => layout.placeNodes(flowId, placements).length > 0,
    keepPositions: (projectId, flowId, positions, subflow) => {
      if (!source.saveLayout) return
      const savedCanvas = canvasId(flowId, subflow)
      if (projectOf(flowId) !== projectId) {
        sendLayout(projectId, savedCanvas, { positions: [...positions], viewport: null })
        return
      }
      for (const p of positions) queueFor(projectId).queuePosition(savedCanvas, p.nodeId, p.x, p.y)
      layoutQueue.flush(flowId)
      // The Flow opened again meanwhile may show the node without this position.
      if (!disposed && isOpen(projectId, flowId)) readWhenSaved(flowId)
    },
    reread: (flowId) => {
      if (projectOf(flowId) !== null) readWhenSaved(flowId)
    },
    settled: (flowId) => {
      if (projectOf(flowId) !== null && !savesBusy(flowId) && staleFlows.delete(flowId)) {
        reads.readGraph(flowId, true)
      }
    },
    setView: (flowId, view) => {
      if (view === null) graphViews.delete(flowId)
      else graphViews.set(flowId, view)
    },
    readDrop: options.readDrop,
    cardDiscarded: (flowId, nodeId) => cards.cardDiscarded(flowId, nodeId),
    delayMs: options.draftSaveDelayMs,
  }, state.edits)

  // the v0.1 Flows whose menu command is going (run/v01RunControl.ts).
  const v01Running = new Set<string>()

  const runControl = createFlowRunControl({
    source,
    flowLabel: (flowId) => state.tabs.find(tab => tab.flowId === flowId)?.name ?? null,
    projectId: (flowId) => projectOf(flowId),
    isOpen,
    beforePrepare: options.beforeRunPrepare,
    canProceed: (flowId) => !disposed && (options.runSetupCurrent?.() ?? true) && whenKnown(flowId, run => !isRunLocked(run)),
    settle: (flowId) => archive.settleRunGates(flowId),
    prepare: (flowId) => prepareRunTold(flowId),
    hasDraftToConfirm: willConfirmDraft,
    saveDraftBeforeCheck: (flowId) => drafts.saveBeforeRunCheck(flowId),
    refresh: (flowId) => refreshFlow(flowId),
  }, state.runs)

  // the run status the lock and the run commands follow (centerRunStatus.ts).
  function runStatus(flowId: string): FlowRunStatus {
    return resolveRunStatus(runControl.available, state.runs[flowId], readyGraph(flowId))
  }

  // the run's marks of a Flow's shown Graph (run/flowRunLock.ts); the lock stays
  // whatever the Graph's load (no ready Graph: the lock alone).
  function marksWith(flowId: string, archived: boolean): FlowRunMarks {
    const { run, known, gateSource } = runStatus(flowId)
    const marks = flowRunMarks(readyGraph(flowId), run, known, gateSource)
    return archived ? { ...marks, lock: 'archived' } : marks
  }

  function runMarks(flowId: string): FlowRunMarks {
    return marksWith(flowId, isFlowReadOnly(flowId))
  }

  // What the buttons show: the archive lock as last answered (centerArchive's shown state); a write still asks runMarks.
  function shownMarks(flowId: string): FlowRunMarks {
    return marksWith(flowId, isFlowShownReadOnly(flowId))
  }

  /** a run command goes only on a confirmed status (the phase's own buttons). */
  function whenKnown(flowId: string, go: (run: FlowRunInfo | null) => boolean, readOnly = isFlowReadOnly): boolean {
    const status = runStatus(flowId)
    return !readOnly(flowId) && status.known && go(status.run)
  }

  // Pause / Resume / Stop shown on while the archive state is read again: they wait for that answer, as a write does.
  async function afterArchive(flowId: string, go: (run: FlowRunInfo | null) => boolean, command: () => Promise<boolean>): Promise<boolean> {
    if (isFlowReadOnly(flowId) && !(await archive.whenFlowWritable(flowId))) return false
    return whenKnown(flowId, go) ? command() : false
  }

  const editLock = (flowId: string): FlowEditLock => runMarks(flowId).lock

  const removeNode = (flowId: string, nodeId: string): boolean => {
    // A subflow goes as a whole, with the cards inside; its start and end stay as long as it does.
    const role = subflowRole(readyGraph(flowId)?.nodes.find((node) => node.id === nodeId))
    if (role !== null) return role === 'card' && subflowEdit.askRemove(flowId, nodeId)
    const marks = runMarks(flowId)
    const { run, gateSource } = runStatus(flowId)
    // a discarded card is deleted while the run is running / paused too
    const lock = cards.cardDiscarded(flowId, nodeId) ? discardDeleteLock(marks.lock, readyGraph(flowId), run, gateSource) : marks.lock
    if (lock !== null || marks.protectedNodeIds.has(nodeId)) return false
    if (!cards.cardDiscarded(flowId, nodeId)) return drafts.removeNode(flowId, nodeId)
    // its neighbours are joined in its place; several on both sides: the person tidies the arrows first
    if (drafts.removeNodes(flowId, [nodeId], (id) => cards.cardDiscarded(flowId, id)).length === 1) return true
    if (joinAmbiguous(shownLinks(readyGraph(flowId)), nodeId)) cards.tellTally('links_first', 0, 1)
    return false
  }

  const cards = createCenterCards({ state, source, runControl, readyGraph, isFlowReadOnly, isFlowShownReadOnly, runMarks, runStatus, refreshFlow, removeNode })
  const { canApproveFlow } = cards
  const cardEdit = createCenterCardEdit({ state, source, drafts, readyGraph, runMarks, isFlowReadOnly, refreshFlow, tellTally: cards.tellTally, cardDiscarded: cards.cardDiscarded })

  function checkConnection(flowId: string, source: string, target: string): ConnectionCheck {
    const marks = runMarks(flowId)
    if (marks.lock !== null) return { ok: false, reason: 'locked' }
    if (cards.cardDiscarded(flowId, source) || cards.cardDiscarded(flowId, target)) return { ok: false, reason: 'discarded' }
    if (marks.protectedNodeIds.has(target)) return { ok: false, reason: 'protected' }
    return drafts.check(flowId, source, target)
  }

  function changedElsewhere(projectId: string, flowId: string, signal?: { readonly id: string; readonly side: 'answer' | 'event' }) {
    if (!isOpen(projectId, flowId)) return
    if (signal && paired.pairedAlready(flowId, signal.id, signal.side)) return
    readWhenSaved(flowId)
  }

  function watchProject(projectId: string): () => void {
    return source.watchChanges!(projectId, {
      changed: (flowId, signal) =>
        changedElsewhere(projectId, flowId, signal?.originClientId ? { id: signal.originClientId, side: 'event' } : undefined),
      resync: () => {
        for (const tab of state.tabs) changedElsewhere(projectId, tab.flowId)
      },
    })
  }

  // subscribed only for the projects of the open tabs.
  function syncWatches() {
    if (disposed) return
    const open = new Set(state.tabs.map((tab) => tab.projectId))
    for (const [projectId, stop] of watches) {
      if (open.has(projectId)) continue
      stop()
      watches.delete(projectId)
    }
    if (!source.watchChanges) return
    for (const projectId of open) if (!watches.has(projectId)) watches.set(projectId, watchProject(projectId))
  }

  function applyTabs(next: FlowTabsState) {
    state.tabs = next.tabs
    state.activeFlowId = next.activeFlowId
    state.projectId = (next.activeFlowId === null ? null : flowTabProject(next, next.activeFlowId)) ?? idleProjectId
    syncWatches()
  }

  /** the Flow's Selection keeps only Nodes of the Graph now shown. */
  function keepShownSelection(flowId: string, graph: FlowGraph) {
    const view = state.views[flowId]
    if (!view || view.selectedNodeIds.length === 0) return
    const shown = new Set(graph.nodes.map((node) => node.id))
    setViewSelection(view, view.selectedNodeIds.filter((id) => shown.has(id)))
  }

  const titles = createCenterTitles({ state, source, readyGraph, isFlowReadOnly, whenFlowWritable: archive.whenFlowWritable, isOpen, isDisposed: () => disposed })

  const reads = createCenterGraphReads({
    state,
    source,
    graphViews,
    drafts: {
      graphLoaded: (flowId, graph) => {
        drafts.graphLoaded(flowId, graph)
        subflowEdit.shown(flowId)
      },
    },
    queue: () => layoutQueue,
    refreshArchive: archive.refreshFlowArchive,
    moveCount: (flowId) => layout.moveCount(flowId),
    holdMark: cards.holdMark,
    takeHolds: cards.takeHolds,
    titlesOf: titles.titlesOf,
    savesBusy,
    readWhenSaved,
    readRun: (flowId) => runControl.read(flowId),
    keepShownSelection,
    subflowOf: (flowId) => canvases.subflowOf(flowId),
    canvasRead: (flowId, graph) => canvases.read(flowId, graph),
    subflowGone: (flowId) => canvases.subflowGone(flowId),
    forgetSignals: (flowId) => {
      paired.forget(flowId)
      subflowEdit.readFailed(flowId)
    },
    markStale: (flowId) => { staleFlows.add(flowId) },
  })

  const layout = createCenterLayout({
    state,
    source,
    drafts,
    queue: () => layoutQueue,
    readyGraph,
    isFlowReadOnly,
    isOpen,
    isDisposed: () => disposed,
    graphView: (flowId) => graphViews.get(flowId),
    subflowOf: (flowId) => canvases.subflowOf(flowId),
    shownRead: reads.shownRead,
  })

  const canvases = createCenterCanvases({
    state,
    source,
    projectId: projectOf,
    readyGraph,
    isDisposed: () => disposed,
    conflicts: (flowId) => (runStatus(flowId).run?.nodeRuns ?? [])
      .filter((nodeRun) => nodeRun.integrationStatus === 'conflict').map((nodeRun) => nodeRun.nodeKey),
    leave: (flowId) => {
      layoutQueue.flush(flowId)
      drafts.leave(flowId)
      layout.forget(flowId)
    },
    read: (flowId) => reads.readGraph(flowId),
    refresh: (flowId) => readWhenSaved(flowId),
  })

  const subflowEdit = createCenterSubflowEdit({
    state,
    source,
    drafts,
    queue: () => layoutQueue,
    projectId: projectOf,
    readyGraph,
    subflowOf: (flowId) => canvases.subflowOf(flowId),
    runStatus,
    editLock,
    isOpen,
    isDisposed: () => disposed,
    reread: readWhenSaved,
    saveNodeTitle: titles.saveNodeTitle,
  })

  function setProject(projectId: string | null) {
    idleProjectId = projectId
    if (state.activeFlowId === null) state.projectId = projectId
  }

  // a just created Flow carries no default node any more — the server makes its Requirement start card in the
  // create request (desktop 「새 플로우」), so a new tab reads it like any other Flow.
  function openFlow(request: CenterFlowOpenRequest) {
    if (!request.projectId) return
    queueFor(request.projectId)
    const { state: next, opened } = openFlowTab(tabsState(), request.flowId, request.flowName, request.projectId)
    applyTabs(next)
    if (!opened) return
    state.views[request.flowId] = createCanvasViewState()
    reads.readGraph(request.flowId)
  }

  function activateFlow(flowId: string) {
    applyTabs(activateFlowTab(tabsState(), flowId))
  }

  // in place, so the active tab (and with it the active Project) never changes for a moment.
  function renameFlow(flowId: string, name: string) {
    const next = renameOpenFlowTab(tabsState(), flowId, name)
    if (next.tabs !== state.tabs) applyTabs(next)
  }

  function moveFlow(flowId: string, toIndex: number) {
    applyTabs(moveFlowTab(tabsState(), flowId, toIndex))
  }

  function closeFlow(flowId: string) {
    if (!findFlowTab(tabsState(), flowId)) return
    layoutQueue.flush(flowId)
    drafts.close(flowId)
    applyTabs(closeFlowTab(tabsState(), flowId))
    reads.forget(flowId)
    archive.forget(flowId)
    layout.forget(flowId)
    graphViews.delete(flowId)
    canvases.forget(flowId)
    subflowEdit.forget(flowId)
    cards.forget(flowId)
    cardEdit.forget(flowId)
    titles.forget(flowId)
    paired.forget(flowId)
    runControl.forget(flowId)
    delete state.graphs[flowId]
    delete state.views[flowId]
    delete state.holds[flowId]
    if (state.timeMachine?.flowId === flowId) state.timeMachine = null
    delete state.discards[flowId]
    if (state.cardDiscard?.flowId === flowId) state.cardDiscard = null
  }

  function closeProjectTabs(projectId: string) {
    for (const tab of state.tabs.filter((item) => item.projectId === projectId)) closeFlow(tab.flowId)
    // The queue stays, so a reopened Flow's saves go out after the ones still running.
    layoutQueues.get(projectId)?.flushAll()
  }

  function retryGraph(flowId: string) {
    if (!findFlowTab(tabsState(), flowId)) return
    reads.readGraph(flowId)
  }

  function refreshFlow(flowId: string, answered?: { readonly originClientId: string }) {
    const projectId = projectOf(flowId)
    if (projectId === null) return
    changedElsewhere(projectId, flowId, answered ? { id: answered.originClientId, side: 'answer' } : undefined)
  }

  function selectNode(flowId: string, nodeId: string | null) {
    const view = state.views[flowId]
    if (view) setViewSelection(view, nodeId === null ? [] : [nodeId])
  }

  const selectMode = shallowRef(false)

  function selectNodes(flowId: string, nodeIds: readonly string[]) {
    const view = state.views[flowId]
    if (!view) return
    const graph = readyGraph(flowId)
    const shown = graph ? new Set(graph.nodes.map((node) => node.id)) : null
    setViewSelection(view, shown ? nodeIds.filter((id) => shown.has(id)) : nodeIds)
  }

  function selectAll(flowId: string): boolean {
    const graph = readyGraph(flowId)
    const view = state.views[flowId]
    if (!graph || !view) return false
    selectMode.value = true
    setViewSelection(view, graph.nodes.map((node) => node.id))
    return true
  }

  function setSelectMode(on: boolean) {
    if (selectMode.value === on) return
    selectMode.value = on
    if (on) return
    for (const view of Object.values(state.views)) {
      if (view.selectedNodeIds.length > 1) setViewSelection(view, [])
    }
  }

  function recordViewport(flowId: string, viewport: CanvasViewport) {
    const view = state.views[flowId]
    if (!view || sameViewport(view.viewport, viewport)) return
    const first = view.viewport === null
    view.viewport = { x: viewport.x, y: viewport.y, zoom: viewport.zoom }
    // a Flow shown for the first time tells the server the width it is shown at
    if (first && flowId === state.activeFlowId) reportViewWidth()
  }

  const canvasSize = shallowRef<CanvasSize | null>(null)

  function recordCanvasSize(size: CanvasSize) {
    if (!(size.width > 0) || !(size.height > 0) || sameCanvasSize(canvasSize.value, size)) return
    canvasSize.value = { width: size.width, height: size.height }
    // the Canvas shown or resized (window, panels): the width the chat card layout wraps at follows it
    reportViewWidth()
  }

  // the visible Canvas width in world units last sent (the chat card layout's wrap width, per user)
  const VIEW_WIDTH_REPORT_DELAY_MS = 400
  let sentViewWidth: number | null = null
  let viewWidthTimer: ReturnType<typeof setTimeout> | null = null

  function viewWidth(viewport: CanvasViewport | null | undefined): number {
    const size = canvasSize.value
    return size && size.width > 0 && viewport && viewport.zoom > 0 ? size.width / viewport.zoom : 0
  }

  /** Sends the active Flow's shown viewport with the current visible width once a resize settles (not while the
   *  window is still being dragged), when that width differs from the one last sent. */
  function reportViewWidth() {
    if (viewWidthTimer !== null) clearTimeout(viewWidthTimer)
    viewWidthTimer = setTimeout(() => {
      viewWidthTimer = null
      const flowId = state.activeFlowId
      if (disposed || flowId === null || !source.saveLayout || isFlowReadOnly(flowId)) return
      const viewport = state.views[flowId]?.viewport
      const width = viewWidth(viewport)
      if (!viewport || !(width > 0) || (sentViewWidth !== null && Math.abs(sentViewWidth - width) < 1)) return
      sentViewWidth = width
      layoutQueue.queueViewport(flowId, { x: viewport.x, y: viewport.y, zoom: viewport.zoom, width })
    }, VIEW_WIDTH_REPORT_DELAY_MS)
  }

  function commitViewport(flowId: string, viewport: CanvasViewport) {
    if (!state.views[flowId]) return
    recordViewport(flowId, viewport)
    if (!source.saveLayout || isFlowReadOnly(flowId)) return
    // with the visible width in world units, the width the chat card layout wraps at
    const width = viewWidth(viewport)
    if (width > 0) sentViewWidth = width
    layoutQueue.queueViewport(flowId, width > 0 ? { x: viewport.x, y: viewport.y, zoom: viewport.zoom, width } : viewport)
  }

  const viewRequest = shallowRef<CanvasViewRequest | null>(null)
  let viewRequestSeq = 0

  function requestView(flowId: string, operation: CanvasViewOperation): boolean {
    if (state.graphs[flowId]?.status !== 'ready') return false
    viewRequestSeq += 1
    viewRequest.value = { ...operation, flowId, seq: viewRequestSeq }
    return true
  }

  function dispose() {
    disposed = true
    if (viewWidthTimer !== null) clearTimeout(viewWidthTimer)
    viewWidthTimer = null
    layout.cancelAutoLayout()
    // no run read again after it (a requested execution's).
    runControl.clear()
    drafts.closeAll()
    layoutQueue.flushAll()
    layoutQueue.dispose()
    for (const stop of watches.values()) stop()
    watches.clear()
    staleFlows.clear()
  }

  // no confirmation step on screen. Run takes what was drawn: an editable,
  // confirmable draft with something saved (or being saved) is confirmed as the next revision (the
  // server's run unit) first, and the run starts only if that succeeds (refused: its issues show).
  // Nothing to confirm is a go at once (not through a promise), so the run state changes in the
  // same tick.
  function willConfirmDraft(flowId: string): boolean {
    const draft = readyGraph(flowId)?.draft
    return !!draft?.editable && draft.confirmable && drafts.drawn(flowId)
  }

  function prepareRun(flowId: string): boolean | Promise<boolean> {
    if (isFlowReadOnly(flowId)) return false
    if (!willConfirmDraft(flowId)) return true
    if (state.edits[flowId]?.action) return false
    return drafts.confirm(flowId).then(() => state.edits[flowId]?.notice?.kind === 'confirmed')
  }

  // (TR): a run command whose draft confirmation the server refused for its issues ended
  // with no word — only the cards' issue border. Only for the run (not Verification, which shows its issues), that refusal is the
  // command's refusal (`graph_validation_failed`), so the Shell's existing run toast says it. Nothing else changes: the
  // issues still show on the cards, no run command goes, and any other no-go (a busy draft, a save error) stays as it was.
  function prepareRunTold(flowId: string): boolean | Promise<boolean> {
    const before = state.edits[flowId]?.check ?? null
    const ready = prepareRun(flowId)
    if (typeof ready === 'boolean') return ready
    return ready.then((go) => {
      const edit = state.edits[flowId]
      const check = edit?.check ?? null
      if (!go && !edit?.notice && check !== null && check !== before && !check.confirmable && check.issues.length > 0) {
        throw Object.assign(new Error(''), { code: 'graph_validation_failed' })
      }
      return go
    })
  }

  const exposed = readonly(state)

  const activeSelectedNode = computed(() => {
    const id = exposed.activeFlowId
    if (id === null) return null
    const load = exposed.graphs[id] as FlowGraphLoad | undefined
    const nodeId = exposed.views[id]?.selectedNodeId ?? null
    if (load?.status !== 'ready' || nodeId === null) return null
    return load.graph.nodes.find((node) => node.id === nodeId) ?? null
  })

  const activeTab = computed(() => {
    const id = exposed.activeFlowId
    return id === null ? null : exposed.tabs.find((tab) => tab.flowId === id) ?? null
  })

  return {
    state: exposed,
    isSampleSource: source.isSample,
    activeTab,
    activeFlowRef: computed(() => (activeTab.value?.flowRef as FlowRef | undefined) ?? null),
    activeProjectId: computed(() => activeTab.value?.projectId ?? null),
    activeGraphLoad: computed(() => {
      const id = state.activeFlowId
      return id === null ? null : ((exposed.graphs[id] as FlowGraphLoad | undefined) ?? null)
    }),
    activeView: computed(() => {
      const id = exposed.activeFlowId
      return id === null ? null : exposed.views[id] ?? null
    }),
    activeSelectedNode,
    activeSelection: computed(() => {
      const node = activeSelectedNode.value
      const id = exposed.activeFlowId
      const load = id === null ? undefined : (exposed.graphs[id] as FlowGraphLoad | undefined)
      if (!node || id === null || exposed.projectId === null || load?.status !== 'ready') return null
      // A subflow card, its start and its end leave the Inspector as it is with nothing selected.
      if (subflowRole(node as FlowGraphNode) !== null) return null
      // the Inspector's card settings follow the run lock as the Canvas does.
      // so does the Inspector's title edit (closed when the source saves no titles).
      const marks = shownMarks(id)
      const titleEdit = titles.canEditNodeTitles && !isFlowShownReadOnly(id) ? nodeTitleEdit(load.graph as FlowGraph, node as FlowGraphNode, marks.nodeRuns.get(node.id)) : null
      return { projectId: exposed.projectId, graph: load.graph, node: { ...node, nodeRun: cardNodeRun(node.nodeRun, marks.nodeRuns.get(node.id)) }, editLock: marks.lock, flowReadOnly: isFlowShownReadOnly(id), titleEdit, canApprove: canApproveFlow(id) }
    }),
    canvasSize: computed(() => canvasSize.value),
    setProject,
    openFlow,
    activateFlow,
    renameFlow,
    closeFlow,
    closeProjectTabs,
    moveFlow,
    retryGraph,
    refreshFlow,
    refreshRun: (flowId) => runControl.read(flowId),
    selectNode,
    selectNodes,
    selectAll,
    activeSubflow: computed(() => {
      const id = exposed.activeFlowId
      return id === null ? null : exposed.canvases?.[id] ?? null
    }),
    shownSubflows: computed(() => {
      const graph = exposed.activeFlowId === null ? null : readyGraph(exposed.activeFlowId)
      return graph ? { flowId: exposed.activeFlowId!, ...shownSubflows(graph) } : null
    }),
    openCanvas: canvases.openCanvas,
    showCard: canvases.showCard,
    subflowConflict: canvases.subflowConflict,
    selectMode: computed(() => selectMode.value),
    setSelectMode,
    recordViewport,
    recordCanvasSize,
    commitViewport,
    viewRequest: computed(() => viewRequest.value),
    requestView,
    moveNode: (flowId, nodeId, x, y) => {
      layout.moveNodes(flowId, [{ nodeId, x, y }])
    },
    moveNodes: layout.moveNodes,
    arrangeNodes: layout.arrangeNodes,
    autoLayout: layout.autoLayout,
    cancelAutoLayout: layout.cancelAutoLayout,
    recordNodeSizes: layout.recordNodeSizes,
    activeNodeSizes: computed(() => {
      const id = exposed.activeFlowId
      return id === null ? null : layout.nodeSizes.value[id] ?? null
    }),
    layoutNotice: computed(() => layout.layoutNotice.value),
    dispose,
    activeEdit: computed(() => {
      const id = exposed.activeFlowId
      return id === null ? null : exposed.edits[id] ?? null
    }),
    dropOnCanvas: (flowId, transfer, x, y) => editLock(flowId) === null && drafts.drop(flowId, transfer, x, y),
    checkConnection,
    connectNodes: (flowId: string, source: string, target: string) =>
      checkConnection(flowId, source, target).ok && drafts.connect(flowId, source, target),
    removeNode,
    removeEdge: (flowId: string, edgeId: string) => {
      const graph = readyGraph(flowId)
      const marks = runMarks(flowId)
      const edge = graph?.edges.find((candidate) => candidate.id === edgeId)
      if (marks.lock !== null || (edge && isEdgeProtected(edge, marks.protectedNodeIds))) return false
      return !(graph && isEdgeProgressed(graph, edgeId)) && drafts.removeEdge(flowId, edgeId)
    },
    canMoveCards: subflowEdit.canMove,
    moveCards: subflowEdit.moveCards,
    subflowMenu: (flowId, nodeId) =>
      subflowCard(readyGraph(flowId), nodeId) ? { rename: subflowEdit.canRename(flowId, nodeId), remove: subflowEdit.canRemove(flowId, nodeId) } : null,
    askSubflowRename: subflowEdit.askRename,
    subflowDialog: computed(() => exposed.subflowDialog ?? null),
    confirmSubflowDialog: subflowEdit.confirmDialog,
    closeSubflowDialog: subflowEdit.closeDialog,
    // the history holds structure edits, so it waits while the run is locked.
    undoEdit: (flowId: string) => editLock(flowId) === null && drafts.undo(flowId),
    redoEdit: (flowId: string) => editLock(flowId) === null && drafts.redo(flowId),
    validateDraft: (flowId) => isFlowReadOnly(flowId) ? Promise.resolve() : drafts.validate(flowId),
    confirmDraft: (flowId) => isFlowReadOnly(flowId) ? Promise.resolve() : drafts.confirm(flowId),
    prepareRun,
    activeCanValidate: computed(() => {
      const id = exposed.activeFlowId
      const draft = id === null ? null : readyGraph(id)?.draft
      const edit = id === null ? undefined : exposed.edits[id]
      const status = edit?.status ?? 'idle'
      if (id === null || editLock(id) !== null) return false
      return !!draft?.editable && !edit?.action && status !== 'conflict' && (draft.version > 0 || status !== 'idle')
    }),
    reloadDraft: drafts.reload,
    continueLine,
    canRun: runControl.available,
    activeRun: computed(() => {
      const id = exposed.activeFlowId
      return id === null ? null : exposed.runs[id] ?? null
    }),
    // Next Step / Run All only on a confirmed idle (or no) run; Pause / Resume / Stop on a confirmed run.
    // Shown open while the archive state is read again: the click goes in and canProceed / settle wait for the answer.
    runFlow: (flowId, mode) =>
      whenKnown(flowId, (run) => !isRunLocked(run), isFlowShownReadOnly) && !subflowEdit.runShut(flowId)
        ? runControl.run(flowId, mode, canvases.subflowOf(flowId) ?? undefined) : Promise.resolve(false),
    activeRunShut: computed(() => exposed.activeFlowId !== null && subflowEdit.runShut(exposed.activeFlowId)),
    isV01Flow: (flowId) => !!options.v01Run && readyGraph(flowId)?.ownership === 'v01',
    runV01: async (flowId, mode) => {
      const deps = options.v01Run
      const projectId = projectOf(flowId)
      // One command per Flow: while it goes (a Run All waits for results) the menu starts nothing else.
      if (!deps || projectId === null || v01Running.has(flowId)) return { kind: 'busy' }
      v01Running.add(flowId)
      try {
        return await runV01Flow({
          flowId,
          mode,
          deps,
          graph: () => readyGraph(flowId) ?? null,
          alive: () => !disposed && isOpen(projectId, flowId),
          progressed: () => refreshFlow(flowId),
        })
      } finally {
        v01Running.delete(flowId)
        if (!disposed && isOpen(projectId, flowId)) refreshFlow(flowId)
      }
    },
    stopRun: (flowId) => afterArchive(flowId, (run) => run !== null, () => runControl.stop(flowId)),
    canPause: runControl.canPause,
    pauseRun: (flowId) => afterArchive(flowId, (run) => run !== null, () => runControl.pause(flowId)),
    resumeRun: (flowId) => afterArchive(flowId, (run) => run !== null, () => runControl.resume(flowId)),
    runMarks,
    activeRunMarks: computed(() => {
      const id = exposed.activeFlowId
      return id === null ? NO_RUN_MARKS : shownMarks(id)
    }),
    runStatus,
    activeRunStatus: computed(() => {
      const id = exposed.activeFlowId
      return id === null ? KNOWN_NO_RUN : runStatus(id)
    }),
    canApprove: runControl.canApprove,
    canApproveFlow,
    approveNode: cards.approveNode,
    cancelGateNode: cards.cancelGateNode,
    cardMenu: cards.cardMenu,
    setKindSwitch: cards.setKindSwitch,
    watchCardKind: cards.watchCardKind,
    isSubflowCard: (flowId, nodeId) => subflowRole(readyGraph(flowId)?.nodes.find((node) => node.id === nodeId)) !== null,
    orphanDeletable: cards.orphanDeletable,
    deleteOrphanDocument: cards.deleteOrphanDocument,
    chooseCardMenu: cards.chooseCardMenu,
    cardHold: cards.cardHold,
    cardHolds: cards.cardHolds,
    setCardHold: cards.setCardHold,
    timeMachine: computed(() => exposed.timeMachine),
    askTimeMachine: cards.askTimeMachine,
    confirmTimeMachine: cards.confirmTimeMachine,
    closeTimeMachine: cards.closeTimeMachine,
    cardDiscarded: cards.cardDiscarded,
    cardDiscards: cards.cardDiscards,
    cardDiscard: computed(() => exposed.cardDiscard),
    confirmCardDiscard: cards.confirmCardDiscard,
    cancelCardDiscard: cards.cancelCardDiscard,
    closeCardDiscard: cards.closeCardDiscard,
    cardEditTally: computed(() => exposed.cardEditTally ?? null),
    removeNodes: cardEdit.removeNodes,
    copyNodes: cardEdit.copyNodes,
    cutNodes: cardEdit.cutNodes,
    canPaste: cardEdit.canPaste,
    pasteNodes: cardEdit.pasteNodes,
    holdNodes: cards.holdNodes,
    askDiscardNodes: cards.askDiscardNodes,
    multiSettings: computed(() => exposed.multiSettings ?? null),
    openMultiSettings: cardEdit.openMultiSettings,
    applyMultiSettings: cardEdit.applyMultiSettings,
    closeMultiSettings: cardEdit.closeMultiSettings,
    isFlowReadOnly,
    isFlowShownReadOnly,
    whenFlowWritable: archive.whenFlowWritable,
    isFlowArchived,
    setFlowArchived,
    canEditNodeTitles: titles.canEditNodeTitles,
    saveNodeTitle: titles.saveNodeTitle,
  }
}

