// The Center session's edits of two Canvases at once: cards go into a subflow or come out of it, and a subflow is removed
// with the cards inside. The server ties the arrows and places the cards; this part only asks, takes the Flow's undo entry
// and reads the Flow again. While one runs, nothing else changes the Flow's draft (`busy`): its version and cards are
// about to change. A refusal is not told: the Flow is read again and shows what is stored, and only the refused step is
// missing from the undo / redo.
//
// Taking one back asks the server for the opposite move and puts back what the first one changed around it
// (edit/subflowSteps.ts); a removed subflow comes back as new cards, as any removed card does.
import { CLIENT_KEY_PREFIX } from './edit/draftModel'
import { newClientKey } from './edit/draftEditor'
import type { DraftController } from './edit/draftController'
import type { HistoryStack } from './edit/editHistory'
import {
  definitionBefore, renameSubflowStep, restoringContent, type CanvasPlaces, type SubflowEdit, type SubflowStep, type SubflowUndo,
} from './edit/subflowSteps'
import { canMoveCards, canRemoveSubflow, canRunSubflow, cardsComingOut, flowFacts, innerCardCount, type FlowFacts } from './graph/flowOutline'
import type { FlowGraph } from './graph/flowGraph'
import type { FlowGraphSource, FlowWholeDefinition } from './graph/flowGraphSource'
import type { NodeTitleSaveOutcome } from './graph/nodeTitle'
import { loadCanvasGraph, subflowCard } from './graph/subflow'
import { setViewSelection } from './canvasView'
import type { LayoutSaveQueue } from './layoutSaveQueue'
import type { DesignerCenterState, FlowRunStatus } from './centerSessionTypes'
import type { FlowEditLock } from './run/flowRunLock'

/** How long the moves of the Flow still being saved are waited for, and how often that is looked at. */
const LAYOUT_WAIT_MS = 3000
const LAYOUT_POLL_MS = 25
const REREAD_DELAY_MS = 3000

export interface CenterSubflowEditDeps {
  readonly state: DesignerCenterState
  readonly source: FlowGraphSource
  readonly drafts: Pick<DraftController, 'settled' | 'recordSubflow' | 'keepHistory'>
  queue(): LayoutSaveQueue
  projectId(flowId: string): string | null
  readyGraph(flowId: string): FlowGraph | null
  subflowOf(flowId: string): string | null
  runStatus(flowId: string): FlowRunStatus
  editLock(flowId: string): FlowEditLock
  isOpen(projectId: string, flowId: string): boolean
  isDisposed(): boolean
  reread(flowId: string): void
  saveNodeTitle(flowId: string, nodeId: string, title: string): Promise<NodeTitleSaveOutcome>
}

export type CenterSubflowEdit = ReturnType<typeof createCenterSubflowEdit>

/** What one edit works with: its project, and the write operations of the source (all there). */
interface EditContext {
  readonly projectId: string
  readonly flowId: string
  whole(): Promise<FlowWholeDefinition>
  /** One undo / redo entry, unless the Flow shows another Canvas by now (each Canvas has its own history). */
  record(step: SubflowStep, onto: 'new' | HistoryStack, renamed?: Readonly<Record<string, string>>): void
  select(nodeIds: readonly string[]): void
}

const wait = (ms: number) => new Promise<void>((resolve) => { setTimeout(resolve, ms) })

