// Which Canvas of an open Flow is shown: the main one, or the inside of one subflow card (graph/subflow.ts). The Center
// session keeps one shown Graph and view per Flow; this part swaps them. Each Canvas keeps its own Viewport and
// Selection while its tab is open (the server keeps the Viewport of each Canvas per user), so going in and out never
// moves either. What waits to be saved of the Canvas being left is sent first, named with that Canvas.
//
// `showCard` finds a card by its node key on whichever Canvas it is: a notification, a search result or a card number
// may point at a card inside a subflow.
import { createCanvasViewState, setViewSelection, type CanvasViewState } from './canvasView'
import type { DesignerCenterState } from './centerSessionTypes'
import { CLIENT_KEY_PREFIX } from './edit/draftModel'
import { pendingKey, writePending } from './edit/pendingDraft'
import type { FlowGraph } from './graph/flowGraph'
import type { FlowGraphSource } from './graph/flowGraphSource'
import { canvasId, subflowCard } from './graph/subflow'

export interface CenterCanvasDeps {
  readonly state: DesignerCenterState
  readonly source: FlowGraphSource
  projectId(flowId: string): string | null
  readyGraph(flowId: string): FlowGraph | null
  isDisposed(): boolean
  /** The cards of the whole Flow whose merge the run read tells to be in conflict. */
  conflicts(flowId: string): readonly string[]
  /** Sends what waits of the Flow's shown Canvas and stops editing it. */
  leave(flowId: string): void
  /** Reads the Flow's (now other) Canvas, with nothing shown until it arrives. */
  read(flowId: string): void
  refresh(flowId: string): void
}

export type CenterCanvases = ReturnType<typeof createCenterCanvases>

export function createCenterCanvases(deps: CenterCanvasDeps) {
  const { state, source, readyGraph } = deps
  // The views of the Canvases not shown now, by canvasId.
  const kept = new Map<string, CanvasViewState>()
  // The latest card asked for per Flow (`showCard`); an earlier answer that comes late opens nothing.
  const asked = new Map<string, number>()
  let askSeq = 0
  // A subflow card opened before its draft save answered its key: opened once that is known.
  const opening = new Map<string, string>()

  const subflowOf = (flowId: string): string | null => state.canvases?.[flowId]?.key ?? null

  function select(flowId: string, nodeId: string) {
    const view = state.views[flowId]
    if (view) setViewSelection(view, [nodeId])
  }

  function openCanvas(flowId: string, subflowKey: string | null, selectNodeId?: string, title?: string): boolean {
    const view = state.views[flowId]
    if (!view || !state.canvases) return false
    asked.delete(flowId)
    opening.delete(flowId)
    if (subflowKey === subflowOf(flowId)) {
      if (selectNodeId) select(flowId, selectNodeId)
      return true
    }
    if (subflowKey?.startsWith(CLIENT_KEY_PREFIX)) {
      opening.set(flowId, subflowKey)
      return true
    }
    const name = title ?? (subflowKey ? subflowCard(readyGraph(flowId), subflowKey)?.title : undefined) ?? ''
    deps.leave(flowId)
    kept.set(canvasId(flowId, subflowOf(flowId)), view)
    if (subflowKey) state.canvases[flowId] = { key: subflowKey, title: name }
    else delete state.canvases[flowId]
    const id = canvasId(flowId, subflowKey)
    state.views[flowId] = kept.get(id) ?? createCanvasViewState()
    kept.delete(id)
    if (selectNodeId) select(flowId, selectNodeId)
    deps.read(flowId)
    return true
  }

  /** A draft save answered keys: a subflow opened under its `tmp_` key is opened now. */
  function keysAnswered(flowId: string, keyMap: Readonly<Record<string, string>>) {
    const wanted = opening.get(flowId)
    const key = wanted ? keyMap[wanted] : undefined
    if (!key) return
    opening.delete(flowId)
    // After the save's own answer is taken in (its editor is still at work here).
    void Promise.resolve().then(() => {
      if (!deps.isDisposed() && state.views[flowId]) openCanvas(flowId, key)
    })
  }

  /** The open subflow is gone (removed elsewhere): the main Canvas, and nothing of the gone one waits any more. */
  function subflowGone(flowId: string) {
    const key = subflowOf(flowId)
    const projectId = deps.projectId(flowId)
    if (key === null) return
    openCanvas(flowId, null)
    kept.delete(canvasId(flowId, key))
    if (projectId === null) return
    for (const kind of ['draft', 'canvas']) writePending(pendingKey(projectId, canvasId(flowId, key), kind), null)
  }

  /** A read of the open inner Canvas arrived: its name as it is now. */
  function read(flowId: string, graph: FlowGraph) {
    const open = state.canvases?.[flowId]
    if (open && graph.subflow?.nodeKey === open.key && graph.subflow.title !== open.title) open.title = graph.subflow.title
  }

  async function showCard(flowId: string, nodeKey: string): Promise<boolean> {
    const shown = () => readyGraph(flowId)?.nodes.some((node) => node.id === nodeKey) === true
    if (!state.views[flowId]) return false
    if (shown()) return openCanvas(flowId, subflowOf(flowId), nodeKey)
    const projectId = deps.projectId(flowId)
    if (projectId === null || !source.findCard) return false
    askSeq += 1
    const seq = askSeq
    asked.set(flowId, seq)
    let place: { readonly subflowKey: string | null } | null = null
    try {
      place = await source.findCard(projectId, flowId, nodeKey)
    } catch {
      place = null
    }
    if (asked.get(flowId) !== seq) return false
    asked.delete(flowId)
    if (!place || deps.isDisposed() || deps.projectId(flowId) !== projectId) return false
    const here = place.subflowKey === subflowOf(flowId)
    const opened = openCanvas(flowId, place.subflowKey, nodeKey)
    // The card is on the shown Canvas but newer than its Graph: that is read again.
    if (here && readyGraph(flowId) && !shown()) deps.refresh(flowId)
    return opened
  }

  async function subflowConflict(flowId: string, subflowKey: string): Promise<string | null> {
    const projectId = deps.projectId(flowId)
    if (projectId === null || !source.findCard) return null
    for (const nodeKey of deps.conflicts(flowId)) {
      try {
        if ((await source.findCard(projectId, flowId, nodeKey))?.subflowKey === subflowKey) return nodeKey
      } catch {
        return null
      }
    }
    return null
  }

  return {
    subflowConflict,
    subflowOf,
    openCanvas,
    keysAnswered,
    subflowGone,
    read,
    showCard,
    forget(flowId: string) {
      asked.delete(flowId)
      opening.delete(flowId)
      for (const key of [...kept.keys()]) if (key === flowId || key.startsWith(`${flowId}#`)) kept.delete(key)
      if (state.canvases) delete state.canvases[flowId]
    },
  }
}
