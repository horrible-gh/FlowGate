// A card's own title in the Center session. A card's title is saved on its own
// (`saveNodeTitle`) — never through the draft, so neither the draft version nor the undo / redo history changes. Per open
// Flow the session keeps the title state each card shows (its version); a save answer and every Graph read go through
// the same version order (graph/nodeTitle.ts), so a late answer or an old read never takes a newer title back. The
// answer goes onto the shared Graph at once (the Canvas card and the Inspector header read it); another tab's save comes
// as a Canvas change event (reason `title`) and is read again like any other. Title saves never hold a read back.
// (B1): the title is edited in the Inspector header, not on the card — `activeSelection` says
// whether the selected card's title opens now (`titleEdit`, the rule the card had: graph/nodeTitle.ts nodeTitleEdit with
// the run read's node run of the card) and the header saves through `saveNodeTitle` for the card it opened on.
import { markRaw } from 'vue'
import type { FlowGraph, FlowGraphTitleState } from './graph/flowGraph'
import type { FlowGraphSource, FlowRunError } from './graph/flowGraphSource'
import { applyTitleState, type NodeTitleSaveOutcome } from './graph/nodeTitle'
import type { DesignerCenterState } from './centerSessionTypes'
import { flowTabProject } from './flowTabs'

export interface CenterTitleDeps {
  readonly state: DesignerCenterState
  readonly source: FlowGraphSource
  readyGraph(flowId: string): FlowGraph | null
  isFlowReadOnly(flowId: string): boolean
  /** A write may go to the Flow (centerArchive: waits while it is read again). */
  whenFlowWritable(flowId: string): Promise<boolean>
  isOpen(projectId: string, flowId: string): boolean
  isDisposed(): boolean
}

export function createCenterTitles(deps: CenterTitleDeps) {
  const { state, source, readyGraph, isFlowReadOnly, whenFlowWritable, isOpen } = deps
  // per open Flow, the title state each card shows (by node id) — the version order's base.
  const titleStates = new Map<string, Map<string, FlowGraphTitleState>>()
  const titlesOf = (flowId: string) => {
    if (!titleStates.has(flowId)) titleStates.set(flowId, new Map())
    return titleStates.get(flowId)!
  }

  /** A title state answered for an open Flow's card: shown when newer than the one the card shows (see the head of this file). */
  function showTitleState(flowId: string, nodeId: string, incoming: FlowGraphTitleState) {
    const next = applyTitleState(readyGraph(flowId), nodeId, incoming, titlesOf(flowId))
    if (next) state.graphs[flowId] = { status: 'ready', graph: markRaw(next) }
  }

  const canEditNodeTitles = !source.isSample && !!source.saveNodeTitle

  async function saveNodeTitle(flowId: string, nodeId: string, title: string): Promise<NodeTitleSaveOutcome> {
    const projectId = flowTabProject(state, flowId)
    if (projectId === null || !source.saveNodeTitle || !isOpen(projectId, flowId)) return { ok: false, code: null, message: '' }
    if (isFlowReadOnly(flowId) && (!(await whenFlowWritable(flowId)) || deps.isDisposed() || !isOpen(projectId, flowId))) {
      return { ok: false, code: null, message: '' }
    }
    let answered: FlowGraphTitleState
    try {
      answered = await source.saveNodeTitle(projectId, flowId, nodeId, title)
    } catch (error) {
      const refusal = error as FlowRunError | null
      return { ok: false, code: refusal?.code ?? null, message: refusal?.message ?? '' }
    }
    // A Flow closed (or another project) meanwhile shows nothing of it; one opened again reads the stored title.
    if (!deps.isDisposed() && isOpen(projectId, flowId)) showTitleState(flowId, nodeId, answered)
    return { ok: true, titleState: answered }
  }

  return {
    titlesOf,
    canEditNodeTitles,
    saveNodeTitle,
    forget: (flowId: string) => { titleStates.delete(flowId) },
    clear: () => { titleStates.clear() },
  }
}