export function createCenterSubflowEdit(deps: CenterSubflowEditDeps) {
  const { state, source, drafts, readyGraph } = deps
  const available = !!(source.loadWhole && source.saveWhole && source.saveDraft && source.moveCards && source.removeSubflow)
  // Per Flow, the edit under way; it lasts until the Flow is shown as read after it.
  const running = new Map<string, number>()
  const reading = new Map<string, ReturnType<typeof setTimeout> | null>()
  let seq = 0

  const busy = (flowId: string) => running.has(flowId)

  function release(flowId: string) {
    const timer = reading.get(flowId)
    if (timer) clearTimeout(timer)
    reading.delete(flowId)
    running.delete(flowId)
  }

  function factsOf(flowId: string): FlowFacts | null {
    const graph = readyGraph(flowId)
    if (!graph) return null
    const discards = state.discards[flowId] ?? graph.discards
    return flowFacts(discards ? { ...graph, discards } : graph, deps.runStatus(flowId).run)
  }

  const editable = (flowId: string) =>
    available && !busy(flowId) && deps.editLock(flowId) === null && readyGraph(flowId)?.draft?.editable === true

  function judge(flowId: string, ask: (facts: FlowFacts) => boolean): boolean {
    const facts = editable(flowId) ? factsOf(flowId) : null
    return facts !== null && ask(facts)
  }

  const canMove = (flowId: string, nodeIds: readonly string[], to: string | null) =>
    judge(flowId, (facts) => canMoveCards(facts, nodeIds, to))
  const canRemove = (flowId: string, nodeKey: string) => judge(flowId, (facts) => canRemoveSubflow(facts, nodeKey))

  /** The stored key of a card named by the `tmp_` key it had before its save was answered. */
  const storedKey = (flowId: string, nodeId: string) =>
    (nodeId.startsWith(CLIENT_KEY_PREFIX) ? readyGraph(flowId)?.nodes.find((node) => node.renamedFrom === nodeId)?.id : undefined) ?? nodeId

  /** Every edit and move of the Flow made before is stored, so the server ties and places by what is on screen. */
  async function saved(flowId: string): Promise<boolean> {
    if (!(await drafts.settled(flowId))) return false
    deps.queue().flush(flowId)
    for (let waited = 0; deps.queue().busy(flowId) && waited < LAYOUT_WAIT_MS; waited += LAYOUT_POLL_MS) await wait(LAYOUT_POLL_MS)
    return true
  }

  function perform(flowId: string, edit: (context: EditContext) => Promise<void>): boolean {
    const projectId = deps.projectId(flowId)
    if (projectId === null || busy(flowId)) return false
    seq += 1
    const own = seq
    running.set(flowId, own)
    const canvas = deps.subflowOf(flowId)
    const sameCanvas = () => current() && deps.subflowOf(flowId) === canvas
    const current = () => !deps.isDisposed() && running.get(flowId) === own && deps.isOpen(projectId, flowId)
    void (async () => {
      let asked = false
      try {
        if (await saved(flowId) && current()) {
          asked = true
          await edit({
            projectId,
            flowId,
            whole: () => source.loadWhole!(projectId, flowId),
            record: (step, onto, renamed) => { if (sameCanvas()) drafts.recordSubflow(flowId, step, onto, renamed) },
            select: (nodeIds) => { if (sameCanvas() && state.views[flowId]) setViewSelection(state.views[flowId], nodeIds) },
          })
        }
      } catch {
        // Refused or not answered: the read below shows what the Flow is now.
      }
      if (!current()) return
      if (!asked) return release(flowId)
      if (sameCanvas()) drafts.keepHistory(flowId)
      reading.set(flowId, null)
      deps.reread(flowId)
    })()
    return true
  }

  /** The Flow was read and shown: the edit under way is over once that read is the one after it. */
  const shown = (flowId: string) => { if (reading.has(flowId)) release(flowId) }

  function readFailed(flowId: string) {
    if (!reading.has(flowId)) return
    if (!readyGraph(flowId)) return release(flowId)
    reading.set(flowId, setTimeout(() => { if (!deps.isDisposed() && reading.has(flowId)) deps.reread(flowId) }, REREAD_DELAY_MS))
  }


  const placesOf = (graph: FlowGraph | null, subflow: string | null, keep: (key: string) => boolean): CanvasPlaces => ({
    subflow, places: (graph?.nodes ?? []).filter((node) => keep(node.id)).map(({ id, x, y }) => ({ nodeId: id, x, y })),
  })

  async function makeMove({ projectId, flowId, whole, record, select }: EditContext, did: Extract<SubflowEdit, { type: 'move' }>, onto: 'new' | HistoryStack) {
    const places = [placesOf(readyGraph(flowId), did.from, (key) => did.cards.includes(key))]
    const before = await whole()
    await source.moveCards!(projectId, flowId, before.version, did.cards, did.to)
    record({ kind: 'subflow', did, undo: { before, after: await whole(), places } }, onto)
    select(did.to === null ? [] : [did.to])
  }

  async function makeRemoval({ projectId, flowId, whole, record }: EditContext, nodeKey: string, onto: 'new' | HistoryStack) {
    const inside = await loadCanvasGraph(source, projectId, flowId, undefined, nodeKey)
    const places = [placesOf(readyGraph(flowId), null, (key) => key === nodeKey), placesOf(inside, nodeKey, () => true)]
    const before = await whole()
    await source.removeSubflow!(projectId, flowId, before.version, nodeKey)
    record({ kind: 'subflow', did: { type: 'remove', subflow: nodeKey }, undo: { before, after: await whole(), places } }, onto)
  }

  const make = (context: EditContext, did: SubflowEdit, onto: 'new' | HistoryStack) =>
    did.type === 'move' ? makeMove(context, did, onto) : makeRemoval(context, did.subflow, onto)

  /** Saves what `wanted` has different from the stored definition; the new keys of what came back (old -> new). */
  async function restore({ projectId, flowId, whole }: EditContext, wanted: FlowWholeDefinition, canvas?: string | null) {
    const only = (definition: FlowWholeDefinition): FlowWholeDefinition => {
      if (canvas === undefined) return definition
      const nodes = definition.nodes.filter((node) => node.subflowKey === canvas)
      const keys = new Set(nodes.map((node) => node.key))
      return { ...definition, nodes, edges: definition.edges.filter((edge) => keys.has(edge.source) && keys.has(edge.target)) }
    }
    const now = await whole()
    const saving = restoringContent(only(wanted), only(now), newClientKey)
    if (!saving) return {}
    const { keyMap } = canvas === undefined
      ? await source.saveWhole!(projectId, flowId, now.version, saving.content)
      : await source.saveDraft!(projectId, flowId, now.version, saving.content, canvas ?? undefined)
    return Object.fromEntries(Object.entries(saving.renamed).map(([key, client]) => [key, keyMap[client] ?? client]))
  }

  async function takeBack(context: EditContext, did: SubflowEdit, undo: SubflowUndo) {
    const { projectId, flowId, whole } = context
    const now = await whole()
    const wanted = definitionBefore(undo, now)
    let renamed: Record<string, string> = {}
    if (did.type === 'remove') renamed = await restore(context, wanted)
    else {
      const at = new Map(now.nodes.map((node) => [node.key, node.subflowKey] as const))
      // A card removed on the other Canvas since then: the arrows around it cannot be put back, so nothing is.
      if (did.cards.some((key) => at.get(key) !== did.to)) return
      await source.moveCards!(projectId, flowId, now.version, did.cards, did.from)
      // One Canvas after the other: a save of the whole definition takes no card out of a subflow.
      for (const canvas of [null, did.to ?? did.from]) renamed = { ...renamed, ...await restore(context, wanted, canvas) }
    }
    const back = renameSubflowStep({ kind: 'subflow', did, undo }, renamed)
    context.record({ kind: 'subflow', did: back.did }, 'redo', renamed)
    for (const { subflow, places } of back.undo!.places) {
      if (places.length) await source.saveLayout?.(projectId, flowId, { positions: places, viewport: null }, subflow ?? undefined)
    }
  }

  /** Cards go into the subflow `to`, or (null) out of the open one, without its start and end. Whether it was asked. */
  function moveCards(flowId: string, nodeIds: readonly string[], to: string | null): boolean {
    if (!canMove(flowId, nodeIds, to)) return false
    const from = deps.subflowOf(flowId)
    const moved = to === null ? cardsComingOut(factsOf(flowId)!, nodeIds) : nodeIds
    return perform(flowId, (context) => make(context, {
      type: 'move', cards: moved.map((id) => storedKey(flowId, id)), from, to: to === null ? null : storedKey(flowId, to),
    }, 'new'))
  }

  const remove = (flowId: string, nodeKey: string) =>
    perform(flowId, (context) => make(context, { type: 'remove', subflow: storedKey(flowId, nodeKey) }, 'new'))

  /** Removes an empty subflow at once; one with cards inside is asked about first. */
  function askRemove(flowId: string, nodeKey: string): boolean {
    if (!canRemove(flowId, nodeKey)) return false
    const count = innerCardCount(factsOf(flowId)!, nodeKey)
    if (count === 0) return remove(flowId, nodeKey)
    state.subflowDialog = { kind: 'remove', flowId, nodeKey, count, title: '' }
    return true
  }

  const canRename = (flowId: string, nodeKey: string) =>
    !!source.saveNodeTitle && !busy(flowId) && deps.editLock(flowId) !== 'archived' && subflowCard(readyGraph(flowId), nodeKey) !== null

  function askRename(flowId: string, nodeKey: string): boolean {
    if (!canRename(flowId, nodeKey)) return false
    state.subflowDialog = { kind: 'rename', flowId, nodeKey, count: 0, title: subflowCard(readyGraph(flowId), nodeKey)!.title }
    return true
  }

  function closeDialog() {
    state.subflowDialog = null
  }

  /** The dialog's answer: the subflow goes with its cards, or takes the name typed. */
  function confirmDialog(title?: string) {
    const asked = state.subflowDialog
    closeDialog()
    if (!asked) return
    if (asked.kind === 'remove') {
      if (canRemove(asked.flowId, asked.nodeKey)) remove(asked.flowId, asked.nodeKey)
      return
    }
    if (!title || title === asked.title) return
    void drafts.settled(asked.flowId).then(() => deps.saveNodeTitle(asked.flowId, storedKey(asked.flowId, asked.nodeKey), title))
  }

  return {
    busy,
    shown,
    readFailed,
    canMove,
    moveCards,
    canRemove,
    canRename,
    askRemove,
    askRename,
    closeDialog,
    confirmDialog,
    /** The open Canvas is the inside of a subflow that cannot be run on its own now. */
    runShut(flowId: string): boolean {
      const inside = deps.subflowOf(flowId)
      const facts = inside === null ? null : factsOf(flowId)
      return inside !== null && (!facts || busy(flowId) || !canRunSubflow(facts, inside))
    },
    /** A step through the undo / redo that the server makes. */
    step: (flowId: string, step: SubflowStep, from: HistoryStack): boolean =>
      editable(flowId) && perform(flowId, (context) => (from === 'undo' && step.undo ? takeBack(context, step.did, step.undo) : make(context, step.did, 'undo'))),
    forget(flowId: string) {
      release(flowId)
      if (state.subflowDialog?.flowId === flowId) closeDialog()
    },
  }
}
