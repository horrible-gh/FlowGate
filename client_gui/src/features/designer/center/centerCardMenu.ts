// A card's own commands in the Center session: [승인] / gate cancel on the Canvas, the card context menu
// (run/flowCardMenu.ts), the card Holds and the Graph Time Machine dialog.
//
// a card's [승인] on the Canvas approves it through the same run control (with the
// result the shown Graph has for the card); the Canvas is read again after the answer.
//
// a card's context menu (run/flowCardMenu.ts) — Set / release Hold through the run control's
// `hold` (the card setting only, never a run command; refused while the run locks the Flow, Settings refused on a done
// card) and, on a done card of a Graph-owned Flow whose run is idle, Rewind: a confirmation names the card it starts
// from (`timeMachine`, phase `confirm`) — the cards below it are the server's to find by the run's execution history,
// never by the shown Graph or its draft — then the run control's Graph Time Machine runs and the same dialog shows what
// it did (the server's impact) or the server's reasons it was blocked. A confirmation is only good for what it was given
// on: when the run, its execution history (the run's revision and event sequence, each node run's attempt) or the
// revision changed meanwhile — also when the cards came back to the same states — [되돌리기] asks again instead of running.
// Every card's Hold comes with the Graph read (`holds`, the source reads it beside each Canvas read: also cards the run
// has no node run of), so a first read, a refresh and another tab's change (its Canvas change event reads the Flow
// again) show it. A Hold Settings / Release this tab answered is kept over every read sent before that answer; the reads the
// answer itself sends (the run control's, after it was kept here) and every later one take over. Reads of a closed Flow
// or another project are dropped like every Graph read, and so is a Hold answer for a tab closed (or opened again) or a
// project changed since it was asked (the run control's `hold`).
import { approveGateTarget, cancelGateTarget } from '../inspector/features/gateCard/useGateApproval'
import { toInspectorTarget } from '../inspector/inspectorTarget'
import { cardNodeRun } from './graph/cardStateView'
import { CLIENT_KEY_PREFIX } from './edit/draftModel'
import type { FlowGraph, FlowGraphNode, FlowGraphSelection } from './graph/flowGraph'
import { isOrphanEmptyDocument } from './graph/orphanDocument'
import type { FlowGraphSource } from './graph/flowGraphSource'
import { subflowRole } from './graph/subflow'
import type { FlowRunControl } from './run/flowRunControl'
import { flowCardMenu, kindSwitchItems, type FlowCardKindSwitch, type FlowCardMenuItem, type FlowCardMenuKey } from './run/flowCardMenu'
import { discardDeleteLock, type FlowRunMarks } from './run/flowRunLock'
import { joinAmbiguous, shownLinks } from './edit/cardRemoval'
import type { CardEditTally, DesignerCenterState, FlowCardDiscardDialog, FlowRunStatus } from './centerSessionTypes'
import { flowTabProject } from './flowTabs'
//
// a card's discard (Discard card). Discard… opens a confirmation (`cardDiscard`, shown once, reason optional); its
// [Discard] calls the source's `discardCard` and closes on success, or shows the server's refusal. Undo discard takes it back at
// once (a refusal opens the same dialog in `failed`). The card's discard is this tab's answered write first (kept over
// every Graph read sent before it, like a Hold), else the run read's node run, else the Canvas node run, else the Graph
// read's `discards`. Every answer reads the Flow again (the run and the cards below it move on).
//
// the start card's kind switch is the Inspector badge's own (its rule, reads and call), lent by the Shell
// (`setKindSwitch`). Its state is read only for the card whose menu is open (`watchCardKind`); any other card has no item.

export interface CenterCardDeps {
  readonly state: DesignerCenterState
  readonly source: FlowGraphSource
  readonly runControl: FlowRunControl
  readyGraph(flowId: string): FlowGraph | null
  isFlowReadOnly(flowId: string): boolean
  /** Whether the Flow is shown read only (what the Inspector gets with a selected card). */
  isFlowShownReadOnly(flowId: string): boolean
  runMarks(flowId: string): FlowRunMarks
  runStatus(flowId: string): FlowRunStatus
  refreshFlow(flowId: string): void
  /** the Canvas card delete (a discarded card's Delete). */
  removeNode?(flowId: string, nodeId: string): boolean
}

export type CenterCards = ReturnType<typeof createCenterCards>

export function createCenterCards(deps: CenterCardDeps) {
  const { state, source, runControl, readyGraph, isFlowReadOnly, isFlowShownReadOnly, runMarks, runStatus, refreshFlow } = deps

  // (B-6): only a confirmed run read (or a command's answer) of the Flow tells it.
  async function approveNode(flowId: string, nodeId: string): Promise<boolean> {
    const graph = readyGraph(flowId)
    const node = graph?.nodes.find(item => item.id === nodeId)
    const projectId = flowTabProject(state, flowId)
    if (!graph || !node || !projectId || !canApproveFlow(flowId)) return false
    const target = toInspectorTarget({ projectId, graph, node: { ...node, nodeRun: cardNodeRun(node.nodeRun, runMarks(flowId).nodeRuns.get(nodeId)) } })
    if (!target) return false
    const ok = await approveGateTarget(target)
    if (flowTabProject(state, flowId) === projectId) refreshFlow(flowId)
    return ok
  }
  async function cancelGateNode(flowId: string, nodeId: string, attemptId: string): Promise<boolean> {
    const graph = readyGraph(flowId)
    const node = graph?.nodes.find(item => item.id === nodeId)
    const projectId = flowTabProject(state, flowId)
    if (!graph || !node || !projectId || !canApproveFlow(flowId)) return false
    const target = toInspectorTarget({ projectId, graph, node: { ...node, nodeRun: cardNodeRun(node.nodeRun, runMarks(flowId).nodeRuns.get(nodeId)) } })
    if (!target) return false
    const ok = await cancelGateTarget(target, attemptId)
    if (flowTabProject(state, flowId) === projectId) refreshFlow(flowId)
    return ok
  }
  // a confirm card's [승인] stands on what the Inspector's [승인] stands on — the server's
  // `gate.can_decide` (gateHeaderState `waiting_confirm`, per card) on a confirmed run read of a writable Flow. The
  // general card approval this was tied to (`runControl.canApprove` / `viewer.can_approve`) was removed by 0119 T-3,
  // which left the card's [승인] never drawn. The decision itself is approveGateTarget's (the Inspector's own path).
  function canApproveFlow(flowId: string): boolean {
    const run = state.runs[flowId]
    return runControl.available && !isFlowReadOnly(flowId) && run?.readState === 'read'
  }

  const graphNode = (flowId: string, nodeId: string) => readyGraph(flowId)?.nodes.find((node) => node.id === nodeId) ?? null

  // Per open Flow, the Hold writes this tab answered (by node id) with their mark; a Graph read sent after the mark
  // takes over (takeHolds), one sent before it does not.
  const holdWrites = new Map<string, Map<string, { mark: number; held: boolean }>>()
  let holdWriteMark = 0

  function holdOf(flowId: string, nodeId: string, marks: FlowRunMarks, node: FlowGraphNode | null): boolean | null {
    const written = holdWrites.get(flowId)?.get(nodeId)
    if (written) return written.held
    const runNode = marks.nodeRuns.get(nodeId)
    if (runNode && typeof runNode.hold === 'boolean') return runNode.hold
    if (node?.nodeRun && typeof node.nodeRun.hold === 'boolean') return node.nodeRun.hold
    return state.holds[flowId]?.[nodeId] ?? null
  }

  function cardHold(flowId: string, nodeId: string): boolean | null {
    return holdOf(flowId, nodeId, runMarks(flowId), graphNode(flowId, nodeId))
  }

  function cardHolds(flowId: string): ReadonlyMap<string, boolean> {
    const holds = new Map<string, boolean>()
    const marks = runMarks(flowId)
    for (const node of readyGraph(flowId)?.nodes ?? []) {
      const held = holdOf(flowId, node.id, marks, node)
      if (held !== null) holds.set(node.id, held)
    }
    return holds
  }

  // per open Flow, the discard writes this tab answered (by node id) with their mark (the Hold writes' counter).
  const discardWrites = new Map<string, Map<string, { mark: number; discarded: boolean }>>()

  function cardDiscarded(flowId: string, nodeId: string): boolean {
    const written = state.discards[flowId]?.[nodeId]
    if (typeof written === 'boolean') return written
    const runNode = runMarks(flowId).nodeRuns.get(nodeId)
    if (runNode && typeof runNode.discarded === 'boolean') return runNode.discarded
    const node = graphNode(flowId, nodeId)
    if (node?.nodeRun && typeof node.nodeRun.discarded === 'boolean') return node.nodeRun.discarded
    return readyGraph(flowId)?.discards?.[nodeId] === true
  }

  function cardDiscards(flowId: string): ReadonlyMap<string, boolean> {
    const discards = new Map<string, boolean>()
    for (const node of readyGraph(flowId)?.nodes ?? []) {
      if (cardDiscarded(flowId, node.id)) discards.set(node.id, true)
    }
    return discards
  }

  function takeDiscards(flowId: string, read: Readonly<Record<string, boolean>> | undefined, writesAtSend: number) {
    const discards: Record<string, boolean> = { ...(read ?? {}) }
    const writes = discardWrites.get(flowId)
    for (const [nodeId, written] of writes ?? []) {
      if (written.mark <= writesAtSend) writes!.delete(nodeId)
      else discards[nodeId] = written.discarded
    }
    state.discards[flowId] = discards
  }

  function keepDiscard(flowId: string, nodeId: string, discarded: boolean) {
    holdWriteMark += 1
    if (!discardWrites.has(flowId)) discardWrites.set(flowId, new Map())
    discardWrites.get(flowId)!.set(nodeId, { mark: holdWriteMark, discarded })
    state.discards[flowId] = { ...(state.discards[flowId] ?? {}), [nodeId]: discarded }
  }

  let discardSeq = 0

  function askCardDiscard(flowId: string, nodeId: string): boolean {
    if (state.cardDiscard?.phase === 'running' || !menuItemEnabled(flowId, nodeId, 'discard')) return false
    discardSeq += 1
    state.cardDiscard = { seq: discardSeq, flowId, nodeId, phase: 'confirm', action: 'discard', errorCode: null, errorMessage: null }
    return true
  }

  /** The source's discard write; null when it was refused (the dialog then shows why) or the tab moved on. */
  async function writeDiscard(flowId: string, nodeId: string, on: boolean, reason: string | null, seq: number): Promise<boolean | null> {
    const projectId = flowTabProject(state, flowId)
    if (projectId === null || !source.discardCard) return null
    try {
      const discarded = await source.discardCard(projectId, flowId, nodeId, on, reason)
      if (flowTabProject(state, flowId) !== projectId) return null
      keepDiscard(flowId, nodeId, discarded)
      refreshFlow(flowId)
      return discarded
    } catch (error) {
      if (flowTabProject(state, flowId) !== projectId) return null
      const refusal = error as { code?: string | null; message?: string } | null
      if (!state.cardDiscard || state.cardDiscard.seq === seq) {
        state.cardDiscard = { seq, flowId, nodeId, phase: 'failed', action: on ? 'discard' : 'cancel',
          errorCode: refusal?.code ?? null, errorMessage: refusal?.message?.trim() || null }
      }
      return null
    }
  }

  // a multi-card command's 「… N · Exclude M」, only when it left cards out.
  let tallySeq = 0
  function tellTally(kind: CardEditTally['kind'], done: number, skipped: number) {
    if (skipped > 0) state.cardEditTally = { seq: ++tallySeq, kind, done, skipped }
  }

  /** the one Discard confirmation of a multi-selection (the cards whose Discard… is enabled now). */
  function askDiscardNodes(flowId: string, nodeIds: readonly string[]): boolean {
    if (state.cardDiscard?.phase === 'running') return false
    const ids = [...new Set(nodeIds)]
    const eligible = ids.filter((nodeId) => menuItemEnabled(flowId, nodeId, 'discard'))
    if (!eligible.length) {
      tellTally('discard', 0, ids.length)
      return false
    }
    discardSeq += 1
    state.cardDiscard = { seq: discardSeq, flowId, nodeId: eligible[0], phase: 'confirm', action: 'discard', errorCode: null,
      errorMessage: null, nodeIds: eligible, skipped: ids.length - eligible.length }
    return true
  }

  /** each card of the confirmation through the existing discard write; a refused card is left out. */
  async function confirmDiscardNodes(asked: FlowCardDiscardDialog, nodeIds: readonly string[], reason: string | null): Promise<boolean> {
    state.cardDiscard = { ...asked, phase: 'running', errorCode: null, errorMessage: null }
    const { flowId } = asked
    const projectId = flowTabProject(state, flowId)
    let done = 0
    if (projectId !== null && source.discardCard) {
      for (const nodeId of nodeIds) {
        if (flowTabProject(state, flowId) !== projectId) break
        try {
          const discarded = await source.discardCard(projectId, flowId, nodeId, true, reason)
          if (flowTabProject(state, flowId) !== projectId) break
          keepDiscard(flowId, nodeId, discarded)
          if (discarded) done += 1
        } catch {
          // left out
        }
      }
      if (flowTabProject(state, flowId) === projectId) refreshFlow(flowId)
    }
    if (state.cardDiscard?.seq === asked.seq) state.cardDiscard = null
    tellTally('discard', done, nodeIds.length - done + (asked.skipped ?? 0))
    return done > 0
  }

  /** Hold Settings / Release of each card in turn (the single card's path); a card that does not allow it is left out. */
  async function holdNodes(flowId: string, nodeIds: readonly string[], on: boolean): Promise<void> {
    const ids = [...new Set(nodeIds)]
    let done = 0
    for (const nodeId of ids) if (await setCardHold(flowId, nodeId, on)) done += 1
    tellTally('hold', done, ids.length - done)
  }

  async function confirmCardDiscard(reason: string): Promise<boolean> {
    const asked = state.cardDiscard
    if (!asked || asked.action !== 'discard' || (asked.phase !== 'confirm' && asked.phase !== 'failed')) return false
    if (asked.nodeIds?.length) return confirmDiscardNodes(asked, asked.nodeIds, reason.trim() || null)
    state.cardDiscard = { ...asked, phase: 'running', errorCode: null, errorMessage: null }
    const discarded = await writeDiscard(asked.flowId, asked.nodeId, true, reason.trim() || null, asked.seq)
    if (discarded === true && state.cardDiscard?.seq === asked.seq) state.cardDiscard = null
    return discarded === true
  }

  async function cancelCardDiscard(flowId: string, nodeId: string): Promise<boolean> {
    if (!menuItemEnabled(flowId, nodeId, 'discard_cancel')) return false
    discardSeq += 1
    const discarded = await writeDiscard(flowId, nodeId, false, null, discardSeq)
    return discarded === false
  }

  function closeCardDiscard() {
    if (state.cardDiscard?.phase !== 'running') state.cardDiscard = null
  }

  /** A shown Graph read's card Holds become the Flow's; a Hold write answered after the read was sent stays over it. */
  function takeHolds(flowId: string, read: Readonly<Record<string, boolean>> | undefined, writesAtSend: number,
                     discards?: Readonly<Record<string, boolean>>) {
    takeDiscards(flowId, discards, writesAtSend)
    const holds: Record<string, boolean> = { ...(read ?? {}) }
    const writes = holdWrites.get(flowId)
    for (const [nodeId, written] of writes ?? []) {
      if (written.mark <= writesAtSend) writes!.delete(nodeId)
      else holds[nodeId] = written.held
    }
    state.holds[flowId] = holds
  }

  /** The card's state in the Flow's run (the run read first, else the Canvas node run), or null. */
  function cardStatus(flowId: string, nodeId: string): string | null {
    const runNode = runMarks(flowId).nodeRuns.get(nodeId)
    if (runNode?.status) return runNode.status
    return graphNode(flowId, nodeId)?.nodeRun?.status ?? null
  }

  /** A Graph node the server keeps (its card settings exist): not a `tmp_` card of the draft, not a v0.1 document card. */
  const cardStored = (flowId: string, nodeId: string) =>
    !source.isSample && !nodeId.startsWith(CLIENT_KEY_PREFIX) && !!graphNode(flowId, nodeId)?.definition

  let kindSwitch: FlowCardKindSwitch | null = null
  let kindCard: { readonly flowId: string; readonly nodeId: string } | null = null

  /** The kind switch the card menus use (null: none). */
  function setKindSwitch(lent: FlowCardKindSwitch | null) {
    kindSwitch = lent
  }

  /** The card whose menu opens (its kind switch is read from now on), or null when it is gone. */
  function watchCardKind(card: { readonly flowId: string; readonly nodeId: string } | null) {
    kindCard = card
    kindSwitch?.watch(card ? () => cardSelection(card.flowId, card.nodeId) : null)
  }

  /** The card as the Inspector would get it selected. */
  function cardSelection(flowId: string, nodeId: string): FlowGraphSelection | null {
    const graph = readyGraph(flowId)
    const node = graphNode(flowId, nodeId)
    const projectId = flowTabProject(state, flowId)
    if (!graph || !node || !projectId || subflowRole(node) !== null) return null
    return { projectId, graph, node, editLock: runMarks(flowId).lock, flowReadOnly: isFlowShownReadOnly(flowId) }
  }

  const kindSwitchOffer = (flowId: string, nodeId: string) =>
    kindCard?.flowId === flowId && kindCard.nodeId === nodeId ? kindSwitch?.offer() ?? null : null

  function cardMenu(flowId: string, nodeId: string): FlowCardMenuItem[] {
    const graph = readyGraph(flowId)
    const node = graphNode(flowId, nodeId)
    // A subflow, its start and its end hold, rewind and discard nothing.
    if (!graph || !node || subflowRole(node) !== null) return []
    // A read-only Flow offers no command of its own; the kind switch shows there as its badge does, locked.
    if (isFlowReadOnly(flowId)) return kindSwitchItems(kindSwitchOffer(flowId, nodeId))
    const { run, known, gateSource } = runStatus(flowId)
    const flowRun = state.runs[flowId]
    return flowCardMenu({
      nodeStatus: cardStatus(flowId, nodeId),
      gate: graphNode(flowId, nodeId)?.definition?.nodeType === 'gate',
      gateRecoveryResetRequired: runMarks(flowId).nodeRuns.get(nodeId)?.gateRecoveryResetRequired === true,
      alreadyPublished: runMarks(flowId).nodeRuns.get(nodeId)?.alreadyPublished === true,
      hold: cardHold(flowId, nodeId),
      stored: cardStored(flowId, nodeId),
      lock: runMarks(flowId).lock,
      run,
      known,
      ownership: graph.ownership ?? null,
      busy: !!flowRun?.action || flowRun?.approving != null || flowRun?.holding != null || state.timeMachine?.phase === 'running',
      canHold: runControl.canHold,
      canTimeMachine: runControl.canTimeMachine,
      discarded: cardDiscarded(flowId, nodeId),
      canDiscard: !!source.discardCard,
      // the Canvas card delete's own rule (the Canvas menu's Delete)
      deletable: graph.draft?.editable === true && node.structureEditable === true && !!node.definition
        && !runMarks(flowId).protectedNodeIds.has(nodeId),
      deleteLock: discardDeleteLock(runMarks(flowId).lock, graph, run, gateSource),
      linksAmbiguous: joinAmbiguous(shownLinks(graph), nodeId),
      kindSwitch: kindSwitchOffer(flowId, nodeId),
    })
  }

  /**
   * an orphan empty document card (graph/orphanDocument.ts) whose Delete the menu offers now: the server's document
   * delete, so not while the run locks the Flow, the Flow is read only or another card action is answered.
   */
  function orphanDeletable(flowId: string, nodeId: string): boolean {
    const graph = readyGraph(flowId)
    const node = graphNode(flowId, nodeId)
    if (!graph || !node || source.isSample || !source.deleteDocument || isFlowReadOnly(flowId)) return false
    const flowRun = state.runs[flowId]
    return isOrphanEmptyDocument(node, graph.ownership) && runMarks(flowId).lock === null
      && !flowRun?.action && flowRun?.approving == null && flowRun?.holding == null
  }

  /** deletes the orphan empty document card's document, then reads the Flow again (the card leaves the Canvas). */
  async function deleteOrphanDocument(flowId: string, nodeId: string): Promise<boolean> {
    const projectId = flowTabProject(state, flowId)
    const docId = graphNode(flowId, nodeId)?.document?.docId
    if (projectId === null || !docId || !orphanDeletable(flowId, nodeId)) return false
    try {
      await source.deleteDocument!(projectId, docId)
      return true
    } catch {
      return false
    } finally {
      refreshFlow(flowId)
    }
  }

  const menuItemEnabled = (flowId: string, nodeId: string, key: FlowCardMenuKey) =>
    cardMenu(flowId, nodeId).some((menuItem) => menuItem.key === key && !menuItem.disabled)

  async function setCardHold(flowId: string, nodeId: string, on: boolean): Promise<boolean> {
    const projectId = flowTabProject(state, flowId)
    if (projectId === null || !menuItemEnabled(flowId, nodeId, on ? 'hold_set' : 'hold_release')) return false
    // The server's answer, told by the run control only while the request still belongs to this opening of the Flow and
    // before it reads the Flow again: kept over the Graph reads sent before it, those re-reads (and later ones) take over.
    const held = await runControl.hold(flowId, nodeId, on, (answered) => {
      holdWriteMark += 1
      if (!holdWrites.has(flowId)) holdWrites.set(flowId, new Map())
      holdWrites.get(flowId)!.set(nodeId, { mark: holdWriteMark, held: answered })
      state.holds[flowId] = { ...(state.holds[flowId] ?? {}), [nodeId]: answered }
    })
    return held !== null && held === on
  }

  let timeMachineSeq = 0

  /**
   * What the server's Time Machine assessment goes by, as this screen knows it: the run (status, idle reason, the
   * revision it runs, its event sequence), its node runs (state, attempt, result integration, executions) — from the run
   * read and from the Canvas read alike — and the revisions. The run's event sequence grows with every run event (a
   * Time Machine and every node event too) and a rewound node opened again has a new attempt, so a history that changed
   * and came back to the same states is a changed basis. Not the draft: the server never reads it.
   */
  function timeMachineBasis(flowId: string): string {
    const { run, known } = runStatus(flowId)
    const graph = readyGraph(flowId)
    const shown = graph?.run ?? null
    return JSON.stringify([
      known,
      run?.runId ?? null,
      run?.status ?? null,
      run?.idleReason ?? null,
      run?.revisionNo ?? null,
      run?.lastEventSeq ?? null,
      (run?.nodeRuns ?? []).map((node) => [
        node.nodeKey,
        node.status,
        node.attemptId ?? null,
        node.integrationStatus ?? null,
        node.runningExecutionCount ?? 0,
        node.requestedExecutionCount ?? 0,
      ]),
      shown && [shown.runId, shown.status, shown.revisionNo ?? null, shown.lastEventSeq ?? null],
      (graph?.nodes ?? []).filter((node) => node.nodeRun).map((node) => [node.id, node.nodeRun!.status, node.nodeRun!.attemptId ?? null]),
      graph?.latestRevisionNo ?? null,
      graph?.viewRevisionNo ?? null,
    ])
  }

  function askTimeMachine(flowId: string, nodeId: string): boolean {
    if (!readyGraph(flowId) || state.timeMachine?.phase === 'running' || !menuItemEnabled(flowId, nodeId, 'time_machine')) {
      return false
    }
    timeMachineSeq += 1
    state.timeMachine = {
      seq: timeMachineSeq,
      flowId,
      nodeId,
      phase: 'confirm',
      basis: timeMachineBasis(flowId),
      notice: null,
      outcome: null,
    }
    return true
  }

  async function confirmTimeMachine(): Promise<boolean> {
    const asked = state.timeMachine
    if (!asked || asked.phase !== 'confirm') return false
    const { seq, flowId, nodeId } = asked
    // Given on what the screen knew then: a card that cannot be rewound now, or a changed basis, asks again.
    if (!menuItemEnabled(flowId, nodeId, 'time_machine')) {
      state.timeMachine = { ...asked, notice: 'unavailable' }
      return false
    }
    const basis = timeMachineBasis(flowId)
    if (basis !== asked.basis) {
      state.timeMachine = { ...asked, basis, notice: 'changed' }
      return false
    }
    state.timeMachine = { ...asked, phase: 'running', notice: null }
    const outcome = await runControl.timeMachine(flowId, nodeId)
    if (state.timeMachine?.seq !== seq) return outcome.kind === 'done'
    const phase = outcome.kind === 'done' ? 'done' : outcome.kind === 'blocked' ? 'blocked' : 'failed'
    state.timeMachine = { ...state.timeMachine, phase, outcome }
    return outcome.kind === 'done'
  }

  function closeTimeMachine() {
    if (state.timeMachine?.phase !== 'running') state.timeMachine = null
  }

  function chooseCardMenu(flowId: string, nodeId: string, key: FlowCardMenuKey) {
    if (key === 'time_machine') askTimeMachine(flowId, nodeId)
    else if (key === 'discard') askCardDiscard(flowId, nodeId)
    else if (key === 'discard_cancel') void cancelCardDiscard(flowId, nodeId)
    else if (key === 'delete') { if (menuItemEnabled(flowId, nodeId, 'delete')) deps.removeNode?.(flowId, nodeId) }
    else if (key === 'switch_to_bug' || key === 'switch_to_requirement') { if (menuItemEnabled(flowId, nodeId, key)) kindSwitch?.run() }
    else void setCardHold(flowId, nodeId, key === 'hold_set')
  }

  return {
    approveNode,
    cancelGateNode,
    canApproveFlow,
    cardMenu,
    setKindSwitch,
    watchCardKind,
    orphanDeletable,
    deleteOrphanDocument,
    chooseCardMenu,
    cardHold,
    cardHolds,
    setCardHold,
    takeHolds,
    /** The mark of the latest Hold write answered here; a Graph read sends it along to takeHolds. */
    holdMark: () => holdWriteMark,
    askTimeMachine,
    confirmTimeMachine,
    closeTimeMachine,
    cardDiscarded,
    cardDiscards,
    askCardDiscard,
    confirmCardDiscard,
    cancelCardDiscard,
    closeCardDiscard,
    askDiscardNodes,
    holdNodes,
    tellTally,
    forget: (flowId: string) => { holdWrites.delete(flowId); discardWrites.delete(flowId) },
    clear: () => { holdWrites.clear(); discardWrites.clear() },
  }
}
